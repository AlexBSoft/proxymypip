"""Entrypoint: runs proxy and admin in one process on separate ports."""

import asyncio

import uvicorn

import admin
import proxy
from common import ADMIN_PORT, PROXY_PORT, ensure_dirs


async def _serve(app, port: int, log_level: str = "info"):
    cfg = uvicorn.Config(
        app, host="0.0.0.0", port=port, log_level=log_level, access_log=True,
    )
    await uvicorn.Server(cfg).serve()


async def main():
    ensure_dirs()
    await asyncio.gather(
        _serve(proxy.app, PROXY_PORT, log_level="info"),
        _serve(admin.app, ADMIN_PORT, log_level="warning"),
    )


if __name__ == "__main__":
    asyncio.run(main())
