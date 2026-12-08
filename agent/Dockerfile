FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PORT=8080

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY housing_navigator ./agents/housing_navigator
COPY services.py ./agents/
COPY session_state ./session_state
COPY start.sh .

EXPOSE 8080

# Serve only the API. The frontend calls it through Cloud Run IAM.
CMD ["sh", "/app/start.sh"]
