import tensorflow as tf
import numpy as np
from sklearn.preprocessing import MinMaxScaler

# Datos reales
x_test = np.array([
    9.995 , 9.953 , 9.953 , 9.8685, 9.8685, 9.7385, 9.7385, 9.572 ,
    9.572 , 9.364 , 9.364 , 9.1195, 9.1195, 8.845 , 8.845 , 8.532 ,
    8.532 , 8.2015, 8.2015, 7.846 , 7.846 , 7.4665, 7.4665, 7.082 ,
    7.082 , 6.6765
])

# Normalización (ajusta este rango si usaste otros datos al entrenar)
scaler = MinMaxScaler()
scaler.fit(np.array([5.0, 11.0]).reshape(-1, 1))

x_scaled = scaler.transform(x_test.reshape(-1, 1))

# Cargar el modelo
model = tf.keras.models.load_model("modelLSTMPload.best.keras")

# Generar predicciones múltiples usando sliding window de tamaño 2
X = []
for i in range(len(x_scaled) - 2 + 1):
    X.append(x_scaled[i:i+2])

X = np.array(X).reshape(-1, 2, 1)  # [samples, timesteps=2, features=1]

# Predecir
y_scaled = model.predict(X)

# Desescalar
y_pred = scaler.inverse_transform(y_scaled)

# Mostrar resultados
print("Predicción completa:")
print(y_pred.flatten())
