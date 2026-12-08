#!/bin/sh
set -eu

set -- adk api_server --host 0.0.0.0 --port "${PORT:-8080}" --no-reload
if [ -n "${ADK_SESSION_SERVICE_URI:-}" ]; then
    set -- "$@" --session_service_uri "$ADK_SESSION_SERVICE_URI"
else
    set -- "$@" --no_use_local_storage
fi

exec "$@" /app/agents
