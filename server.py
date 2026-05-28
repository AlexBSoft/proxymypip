"""Entrypoint: runs proxy and admin in one process on separate ports."""

import asyncio

import uvicorn

import admin
import proxy
from common import ADMIN_PORT, PROXY_PORT, ensure_dirs


class _SecondaryServer(uvicorn.Server):
    """Second uvicorn instance in the same event loop must not install
    signal handlers — the first one already owns SIGINT/SIGTERM."""

    def install_signal_handlers(self) -> None:
        return


def _config(app, port: int, log_level: str) -> uvicorn.Config:
    # lifespan="off": neither app uses startup/shutdown hooks; default "auto"
    # makes uvicorn log "Waiting for application startup." and (under two
    # competing servers) sometimes never log completion.
    return uvicorn.Config(
        app,
        host="0.0.0.0",
        port=port,
        log_level=log_level,
        access_log=True,
        lifespan="off",
    )


async def main():
    ensure_dirs()
    proxy_server = uvicorn.Server(_config(proxy.app, PROXY_PORT, "info"))
    admin_server = _SecondaryServer(_config(admin.app, ADMIN_PORT, "warning"))
    print(
        f"pypi-cache ready: proxy on :{PROXY_PORT}/simple/  "
        f"admin on :{ADMIN_PORT}/",
        flush=True,
    )
    await asyncio.gather(proxy_server.serve(), admin_server.serve())


if __name__ == "__main__":
    asyncio.run(main())
