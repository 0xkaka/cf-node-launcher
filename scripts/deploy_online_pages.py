#!/usr/bin/env python3
"""Direct-upload `dist_cf_pages/` (static assets + `_worker.js`) to a Cloudflare Pages project.

Reads Cloudflare API Token strictly from `CF_ONLINE_TOKEN` environment variable (never persisted,
never printed). Requires only `Account Settings: Read` + `Cloudflare Pages: Edit`.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cf_api import CloudflareError, build_multipart_form, cf_request, validate_token_format  # noqa: E402
from scripts.build_cf_pages import build_bundle  # noqa: E402


def _content_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".html":
        return "text/html; charset=utf-8"
    if ext == ".css":
        return "text/css; charset=utf-8"
    if ext == ".js":
        return "application/javascript; charset=utf-8"
    if ext == ".txt":
        return "text/plain; charset=utf-8"
    if ext == ".svg":
        return "image/svg+xml"
    ctype, _ = mimetypes.guess_type(str(path))
    return ctype or "application/octet-stream"


def deploy_online(project_name: str, account_id: str = "") -> dict:
    token = validate_token_format(os.environ.get("CF_ONLINE_TOKEN", ""))

    # 1. Verify token and pick account (safety check: inspect accounts first)
    v = cf_request("GET", "/user/tokens/verify", token)
    if (v.get("result") or {}).get("status") != "active":
        raise CloudflareError("CF_ONLINE_TOKEN 未处于激活状态。", status=401)

    accts = (cf_request("GET", "/accounts?per_page=50", token)).get("result") or []
    if not accts:
        raise CloudflareError("无法读取账号信息，请确认包含 Account Settings: Read 权限。", status=403)
    acct_id = account_id.strip() or str(accts[0]["id"])
    acct_name = next((a.get("name") for a in accts if a.get("id") == acct_id), acct_id)

    # 2. Build fresh bundle
    dist_dir = build_bundle()

    # 3. Create or verify Pages project
    pages_host = f"{project_name}.pages.dev"
    prod_cfg = {"compatibility_date": "2024-09-23"}
    try:
        res = cf_request(
            "POST",
            f"/accounts/{acct_id}/pages/projects",
            token,
            json_body={
                "name": project_name,
                "production_branch": "main",
                "deployment_configs": {"production": prod_cfg, "preview": prod_cfg},
            },
        )
        pages_host = (res.get("result") or {}).get("subdomain") or pages_host
    except CloudflareError as exc:
        if exc.code == 8000007:
            res = cf_request(
                "GET",
                f"/accounts/{acct_id}/pages/projects/{project_name}",
                token,
            )
            pages_host = (res.get("result") or {}).get("subdomain") or pages_host
        else:
            raise

    # 4. Obtain Direct Upload JWT & upload all static files (except _worker.js)
    tok_res = cf_request("GET", f"/accounts/{acct_id}/pages/projects/{project_name}/upload-token", token)
    upload_jwt = (tok_res.get("result") or {}).get("jwt")
    if not upload_jwt:
        raise CloudflareError("未能获取 Cloudflare Pages Direct Upload 凭证。", status=502)

    assets_payload = []
    manifest = {}
    hashes = []
    for p in sorted(dist_dir.iterdir()):
        if not p.is_file() or p.name == "_worker.js":
            continue
        raw = p.read_bytes()
        h = hashlib.md5(raw).hexdigest()
        manifest[f"/{p.name}"] = h
        hashes.append(h)
        assets_payload.append(
            {
                "key": h,
                "value": base64.b64encode(raw).decode("ascii"),
                "metadata": {"contentType": _content_type(p)},
                "base64": True,
            }
        )

    cf_request("POST", "/pages/assets/upload", upload_jwt, json_body=assets_payload)
    cf_request("POST", "/pages/assets/upsert-hashes", upload_jwt, json_body={"hashes": hashes})

    # 5. Multipart deploy manifest + _worker.js
    worker_bytes = (dist_dir / "_worker.js").read_bytes()
    ctype, body = build_multipart_form(
        fields=[("manifest", json.dumps(manifest)), ("branch", "main")],
        files=[("_worker.js", "_worker.js", "application/javascript", worker_bytes)],
    )
    dep_res = cf_request(
        "POST",
        f"/accounts/{acct_id}/pages/projects/{project_name}/deployments",
        token,
        raw_body=body,
        content_type=ctype,
        timeout=60,
    )
    dep = dep_res.get("result") or {}
    return {
        "ok": True,
        "account_name": acct_name,
        "account_id": acct_id,
        "project_name": project_name,
        "pages_url": f"https://{pages_host}",
        "deployment_id": dep.get("id") or "",
        "deployment_url": dep.get("url") or f"https://{pages_host}",
        "assets_count": len(manifest),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Deploy online edition to Cloudflare Pages")
    parser.add_argument("--project", default="cf-edge-kit", help="Neutral Cloudflare Pages project name")
    parser.add_argument("--account-id", default="", help="Optional explicit Cloudflare Account ID")
    args = parser.parse_args()
    out = deploy_online(args.project, args.account_id)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
