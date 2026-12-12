# Desarrollo local del Laboratorio AMAT (NO usar en producción).
# Imagen base con Python 3.12, igual que en Render.
FROM python:3.12-slim

WORKDIR /app

# Instalar dependencias primero (aprovecha la caché de Docker).
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copiar el código de la app.
COPY . .

# Puerto interno de Flask (app.py escucha en 0.0.0.0:5000).
EXPOSE 5000

CMD ["python", "app.py"]
