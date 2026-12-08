# Production Cloud Run container for the Firestore Session State & ADK Gateway Backend.
# Build from the REPOSITORY ROOT so both backend/ and teammate agents under agent/ are included:
#   docker build -f firestore/Dockerfile -t housing-state-backend .
# Or deploy directly via:
#   bash scripts/deploy_backend.sh <GCP_PROJECT_ID> <REGION>

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    PYTHONPATH=/app/backend:/app/agent

WORKDIR /app

# Install backend dependencies first for optimal Docker layer caching
COPY backend/session_state/requirements.txt ./requirements.session_state.txt
RUN pip install --no-cache-dir --upgrade pip \
 && pip install --no-cache-dir -r requirements.session_state.txt

# Copy backend/ (session_state package) and agent/ (any teammate ADK agents when merged)
COPY backend ./backend
COPY agent ./agent

# If a teammate adds agent/requirements.txt, install those dependencies too
RUN if [ -f /app/agent/requirements.txt ]; then \
      pip install --no-cache-dir -r /app/agent/requirements.txt; \
    fi

# Drop root privileges for Cloud Run defense-in-depth
RUN useradd --create-home --shell /bin/bash appuser \
 && chown -R appuser:appuser /app
USER appuser

EXPOSE 8080

CMD ["sh", "-c", "uvicorn session_state.server:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips='*'"]
