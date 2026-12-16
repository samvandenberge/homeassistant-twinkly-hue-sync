FROM python:3.12-alpine

WORKDIR /app
COPY twinkly_hue_sync.py /app/twinkly_hue_sync.py

CMD ["python3", "-u", "/app/twinkly_hue_sync.py"]
