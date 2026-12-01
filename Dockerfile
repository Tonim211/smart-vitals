# Smart Vitals backend image — used by two services in docker-compose.yml:
#   api      FastAPI + trained model (R3–R11)          CMD below
#   gateway  simulated ward devices + MQTT + edge rule  command: python -m simulator.publisher
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY src ./src
COPY app ./app
COPY simulator ./simulator
COPY models ./models
# least privilege: unprivileged user; only /srv/data (the SQLite volume) is writable
RUN useradd --system --uid 10001 sv && mkdir -p /srv/data && chown sv /srv/data
USER sv
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
