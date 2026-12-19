"""Application entrypoint for running Binh Phap V2 server (cross-platform macOS/Linux/Windows)."""

from __future__ import annotations

import asyncio
import sys

import uvicorn

from binhphap.api.server import create_app
from binhphap.config.settings import AppConfig


def main() -> None:
    # Required on Windows so aiohttp/aiodns inside ccxt.async_support works without event-loop errors
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    cfg = AppConfig.load()
    app = create_app(cfg, enable_background_tasks=True)
    uvicorn.run(
        app,
        host=cfg.env.app_host,
        port=cfg.env.app_port,
        log_level=cfg.env.log_level.lower(),
    )


if __name__ == "__main__":
    main()
