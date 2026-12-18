FROM python:3.12-slim-bookworm
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libgomp1 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir opentelemetry-proto==1.46.1
RUN pip install --no-cache-dir opencv-python-headless==5.1.0.95
COPY segment.py features.py common.py worker.py monitor.py vision.py api.py schema.sql species.json index.html ./
COPY model/dino.onnx model/head.npz model/u2netp.onnx model/
USER 65534
