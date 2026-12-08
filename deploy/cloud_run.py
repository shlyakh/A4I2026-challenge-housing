"""Serve the compiled workspace and Gary's ADK API on one origin."""

from pathlib import Path

from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from google.adk.cli.fast_api import get_fast_api_app

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend" / "dist"

app = get_fast_api_app(agents_dir=str(ROOT / "agent"), use_local_storage=False, web=False)


@app.get("/", include_in_schema=False)
def workspace_redirect():
    return RedirectResponse("/workspace/")


@app.get("/healthz", include_in_schema=False)
def health():
    return {"status": "ok"}


app.mount("/workspace", StaticFiles(directory=FRONTEND, html=True), name="workspace")
