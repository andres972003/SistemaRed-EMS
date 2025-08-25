import paho.mqtt.client as paho
import json
import time
import logging
import threading
import logging
import json


# Configuración del logger
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

class MQTTClient:
    def __init__(self, dispositivos_ref, client_id="", username="", password="", host="", port=1883):
        self.client = paho.Client(client_id=client_id, userdata=None, protocol=paho.MQTTv5)
        
        # Asignación de callbacks
        self.client.on_connect = self.on_connect
        self.client.on_publish = self.on_publish
        self.client.on_subscribe = self.on_subscribe
        self.client.on_message = self.on_message
        
        self.host = host
        self.port = port

        self.lock = threading.Lock()
        self.result = {"grid":0}
        self.dispositivos = dispositivos_ref
        self.red = {}
        self.recurso = {}


    def connect(self, host=None, port=None):
        host = host if host else self.host
        port = port if port else self.port
        self.client.connect(host, port, keepalive=60)

    def publish(self, topic, value, qos=0):
        self.client.publish(topic, value, qos=qos)

    def subscribe(self, topic):
        self.client.subscribe(topic)

    def loop_forever(self):
        self.client.loop_forever()

    def loop_start(self):
        self.client.loop_start()

    def loop_stop(self):
        self.client.loop_stop()

    def disconnect(self):
        self.client.disconnect()

    # --- Callbacks de MQTT ---
    def on_connect(self, client, userdata, flags, rc, properties=None):
        logger.info(f"[MQTT] Conectado al broker con código {rc}")

    def on_publish(self, client, userdata, mid, properties=None):
        logger.debug(f"[MQTT] Publicado: mid={mid}")

    def on_subscribe(self, client, userdata, mid, granted_qos, properties=None):
        logger.info(f"[MQTT] Suscrito: mid={mid}, qos={granted_qos}")

    def on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode())
            with self.lock:
                if msg.topic == "n8n/server": # Control de interfaz
                    try:
                        self.result = json.loads(msg.payload.decode())  # Guardar todo el JSON
                        logger.info(f"Mensaje recibido: {self.result}")
                    except Exception as e:
                        logger.error(f"Error al decodificar JSON: {e}")
                elif "Generacion" in msg.topic and "telemetria" in msg.topic:
                    nombre = msg.topic.split("/")[1]
                    p_act = float(payload.get("activa_Pw", 0.0))
                    q_react = float(payload.get("reactiva_Pq", 0.0))
                    ts = float(payload.get("timestamp", 0.0))
                    self.dispositivos[nombre] = {"P": p_act, "Q": q_react, "ts": ts}
                    #logger.info(f"[{nombre}] P = {p_act:.2f} kW | Q = {q_react:.2f} kVar | ts = {ts:.2f}")
                elif msg.topic == "n8n/recurso":
                    self.recurso = json.loads(msg.payload.decode())
        except Exception as e:
            logger.error(f"[MQTT] Error al procesar mensaje MQTT: {e}")
