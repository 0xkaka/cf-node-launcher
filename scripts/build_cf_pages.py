#!/usr/bin/env python3
"""Build Cloudflare Pages Advanced Mode bundle (`dist_cf_pages/`) from `public/` + `online/worker_template.js`.

Embeds `sub_builder.DEFAULT_ENDPOINTS` and `templates/edgetunnel_worker.js` directly into `_worker.js`
so local Python and online Cloudflare Pages versions stay 100% in sync with zero npm dependencies.
"""

from __future__ import annotations

import base64
import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sub_builder import DEFAULT_ENDPOINTS  # noqa: E402


def build_bundle(out_dir: Path | None = None) -> Path:
    dest = out_dir or (ROOT / "dist_cf_pages")
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)

    # 1. Copy static assets from public/
    public_dir = ROOT / "public"
    for item in public_dir.iterdir():
        if item.is_file() and not item.name.startswith("."):
            shutil.copy2(item, dest / item.name)

    # Mark online bundle HTML synchronously so first-time online visitors get a zero-flash gate
    index_html = dest / "index.html"
    if index_html.is_file():
        html_src = index_html.read_text(encoding="utf-8")
        assert '<html lang="zh-CN">' in html_src, 'Expected <html lang="zh-CN"> in public/index.html'
        index_html.write_text(
            html_src.replace('<html lang="zh-CN">', '<html lang="zh-CN" data-online="1">', 1),
            encoding="utf-8",
        )

    # 2. Add robots.txt (disallow crawling of utility control panel)
    robots_bytes = b"User-agent: *\nDisallow: /\n"
    (dest / "robots.txt").write_bytes(robots_bytes)

    # 3. Render _worker.js with embedded DEFAULT_ENDPOINTS + EdgeTunnel worker template
    worker_tpl = (ROOT / "online" / "worker_template.js").read_text(encoding="utf-8")
    edgetunnel_src = (ROOT / "templates" / "edgetunnel_worker.js").read_text(encoding="utf-8")
    robots_md5 = hashlib.md5(robots_bytes).hexdigest()
    robots_b64 = base64.b64encode(robots_bytes).decode("ascii")

    rendered = (
        worker_tpl
        .replace("__DEFAULT_ENDPOINTS_JSON__", json.dumps(DEFAULT_ENDPOINTS, ensure_ascii=False))
        .replace("__EDGETUNNEL_TEMPLATE_JSON__", json.dumps(edgetunnel_src, ensure_ascii=False))
        .replace("__ROBOTS_MD5_JSON__", json.dumps(robots_md5))
        .replace("__ROBOTS_B64_JSON__", json.dumps(robots_b64))
    )
    (dest / "_worker.js").write_text(rendered, encoding="utf-8")
    return dest


if __name__ == "__main__":
    out = build_bundle()
    files = sorted(p.name for p in out.iterdir() if p.is_file())
    print(f"Built Cloudflare Pages bundle in {out}: {', '.join(files)}")
