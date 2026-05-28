"""PEP 503 Simple repository API + caching file proxy."""

import asyncio
import os
import re
import time

import httpx
from starlette.applications import Starlette
from starlette.responses import FileResponse, HTMLResponse, Response
from starlette.routing import Route

from common import (
    FILES_DIR,
    FILES_UPSTREAM,
    INDEX_DIR,
    INDEX_TTL,
    MAX_CACHE_MB,
    PROXY,
    UPSTREAM,
)

_FILES_HOST_RE = re.compile(r'(["\'])https?://files\.pythonhosted\.org/')


def rewrite_links(html: str) -> str:
    return _FILES_HOST_RE.sub(r"\1/files/", html)


def safe_name(name: str) -> str:
    name = name.lower().strip("/")
    if not re.fullmatch(r"[a-z0-9._-]+", name):
        raise ValueError("invalid package name")
    return name


_client: httpx.AsyncClient | None = None


def http_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(120.0, connect=15.0),
            follow_redirects=True,
            headers={"User-Agent": "pypi-cache/1.0"},
            proxy=PROXY,
        )
    return _client


async def simple_root(request):
    r = await http_client().get(f"{UPSTREAM}/simple/", headers={"Accept": "text/html"})
    return HTMLResponse(r.text, status_code=r.status_code)


async def simple_package(request):
    try:
        name = safe_name(request.path_params["name"])
    except ValueError:
        return Response("invalid package name", status_code=400)

    cache_file = INDEX_DIR / f"{name}.html"
    fresh = cache_file.exists() and (time.time() - cache_file.stat().st_mtime) < INDEX_TTL
    if fresh:
        return HTMLResponse(cache_file.read_text(encoding="utf-8"))

    try:
        r = await http_client().get(
            f"{UPSTREAM}/simple/{name}/",
            headers={"Accept": "text/html"},
        )
    except httpx.RequestError as e:
        if cache_file.exists():
            return HTMLResponse(cache_file.read_text(encoding="utf-8"))
        return Response(f"upstream error: {e}", status_code=502)

    if r.status_code == 200:
        html = rewrite_links(r.text)
        cache_file.write_text(html, encoding="utf-8")
        return HTMLResponse(html)
    if cache_file.exists():
        return HTMLResponse(cache_file.read_text(encoding="utf-8"))
    return Response(r.text, status_code=r.status_code)


_inflight: dict[str, asyncio.Event] = {}


async def files(request):
    path = request.path_params["path"]
    if ".." in path.split("/"):
        return Response("bad path", status_code=400)

    local = FILES_DIR / path
    if local.is_file():
        # Touch mtime so this counts as "recently used" for LRU eviction.
        try:
            os.utime(local)
        except OSError:
            pass
        return FileResponse(local)

    event = _inflight.get(path)
    if event is not None:
        await event.wait()
        if local.is_file():
            return FileResponse(local)

    event = asyncio.Event()
    _inflight[path] = event
    try:
        local.parent.mkdir(parents=True, exist_ok=True)
        tmp = local.with_name(local.name + f".{os.getpid()}.tmp")
        url = f"{FILES_UPSTREAM}/{path}"
        try:
            async with http_client().stream("GET", url) as r:
                if r.status_code != 200:
                    return Response(status_code=r.status_code)
                with open(tmp, "wb") as f:
                    async for chunk in r.aiter_bytes(chunk_size=64 * 1024):
                        f.write(chunk)
            os.replace(tmp, local)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
    finally:
        event.set()
        _inflight.pop(path, None)

    if MAX_CACHE_MB > 0:
        asyncio.create_task(evict())
    return FileResponse(local)


_evict_lock = asyncio.Lock()


async def evict() -> None:
    """Drop oldest files until cache fits under 90% of MAX_CACHE_MB."""
    if MAX_CACHE_MB <= 0:
        return
    if _evict_lock.locked():
        return
    async with _evict_lock:
        await asyncio.to_thread(_evict_sync)


def _evict_sync() -> None:
    limit = MAX_CACHE_MB * 1024 * 1024
    target = limit * 9 // 10
    entries = []
    total = 0
    for f in FILES_DIR.rglob("*"):
        if f.is_file() and not f.name.endswith(".tmp"):
            try:
                st = f.stat()
            except OSError:
                continue
            entries.append((st.st_mtime, st.st_size, f))
            total += st.st_size
    if total <= limit:
        return
    entries.sort(key=lambda e: e[0])  # oldest first
    for _, size, f in entries:
        if total <= target:
            break
        try:
            f.unlink()
            total -= size
        except OSError:
            pass


app = Starlette(routes=[
    Route("/simple/", simple_root),
    Route("/simple/{name}/", simple_package),
    Route("/files/{path:path}", files),
])
