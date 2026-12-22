"""uvicorn 入口：uvicorn app.main:app --reload --port 8000（在 backend 目录、激活 venv 后执行）。"""
from __future__ import annotations

from .api import create_app

app = create_app()
