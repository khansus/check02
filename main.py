"""
main.py — application entrypoint.

This file does three things, in order:
  1. Loads environment variables from .env and validates that every required
     one is present (fail fast, before the server ever accepts a request).
  2. Wires up the one real API route this app has: POST /api/chat.
  3. Serves the static frontend (index.html, style.css, app.js) so the whole
     app is a single process on a single port — no separate frontend server.

Run with:  uvicorn main:app --reload
"""

from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from agent.config import validate_env
from api.chat import router as chat_router

load_dotenv()

# Fail fast: if a required API key is missing, crash here with a clear
# message instead of failing confusingly on the first real chat request.
validate_env()

app = FastAPI(title="Tool-Using Agent")

# All agent/chat logic lives behind this one route. Registered BEFORE the
# static mount below, so "/api/chat" is matched first and the catch-all
# static mount doesn't swallow it.
app.include_router(chat_router, prefix="/api")

# Serve the frontend. html=True makes "/" resolve to static/index.html.
STATIC_DIR = Path(__file__).parent / "static"
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")