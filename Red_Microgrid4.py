import numpy as np
import json
import time
import threading
import pandas as pd

from mqtt import MQTTClient
from Transformadas import Transformadas

class RedTrifasicaMQTT:
    def __init__(self, v_nominal=110.0, f_nominal=60.0, mqtt_host="192.168.0.14", mqtt_port=1883):
        self.v_nominal = v_nominal
        self.f_nominal = f_nominal
        self.amplitud = v_nominal
        self.frecuencia = f_nominal
        self.dispositivos = {
            "eolico1": {"P": 0.0, "Q": 0.0, "ts": 0.0},
            "solar1": {"P": 0.0, "Q": 0.0, "ts": 0.0},
            "hydro1": {"P": 0.0, "Q": 0.0, "ts": 0.0},
            "biomass1": {"P": 0.0, "Q": 0.0, "ts": 0.0},
            "diesel1": {"P": 0.0, "Q": 0.0, "ts": 0.0}
        }
        
        self.time_limit = 4.0
        self.pll = Transformadas()
        self.Vq_prev_pll = 0.0
        self.k_f = 0.0001
        self.k_v = 0.0005
        self.sample_time = 0.001
        self.t = 0.0

        self.lock = threading.Lock()
        self.carga_activa = True
        self.red_activa = True
        self.compensador = True
        self.Vd_out = 0.0
        self.Vq_out = 0.0
        self.Fsys = 0.0
        self.net_active = 0.0
        self.net_reactive = 0.0
        self.carga_Pa = 0.0
        self.carga_Pq = 0.0

        # Listas para guardar datos sincronizados cada 1 segundo
        self.hist_Vd1s, self.hist_Vq1s, self.hist_Fsys1s = [], [], []
        self.hist_Pnet1s, self.hist_Qnet1s = [], []
        self.hist_CargaP1s, self.hist_CargaQ1s = [], []

        self.mqtt_client = MQTTClient(dispositivos_ref=self.dispositivos, client_id="", username="", password="", host="192.168.0.14", port=1883)
        self.mqtt_client.connect("192.168.0.14", 1883)
        self.mqtt_client.loop_start()
        time.sleep(1)
        print("estado: conectado")

        self.mqtt_client.subscribe("n8n/server")
        self.mqtt_client.subscribe("Generacion/+/telemetria")
        self.mqtt_client.subscribe("n8n/recurso")
        time.sleep(1)
        print("estado: suscrito")

        try:
            self.df_carga = pd.read_excel("carga.xlsx")
            print("📄 Perfil de carga 'carga.xlsx' cargado correctamente.")
        except FileNotFoundError:
            print("⚠️ No se encontró 'carga.xlsx'. Continuando sin carga.")
            self.df_carga = pd.DataFrame(columns=['tiempo', 'Pa', 'Pq'])
        self.index_carga = 0
        print("estado: inicio de simulación")
        
   
    def generar_senal_trifasica(self, t):
        w = 2 * np.pi * self.frecuencia
        return (
            self.amplitud * np.cos(w * t),
            self.amplitud * np.cos(w * t - 2 * np.pi / 3),
            self.amplitud * np.cos(w * t - 4 * np.pi / 3)
        )

    def actualizar_droop(self, t):
        net_p_gen, net_q_gen = 0.0, 0.0
        ahora = time.time()

        # 🟢 1. Sumar potencia de las fuentes activas
        with self.lock:
            for device_id, datos in self.dispositivos.items():
                if ((ahora - datos["ts"]) <= self.time_limit):
                    net_p_gen += datos["P"]
                    net_q_gen += datos["Q"]

        # 🟢 2. Revisar si hay una nueva fila de carga por aplicar
        if self.carga_activa and self.index_carga < len(self.df_carga):
            while self.df_carga.iloc[self.index_carga]["tiempo"] <= self.t:
                fila = self.df_carga.iloc[self.index_carga]
                self.carga_Pa = abs(fila["Pa"])
                self.carga_Pq = abs(fila["Pq"])
                print(f"📉 Carga actualizada en t={self.t:.3f}s: Pa={self.carga_Pa}, Pq={self.carga_Pq}")
                self.index_carga += 1
                if self.index_carga >= len(self.df_carga):
                    print("🏁 Fin del perfil de carga alcanzado. Deteniendo simulación.")
                    self.red_activa = False  # Forma correcta de detener los hilos
                    break # Salir del while

        # 🟢 3. Calcular la potencia neta (Carga - Generación)
        net_p = self.carga_Pa - net_p_gen
        net_q = self.carga_Pq - net_q_gen

        # 🟢 4. Aplicar control droop
        self.frecuencia = self.f_nominal - self.k_f * (net_p / 1000.0)
        self.amplitud = self.v_nominal - self.k_v * (net_q / 1000.0)
        
        return net_p, net_q, self.frecuencia, self.amplitud, self.carga_Pa, self.carga_Pq
    
    def compensar_perturbacion(self):
        error_f = self.f_nominal - self.frecuencia
        error_v = self.v_nominal - self.amplitud

        p_comp = self.k_f * error_f * 1000.0
        q_comp = self.k_v * error_v * 1000.0

        return p_comp, q_comp
    
    def step(self):
        va, vb, vc = self.generar_senal_trifasica(self.t)
        Valpha, Vbeta, theta, Vq_out, Vd_out, Fsys = self.pll.aplicar_transformadas([va, vb, vc], self.Vq_prev_pll)
        self.Vq_prev_pll = Vq_out

        with self.lock:
            self.Vd_out = Vd_out
            self.Vq_out = Vq_out
            self.Fsys = Fsys

        self.t = round(self.t + self.sample_time, 3)

    def _simulation_loop(self):
        while self.red_activa:
            grid_estado = self.mqtt_client.result.get("grid", 0)
            if grid_estado == 1:
                self.step()
            time.sleep(self.sample_time)

    def _publisher_loop(self):
        print("🚀 Hilo de publicación cada 1s iniciado.")
        while self.red_activa:
            grid_estado = self.mqtt_client.result.get("grid", 0)
            lectura = self.mqtt_client.recurso.get("recurso", 0)
        
            if grid_estado == 1 and lectura == 1:
                net_p, net_q, frecuencia, amplitud, carga_Pa, carga_Pq = self.actualizar_droop(self.t)
                
                vd_capturado = 0.0
                vq_capturado = 0.0
                fsys_capturado = 0.0

                with self.lock:
                    self.net_active = net_p
                    self.net_reactive = net_q
                    
                    # Captura los valores del hilo rápido de forma segura
                    vd_capturado = self.Vd_out
                    vq_capturado = self.Vq_out
                    fsys_capturado = self.Fsys
                
                payload = {
                    "Vd": vd_capturado,
                    "Vq": vq_capturado,
                    "Fsys": fsys_capturado,
                    "net_p": net_p,
                    "net_q": net_q,
                    "carga_Pa": carga_Pa,
                    "carga_Pq": carga_Pq,
                    "timestamp": time.time()
                }
                # print(f"📡 Publicando: {payload}")
                self.mqtt_client.publish("red/inyeccion/estado", json.dumps(payload))

                if self.compensador == True:
                    p_comp, q_comp = self.compensar_perturbacion()
                    payload_completo = {"refP": p_comp, "refQ": q_comp}
                    self.mqtt_client.publish("n8n/diesel2", json.dumps(payload_completo))

                # --- GUARDADO SINCRONIZADO EN LISTAS ---
                self.hist_Vd1s.append(vd_capturado)
                self.hist_Vq1s.append(vq_capturado)
                self.hist_Fsys1s.append(fsys_capturado)
                self.hist_CargaP1s.append(carga_Pa)
                self.hist_CargaQ1s.append(carga_Pq)
                self.hist_Pnet1s.append(net_p)
                self.hist_Qnet1s.append(net_q)

            time.sleep(1)

    def start(self):
        self.sim_thread = threading.Thread(target=self._simulation_loop)
        self.pub_thread = threading.Thread(target=self._publisher_loop)
        self.sim_thread.start()
        self.pub_thread.start()
        print("✅ Microrred iniciada. Ctrl+C para detener.")

    def stop(self):
        print("🔌 Deteniendo microrred...")
        self.red_activa = False
        
        # Esperar a que los hilos terminen
        if hasattr(self, 'pub_thread') and self.pub_thread.is_alive():
            self.pub_thread.join()
        if hasattr(self, 'sim_thread') and self.sim_thread.is_alive():
            self.sim_thread.join()

        self.mqtt_client.loop_stop()
        self.mqtt_client.disconnect()
        self.index_carga = 0
        print("💾 Guardando resultados en 'resultadosRed_1s.csv'...")

        df_resultados = pd.DataFrame({
            "Vd": self.hist_Vd1s,
            "Vq": self.hist_Vq1s,
            "Fsys": self.hist_Fsys1s,
            "net_p": self.hist_Pnet1s,
            "net_q": self.hist_Qnet1s,
            "carga_p": self.hist_CargaP1s,
            "carga_q": self.hist_CargaQ1s
        })
        
        df_resultados.to_csv("resultadosRed_1s.csv", index=False, decimal='.')
        print("✅ Datos guardados. Microrred detenida.")

if __name__ == "__main__":
    red = RedTrifasicaMQTT()
    red.start()
    try:
        # El bucle principal puede simplemente esperar a que red_activa sea False
        while red.red_activa:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n🛑 Interrupción por teclado detectada.")
    finally:
        red.stop()