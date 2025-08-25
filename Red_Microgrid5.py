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
        
        self.time_limit = 3.0
        self.pll = Transformadas()
        self.Vq_prev_pll = 0.0
        self.k_f = 0.01
        self.k_v = 0.05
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
        
        self.hist_eventos = []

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
            #self.df_carga = pd.read_excel("carga_duck.xlsx")
            #self.df_carga = pd.read_excel("carga_contra.xlsx")
            print(f"📄 Perfil de carga 'carga.xlsx' cargado con {len(self.df_carga)} eventos.")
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
        self.t += self.sample_time

    def _simulation_loop(self):
        while self.red_activa:
            self.step()

    def _publisher_loop(self):
        print("🚀 Hilo de publicación cada 1s iniciado.")
        while self.red_activa:
            grid_estado = self.mqtt_client.result.get("grid", 0)
            lectura = self.mqtt_client.recurso.get("recurso", 0)
            
            # La lógica se simplifica: si hay pulso de lectura, procesamos un evento.
            if grid_estado == 1 and lectura == 1:
                # Asegurarse de que todavía hay eventos de carga por procesar
                if self.index_carga < len(self.df_carga):
                    # 1. Leer la fila de carga actual
                    fila = self.df_carga.iloc[self.index_carga]
                    self.carga_Pa = abs(fila["Pa"])
                    self.carga_Pq = abs(fila["Pq"])
                    print(f"📉 PROCESANDO EVENTO DE CARGA {self.index_carga + 1}: Pa={self.carga_Pa}, Pq={self.carga_Pq}")
                    
                    # 2. Obtener potencia de generación
                    net_p_gen, net_q_gen = 0.0, 0.0
                    ahora = time.time()
                    with self.lock:
                        for device_id, datos in self.dispositivos.items():
                            if ((ahora - datos["ts"]) <= self.time_limit):
                                net_p_gen += datos["P"]
                                net_q_gen += datos["Q"]
                    
                    # 3. Calcular potencias y actualizar droop
                    net_p = self.carga_Pa - net_p_gen
                    net_q = self.carga_Pq - net_q_gen
                    self.frecuencia = self.f_nominal - self.k_f * (net_p / 1000.0)
                    self.amplitud = self.v_nominal - self.k_v * (net_q / 1000.0)
                    
                    # 4. Guardar datos del evento
                    fila_evento = {}
                    with self.lock:
                        self.net_active = net_p
                        self.net_reactive = net_q
                        
                        fila_evento['evento_nro'] = self.index_carga + 1
                        fila_evento.update({
                            'Vd': self.Vd_out, 'Vq': self.Vq_out, 'Fsys': self.Fsys,
                            'carga_p': self.carga_Pa, 'carga_q': self.carga_Pq,
                            'net_p': net_p, 'net_q': net_q
                        })
                        for device_id, datos_dev in self.dispositivos.items():
                            fila_evento[f'P_{device_id}'] = datos_dev['P']
                            fila_evento[f'Q_{device_id}'] = datos_dev['Q']
                    
                    self.hist_eventos.append(fila_evento)
                    
                    # Publicar estado a MQTT
                    self.mqtt_client.publish("red/inyeccion/estado", json.dumps(fila_evento))
                    if self.compensador:
                        p_comp, q_comp = self.compensar_perturbacion()
                        self.mqtt_client.publish("n8n/diesel2", json.dumps({"refP": p_comp, "refQ": q_comp}))

                    # 5. Avanzar al siguiente evento
                    self.index_carga += 1
                    
                    # Después de procesar, "reseteamos" el recurso para esperar el siguiente pulso
                    # Esto evita que el mismo pulso se procese múltiples veces si el cron es lento
                    self.mqtt_client.recurso['recurso'] = 0

                # Comprobar si hemos terminado después de incrementar el índice
                if self.index_carga >= len(self.df_carga):
                    print("🏁 Fin del perfil de carga alcanzado. Deteniendo simulación.")
                    self.red_activa = False
            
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
        
        if hasattr(self, 'pub_thread') and self.pub_thread.is_alive():
            self.pub_thread.join()
        if hasattr(self, 'sim_thread') and self.sim_thread.is_alive():
            self.sim_thread.join()

        self.mqtt_client.loop_stop()
        self.mqtt_client.disconnect()
        
        if self.hist_eventos:
            print(f"💾 Guardando {len(self.hist_eventos)} eventos en 'resultados_final.csv'...")
            df_final = pd.DataFrame(self.hist_eventos)
            df_final.to_csv("resultados_final.csv", index=False, decimal='.')
            print("✅ Datos guardados.")
        
if __name__ == "__main__":
    red = RedTrifasicaMQTT()
    red.start()
    try:
        while red.red_activa:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n🛑 Interrupción por teclado detectada.")
    finally:
        print("\nEjecutando tareas finales...")
        red.stop()