import numpy as np
import json
import time
import threading
import pandas as pd

from mqtt import MQTTClient
from Transformadas import Transformadas

import os
# --- Configuración de TensorFlow (debe ir antes de la importación) ---
os.environ['TF_ENABLE_ONEDNN_OPTS'] = '0'
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '2'

import tensorflow as tf
from sklearn.preprocessing import MinMaxScaler


class RedTrifasicaMQTT:
    def __init__(self, v_nominal=110.0, f_nominal=60.0, mqtt_host="192.168.0.13", mqtt_port=1883):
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
        
        self.time_limit = 6.0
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
        self.hist_eventos_forecast = []
        self.datos_simulacion = []
        self.mqtt_client = MQTTClient(dispositivos_ref=self.dispositivos, client_id="", username="", password="", host="192.168.0.13", port=1883)
        self.mqtt_client.connect("192.168.0.13", 1883)
        self.mqtt_client.loop_start()
        time.sleep(1)
        print("estado: conectado")

        self.mqtt_client.subscribe("n8n/server")
        self.mqtt_client.subscribe("Generacion/+/telemetria")
        self.mqtt_client.subscribe("n8n/recurso")
        time.sleep(1)
        print("estado: suscrito")
        
        # load --- carga profile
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

        # load models -- Forecasting models
        try:
            self.model_carga = tf.keras.models.load_model("modelLSTMPload.best.keras")
            print(f"🧠 Modelo de pronóstico 'modelLSTMPload.best.keras' cargado.")
        except Exception as e:
            print(f"⚠️ Error al cargar el modelo 'modelLSTMPload.best.keras': {e}")

        try:
            self.model_gen = tf.keras.models.load_model("modelLSTMPgen.best.keras")
            print(f"🧠 Modelo de pronóstico 'modelLSTMPgen.best.keras' cargado.")
        except Exception as e:
            print(f"⚠️ Error al cargar el modelo 'modelLSTMPgen.best.keras': {e}")
            return None
        
        self.buffer_carga = []
        self.buffer_gen = []
        self.window_size = 2  # Tamaño de ventana para el modelo
        self.horizon = 1  # Horizonte de predicción (1 paso adelante)

        self.scaler_carga = MinMaxScaler()
        self.scaler_gen = MinMaxScaler()
        self.scaler_carga.fit(np.array([0.0, 17.5]).reshape(-1, 1))  # Ajusta según tu rango de entrenamiento
        self.scaler_gen.fit(np.array([0.0, 12.0]).reshape(-1, 1))    # Ajusta según tu rango de generación

    def forecast_proximo_carga(self):
        if len(self.buffer_carga) >= self.window_size:
            x_carga = np.array(self.buffer_carga[-self.window_size:]).reshape(-1, 1)
            x_carga_scaled = self.scaler_carga.transform(x_carga).reshape(1, self.window_size, 1)
            pred_carga_scaled = self.model_carga.predict(x_carga_scaled, verbose=0)[0][0]
            pred_carga = self.scaler_carga.inverse_transform([[pred_carga_scaled]])[0][0]
            return pred_carga
        else:
            return None
        
    def forecast_proximo_gen(self):
        if len(self.buffer_gen) >= self.window_size:
            x_gen = np.array(self.buffer_gen[-self.window_size:]).reshape(-1, 1)
            x_gen_scaled = self.scaler_gen.transform(x_gen).reshape(1, self.window_size, 1)
            pred_gen_scaled = self.model_gen.predict(x_gen_scaled, verbose=0)[0][0]
            pred_gen = self.scaler_gen.inverse_transform([[pred_gen_scaled]])[0][0]
            return pred_gen
        else:
            return None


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
            
        fila_actual = {}
        fila_actual.update({
            "tiempo": self.t,
            "va": va,
            "vb": vb,
            "vc": vc,
            "Vd_out": Vd_out,
            "Fsys": Fsys
        })
        self.datos_simulacion.append(fila_actual)
        self.t += self.sample_time

    def _simulation_loop(self):
        while self.red_activa:
            self.step()

    def _publisher_loop(self):
        print("🚀 Hilo de publicación cada 5s iniciado.")
        while self.red_activa:
            grid_estado = self.mqtt_client.result.get("grid", 0)
            lectura = self.mqtt_client.recurso.get("recurso", 0)
            
            # La lógica se simplifica: si hay pulso de lectura, procesamos un evento.
            if grid_estado == 1 and lectura == 1:
                # Asegurarse de que todavía hay eventos de carga por procesar
                if self.index_carga < len(self.df_carga):
                    
                    # --- PASO 1: LEER ENTRADAS Y REALIZAR PRONÓSTICO Y DESPACHO ---

                    # Leer la fila de carga actual
                    fila = self.df_carga.iloc[self.index_carga]
                    self.carga_Pa = abs(fila["Pa"])
                    self.carga_Pq = abs(fila["Pq"])

                    # Calcular solo la generación renovable válida en tiempo (para el forecast)
                    fuentes_renovables = ["eolico1", "solar1", "hydro1"]
                    potencia_renovable_total = 0.0
                    potencia_reactiva_renovable_total = 0.0
                    ahora = time.time()

                    with self.lock:
                        for fuente in fuentes_renovables:
                            datos_fuente = self.dispositivos.get(fuente, None)
                            if datos_fuente and ((ahora - datos_fuente["ts"]) <= self.time_limit):
                                potencia_renovable_total += datos_fuente["P"]
                                potencia_reactiva_renovable_total += datos_fuente["Q"]
                    
                    # Obtener potencia de generación de todas las fuentes (AHORA, con el despacho ya aplicado)
                    net_p_gen, net_q_gen = 0.0, 0.0
                    ahora = time.time()
                    with self.lock:
                        for device_id, datos in self.dispositivos.items():
                            if ((ahora - datos["ts"]) <= self.time_limit):
                                net_p_gen += datos["P"]
                                net_q_gen += datos["Q"]

                    # --- PASO 2: OBTENER EL ESTADO FINAL Y REGISTRAR TODO DE FORMA CONSISTENTE ---

                    # Calcular potencias y actualizar droop con el estado FINAL
                    net_p = self.carga_Pa - net_p_gen
                    net_q = self.carga_Pq - net_q_gen

                    # Actualizar droop de Red eletrica -- Variaciones de frecuencia y voltaje
                    self.frecuencia = self.f_nominal - self.k_f * (net_p / 1000.0)
                    self.amplitud = self.v_nominal - self.k_v * (net_q / 1000.0)

                    # Compensador
                    if self.compensador:
                        p_comp, q_comp = self.compensar_perturbacion()
                        self.mqtt_client.publish("n8n/diesel2", json.dumps({"refP": p_comp, "refQ": q_comp}))

                    # Guardar datos del evento (AHORA, con todos los valores finales y consistentes)
                    fila_evento = {}
                    fila_evento2 = {}
                    with self.lock:
                        self.net_active = net_p
                        self.net_reactive = net_q
                        
                        fila_evento['evento_nro'] = self.index_carga + 1
                        fila_evento.update({
                            'Vd': self.Vd_out, 'Vq': self.Vq_out, 'Fsys': self.Fsys,
                            'carga_p': self.carga_Pa,
                            'net_p': net_p, # <-- VALOR CONSISTENTE
                        })
                        for device_id, datos_dev in self.dispositivos.items():
                            fila_evento[f'P_{device_id}'] = datos_dev['P']

                    # Guardar y Publicar el estado final COMPLETO
                    self.hist_eventos.append(fila_evento)
                    self.mqtt_client.publish("red/inyeccion/estado", json.dumps(fila_evento))

                    time.sleep(0.1)  # Pausa para simular que los generadores aplican el nuevo despacho
                    # Forecast
                    self.buffer_carga.append(self.carga_Pa)
                    self.buffer_gen.append(potencia_renovable_total)
                    if len(self.buffer_carga) > self.window_size:
                        self.buffer_carga.pop(0)
                        self.buffer_gen.pop(0)

                    # Realizar predicción
                    pred_carga = self.forecast_proximo_carga()
                    pred_gen = self.forecast_proximo_gen()

                    # Despacho de Biomasa y Diesel
                    biomasa = 0.0
                    diesel = 0.0
                    net_forecast = 0.0
                    if pred_carga is not None and pred_gen is not None:
                        net_forecast = pred_carga - pred_gen
                        if net_forecast > 0:
                            if net_forecast >= 3.0:
                                biomasa = 3.0
                                restante = net_forecast - biomasa
                                if restante >= 0:
                                    diesel = min(12.0, restante)
                                    # Publicar órdenes de despacho inmediatamente
                                    self.mqtt_client.publish("n8n/diesel1", json.dumps({"refP": diesel*1000, "refQ": 0.0}))
                                self.mqtt_client.publish("n8n/biomasa1", json.dumps({"refP": biomasa*1000, "refQ": 0.0}))
                            else:
                                # Si la demanda es menor al mínimo de biomasa, solo diesel
                                diesel = min(12.0, net_forecast)
                                self.mqtt_client.publish("n8n/diesel1", json.dumps({"refP": diesel*1000, "refQ": 0.0}))
                    
                    # Pausa para simular que los generadores aplican el nuevo despacho
                    # Agregar al evento los datos del pronóstico y despacho de este ciclo
                    fila_evento2.update({
                        'carga_p': self.carga_Pa,
                        'forecast_carga': pred_carga if pred_carga is not None else 0.0,
                        'forecast_gen': pred_gen if pred_gen is not None else 0.0,
                        'potencia_renovable_total': potencia_renovable_total,
                        'forecast_delta_despacho': net_forecast,
                        'forecast_biomasa_desp': biomasa,
                        'forecast_diesel_desp': diesel
                    })
                    # Guardar y Publicar el estado final COMPLETO
                    self.hist_eventos_forecast.append(fila_evento2)
                    self.mqtt_client.publish("forecast/inyeccion/estado", json.dumps(fila_evento2))
                    
                    #print(f"Evento {self.index_carga + 1}: Carga={self.carga_Pa:.2f}kW, Gen Final={net_p_gen:.2f}kW, Net Final={net_p:.2f}kW | Despacho Bio={biomasa:.2f}kW, Diesel={diesel:.2f}kW")

                    # --- PASO 3: AVANZAR AL SIGUIENTE CICLO ---
                    
                    # 5. Avanzar al siguiente evento
                    self.index_carga += 1
                    
                    # Después de procesar, "reseteamos" el recurso para esperar el siguiente pulso
                    self.mqtt_client.recurso['recurso'] = 0

                # Comprobar si hemos terminado después de incrementar el índice
                if self.index_carga >= len(self.df_carga):
                    print("🏁 Fin del perfil de carga alcanzado. Deteniendo simulación.")
                    self.red_activa = False
            
            time.sleep(0.2) # Pausa principal del bucle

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
            print(f"💾 Guardando {len(self.hist_eventos)} eventos...")
            df_final = pd.DataFrame(self.hist_eventos)
            df_final.to_csv("resultados_final.csv", index=False, decimal='.')
            df_final = pd.DataFrame(self.hist_eventos_forecast)
            df_final.to_csv("resultados_forecast.csv", index=False, decimal='.')
            df_final = pd.DataFrame(self.datos_simulacion)
            df_final.to_csv("resultados_local.csv", index=False, decimal='.')
            print("✅ Datos guardados.")
        
if __name__ == "__main__":
    red = RedTrifasicaMQTT()
    red.start()
    try:
        while red.red_activa:
            time.sleep(5)
    except KeyboardInterrupt:
        print("\n🛑 Interrupción por teclado detectada.")
    finally:
        print("\nEjecutando tareas finales...")
        red.stop()