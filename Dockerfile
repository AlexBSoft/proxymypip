FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY common.py proxy.py admin.py server.py ./

ENV CACHE_DIR=/cache \
    PROXY_PORT=8080 \
    ADMIN_PORT=8090

EXPOSE 8080 8090
VOLUME ["/cache"]

CMD ["python", "-u", "server.py"]
