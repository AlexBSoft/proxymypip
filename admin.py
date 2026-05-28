"""Read-only HTML dashboard with cache statistics."""

import shutil
import time

from starlette.applications import Starlette
from starlette.responses import HTMLResponse
from starlette.routing import Route

from common import (
    CACHE_DIR,
    FILES_DIR,
    INDEX_DIR,
    MAX_CACHE_MB,
    START_TIME,
    UPSTREAM,
    fmt_duration,
    fmt_size,
    parse_filename,
)


def _collect_stats():
    files_info = []
    total_size = 0
    oldest = newest = None
    for f in FILES_DIR.rglob("*"):
        if f.is_file() and not f.name.endswith(".tmp"):
            try:
                st = f.stat()
            except OSError:
                continue
            files_info.append((f.name, st.st_size, st.st_mtime))
            total_size += st.st_size
            if oldest is None or st.st_mtime < oldest:
                oldest = st.st_mtime
            if newest is None or st.st_mtime > newest:
                newest = st.st_mtime
    return files_info, total_size, oldest, newest


def _render_table(headers, rows, empty_msg="—"):
    if not rows:
        return f'<table><tr><td style="text-align:center;color:#888;padding:1em">{empty_msg}</td></tr></table>'
    head = "".join(f"<th>{h}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _ago(ts: float) -> str:
    return fmt_duration(time.time() - ts) + " ago"


def _ts(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


async def dashboard(request):
    files_info, total_size, oldest, newest = _collect_stats()
    files_count = len(files_info)
    index_count = sum(1 for _ in INDEX_DIR.glob("*.html"))
    du = shutil.disk_usage(CACHE_DIR)

    by_pkg: dict[str, list[int]] = {}
    by_python: dict[str, int] = {}
    by_platform: dict[str, int] = {}
    wheels_count = wheels_size = 0
    sdists_count = sdists_size = 0
    unparsed = 0

    for name, size, _ in files_info:
        info = parse_filename(name)
        if info is None:
            unparsed += 1
            continue
        kind, pkg, _ver, py, plat = info
        agg = by_pkg.setdefault(pkg, [0, 0])
        agg[0] += size
        agg[1] += 1
        if kind == "wheel":
            wheels_count += 1
            wheels_size += size
            by_python[py] = by_python.get(py, 0) + 1
            by_platform[plat] = by_platform.get(plat, 0) + 1
        else:
            sdists_count += 1
            sdists_size += size

    top_by_size = sorted(by_pkg.items(), key=lambda x: -x[1][0])[:30]
    top_by_count = sorted(by_pkg.items(), key=lambda x: -x[1][1])[:30]
    largest = sorted(files_info, key=lambda x: -x[1])[:30]
    recent = sorted(files_info, key=lambda x: -x[2])[:30]
    eviction_preview = (
        sorted(files_info, key=lambda x: x[2])[:30] if MAX_CACHE_MB > 0 else []
    )

    limit_bytes = MAX_CACHE_MB * 1024 * 1024
    limit_pct = (total_size / limit_bytes * 100) if limit_bytes else None
    limit_card = (
        f'<div class="card"><b>{fmt_size(total_size)}</b>'
        f'<small>of {fmt_size(limit_bytes)} cap &middot; {limit_pct:.0f}%</small></div>'
        if limit_bytes else
        f'<div class="card"><b>{fmt_size(total_size)}</b><small>total cache</small></div>'
    )
    cards = f"""
      {limit_card}
      <div class="card"><b>{files_count}</b><small>cached files</small></div>
      <div class="card"><b>{index_count}</b><small>cached indexes</small></div>
      <div class="card"><b>{fmt_size(du.free)}</b><small>free on disk</small></div>
      <div class="card"><b>{fmt_duration(time.time() - START_TIME)}</b><small>uptime</small></div>
      <div class="card"><b>{_ago(newest) if newest else "—"}</b><small>newest file</small></div>
      <div class="card"><b>{_ago(oldest) if oldest else "—"}</b><small>oldest file</small></div>
    """

    if files_count:
        w_pct = wheels_size * 100 // max(total_size, 1)
        s_pct = 100 - w_pct
        composition = f"""
        <div class="bar">
          <span class="wheel" style="width:{w_pct}%">wheels {wheels_count} &middot; {fmt_size(wheels_size)}</span>
          <span class="sdist" style="width:{s_pct}%">sdists {sdists_count} &middot; {fmt_size(sdists_size)}</span>
        </div>
        """
        if unparsed:
            composition += f'<p class="meta">unparseable filenames: {unparsed}</p>'
    else:
        composition = '<p class="meta">cache is empty</p>'

    t_top_size = _render_table(
        ["package", "size", "files"],
        [(pkg, fmt_size(s), c) for pkg, (s, c) in top_by_size],
    )
    t_top_count = _render_table(
        ["package", "files", "size"],
        [(pkg, c, fmt_size(s)) for pkg, (s, c) in top_by_count],
    )
    t_largest = _render_table(
        ["file", "size", "cached"],
        [(n, fmt_size(s), _ts(m)) for n, s, m in largest],
    )
    t_recent = _render_table(
        ["file", "size", "cached"],
        [(n, fmt_size(s), _ts(m)) for n, s, m in recent],
    )
    t_python = _render_table(
        ["python tag", "wheels"],
        sorted(by_python.items(), key=lambda x: -x[1]),
        "no wheels yet",
    )
    t_platform = _render_table(
        ["platform", "wheels"],
        sorted(by_platform.items(), key=lambda x: -x[1]),
        "no wheels yet",
    )

    eviction_section = ""
    if MAX_CACHE_MB > 0:
        t_evict = _render_table(
            ["file", "size", "last used"],
            [(n, fmt_size(s), _ts(m)) for n, s, m in eviction_preview],
            "nothing to evict",
        )
        eviction_section = f"""
        <h2>Eviction candidates (oldest first, up to 30)</h2>
        <p class="meta">Files removed first when cache exceeds {fmt_size(limit_bytes)}.</p>
        {t_evict}
        """

    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>PyPI cache &middot; admin</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{{font:14px system-ui,-apple-system,sans-serif;max-width:1200px;margin:2em auto;padding:0 1em;color:#222;background:#fff}}
h1{{margin:0;font-size:24px}}
h2{{margin:2em 0 .5em;font-size:15px;color:#555;border-bottom:1px solid #eee;padding-bottom:.3em;text-transform:uppercase;letter-spacing:.5px}}
.meta{{color:#777;margin:.3em 0;font-size:12px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:.7em;margin:1em 0}}
.card{{padding:.9em 1.1em;background:#f5f7fa;border-radius:8px}}
.card b{{display:block;font-size:22px;color:#0066cc;margin-bottom:.15em}}
.card small{{color:#888;font-size:12px}}
.bar{{height:28px;background:#eee;border-radius:6px;overflow:hidden;display:flex;margin:.5em 0}}
.bar>span{{display:flex;align-items:center;padding:0 10px;color:white;font-size:12px;white-space:nowrap;overflow:hidden}}
.bar>.wheel{{background:#4a90e2}}
.bar>.sdist{{background:#7ed321}}
table{{width:100%;border-collapse:collapse;font-size:13px;table-layout:fixed}}
th,td{{text-align:left;padding:5px 10px;border-bottom:1px solid #eee;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
th{{background:#f7f7f7;font-weight:600;color:#555}}
tr:hover td{{background:#fafafa}}
td:nth-child(2),td:nth-child(3){{width:130px;color:#666}}
.split{{display:grid;grid-template-columns:1fr 1fr;gap:1.5em}}
@media (max-width:900px){{.split{{grid-template-columns:1fr}}}}
code{{background:#f0f0f0;padding:1px 5px;border-radius:3px;font-size:12px}}
footer{{margin-top:3em;padding-top:1em;border-top:1px solid #eee;color:#999;font-size:12px;text-align:center}}
</style></head><body>

<h1>PyPI cache</h1>
<p class="meta">upstream <code>{UPSTREAM}</code> &middot; cache <code>{CACHE_DIR}</code>
  &middot; disk {fmt_size(du.used)} used / {fmt_size(du.total)} total</p>

<div class="cards">{cards}</div>

<h2>Composition</h2>
{composition}

<div class="split">
  <div>
    <h2>Top packages by size</h2>
    {t_top_size}
  </div>
  <div>
    <h2>Top packages by file count</h2>
    {t_top_count}
  </div>
</div>

<div class="split">
  <div>
    <h2>Python tag distribution</h2>
    {t_python}
  </div>
  <div>
    <h2>Platform distribution</h2>
    {t_platform}
  </div>
</div>

<h2>Largest files</h2>
{t_largest}

<h2>Recently cached</h2>
{t_recent}

{eviction_section}

<footer>read-only dashboard &middot; proxymypip</footer>
</body></html>"""
    return HTMLResponse(html)


app = Starlette(routes=[Route("/", dashboard)])
