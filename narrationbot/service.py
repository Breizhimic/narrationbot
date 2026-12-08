"""Mode service : lancé par pythonw.exe au démarrage de la session Windows, sans console.

- sorties et journaux dans logs/narrationbot.log (rotation 3 × 2 Mo) ;
- une seule instance : si l'interface répond déjà sur le port, on s'arrête sans rien faire ;
- ComfyUI n'est pas lancé ici : il démarre à la première illustration (config comfyui.autostart).
"""
from __future__ import annotations

import logging
import socket
import sys
from logging.handlers import RotatingFileHandler

import httpx
import uvicorn

from .config import LOGS_DIR, load_config

log = logging.getLogger("narrationbot.service")


def _setup_logging() -> None:
    LOGS_DIR.mkdir(exist_ok=True)
    handler = RotatingFileHandler(LOGS_DIR / "narrationbot.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if sys.stdout is None or sys.stderr is None:  # pythonw : pas de console, on redirige vers le fichier
        stream = open(LOGS_DIR / "narrationbot.out.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream


def _port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1)
        return sock.connect_ex((host, port)) == 0


def _already_running(host: str, port: int) -> bool:
    try:
        return "kinds" in httpx.get(f"http://{host}:{port}/api/meta", timeout=5).json()
    except (httpx.HTTPError, ValueError):
        return False


def run() -> int:
    _setup_logging()
    cfg = load_config()
    host, port = cfg.web.host, cfg.web.port
    if _port_in_use(host, port):
        if _already_running(host, port):
            log.info("NarrationBot tourne déjà sur %s:%s — rien à faire", host, port)
            return 0
        log.error("port %s:%s occupé par une autre application", host, port)
        return 1
    log.info("démarrage sur http://%s:%s", host, port)
    uvicorn.Server(uvicorn.Config("narrationbot.web.app:app", host=host, port=port, log_config=None)).run()
    return 0
