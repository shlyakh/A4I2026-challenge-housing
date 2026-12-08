FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY housing_navigator ./housing_navigator

EXPOSE 8080

# Serve only the API. The frontend calls it through Cloud Run IAM.
CMD ["sh", "-c", "exec adk api_server --host 0.0.0.0 --port ${PORT:-8080} --no-reload --no_use_local_storage /app"]
