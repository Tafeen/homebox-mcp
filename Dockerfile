FROM python:3.10-slim

WORKDIR /app

COPY main.py server_http.py request_config_middleware.py models.py requirements.txt README.md /app/

RUN pip install --no-cache-dir -r requirements.txt

ENV PYTHONUNBUFFERED=1

EXPOSE 8000

CMD ["python", "server_http.py"]
