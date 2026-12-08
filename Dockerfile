FROM node:22-bookworm-slim AS frontend-build
WORKDIR /app/frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --include=dev --no-fund
COPY frontend/index.html ./index.html
COPY frontend/src ./src
COPY frontend/scripts/build.mjs ./scripts/build.mjs
RUN FRONTEND_AGENT_MODE=adk npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080
WORKDIR /app

COPY agent/requirements.txt ./agent/requirements.txt
RUN pip install --no-cache-dir -r agent/requirements.txt "google-adk==2.16.0" \
    && useradd --create-home --uid 10001 navigator
COPY agent/housing_navigator ./agent/housing_navigator
COPY deploy/cloud_run.py ./deploy/cloud_run.py
COPY --from=frontend-build /app/frontend/dist ./frontend/dist

USER navigator
EXPOSE 8080
CMD ["sh", "-c", "exec python -m uvicorn deploy.cloud_run:app --host 0.0.0.0 --port \"$PORT\""]
