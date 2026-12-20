"""Application entrypoint for running Binh Phap V2 server (cross-platform macOS/Linux/Windows)."""

from __future__ import annotations

import asyncio
import socket
import sys

import uvicorn

from binhphap.api.server import create_app
from binhphap.config.settings import AppConfig


def _port_has_listener(host: str, port: int) -> bool:
    """Check for an existing listener before constructing the app or starting background tasks."""
    probe_host = "127.0.0.1" if host in ("", "0.0.0.0") else "::1" if host == "::" else host
    try:
        with socket.create_connection((probe_host, port), timeout=0.25):
            return True
    except OSError:
        return False


def main() -> None:
    # Required on Windows so aiohttp/aiodns inside ccxt.async_support works without event-loop errors
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    cfg = AppConfig.load()
    if _port_has_listener(cfg.env.app_host, cfg.env.app_port):
        print(
            f"[Trade Pro Max] {cfg.env.app_host}:{cfg.env.app_port} already has a listener; "
            "skipping duplicate startup.",
            file=sys.stderr,
        )
        return

    app = create_app(cfg, enable_background_tasks=True)
    uvicorn.run(
        app,
        host=cfg.env.app_host,
        port=cfg.env.app_port,
        log_level=cfg.env.log_level.lower(),
    )


if __name__ == "__main__":
    main()
