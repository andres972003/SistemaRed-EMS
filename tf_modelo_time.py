import tensorflow as tf
import numpy as np
from sklearn.preprocessing import MinMaxScaler
import time # 1. Importar la librería time

# Datos reales
x_test = np.array([
    9.995 , 9.953 , 9.953 , 9.8685, 9.8685, 9.7385, 9.7385, 9.572 ,
    9.572 , 9.364 , 9.364 , 9.1195, 9.1195, 8.845 , 8.845 , 8.532 ,
    8.532 , 8.2015, 8.2015, 7.846 , 7.846 , 7.4665, 7.4665, 7.082 ,
    7.082 , 6.6765
])

# Normalización
scaler = MinMaxScaler()
scaler.fit(np.array([5.0, 11.0]).reshape(-1, 1))
x_scaled = scaler.transform(x_test.reshape(-1, 1))

# Cargar el modelo
model = tf.keras.models.load_model("modelLSTMPload.best.keras")

# Generar predicciones múltiples usando sliding window de tamaño 2
X = []
for i in range(len(x_scaled) - 2 + 1):
    X.append(x_scaled[i:i+2])

X = np.array(X).reshape(-1, 2, 1)

# --- INICIO DE LA MEDICIÓN DE TIEMPO ---

# 2. "Calentamiento" del modelo (opcional, pero recomendado para mediciones precisas)
# La primera predicción puede ser más lenta, así que hacemos una de prueba primero.
_ = model.predict(X[:1], verbose=0)

# 3. Medir el tiempo de la predicción real
start_time = time.perf_counter()
y_scaled = model.predict(X, verbose=0) # Usamos verbose=0 para no imprimir la barra de progreso
end_time = time.perf_counter()

# 4. Calcular y mostrar los resultados del tiempo
total_duration = end_time - start_time
num_predictions = len(y_scaled)
avg_time_per_prediction = total_duration / num_predictions

# --- FIN DE LA MEDICIÓN ---

# Desescalar
y_pred = scaler.inverse_transform(y_scaled)

# Mostrar resultados
print("Predicción completa:")
print(y_pred.flatten())
print("\n" + "="*30)
print("📊 RESULTADOS DE RENDIMIENTO:")
print(f"Tiempo total de predicción: {total_duration:.6f} segundos")
print(f"Número de valores pronosticados: {num_predictions}")
print(f"Tiempo promedio por pronóstico: {avg_time_per_prediction:.8f} segundos")
print(f"(Equivalente a {1/avg_time_per_prediction:.2f} pronósticos por segundo)")