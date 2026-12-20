#!/usr/bin/env python3
"""一键部署工具 (cf-node-launcher) — 本地无状态 HTTP 服务（零第三方依赖，Python 3.9+ 标准库）."""

from __future__ import annotations

import argparse
import http.server
import json
import mimetypes
import os
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Tuple

from cf_api import (
    CloudflareError,
    bind_custom_domain,
    check_domain_readiness,
    deploy_edgetunnel_pages,
    list_account_projects,
    recover_pages_project,
    update_kv_meta,
    verify_token_and_inspect,
)
from proxy_screener import auto_hunt_proxyips, screen_proxyip_candidates
from sub_builder import (
    DEFAULT_ENDPOINTS,
    build_base64_sub,
    build_clash_yaml,
    build_singbox_json,
    build_subscription_bundle,
    normalize_host,
    normalize_uuid,
    normalize_ws_path,
    parse_endpoints_text,
    test_endpoints_locally,
)

ROOT_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = ROOT_DIR / "public"
MAX_JSON_BODY = 1_048_576


def _json_response(handler: http.server.BaseHTTPRequestHandler, status: int, payload: Dict[str, Any]) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    handler.wfile.write(body)


def _text_response(
    handler: http.server.BaseHTTPRequestHandler,
    status: int,
    text: str,
    content_type: str,
    filename: str = "",
) -> None:
    body = text.encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    if filename:
        handler.send_header("Content-Disposition", f'attachment; filename="{filename}"')
    handler.end_headers()
    handler.wfile.write(body)


def _read_json_body(handler: http.server.BaseHTTPRequestHandler) -> Dict[str, Any]:
    raw_len = handler.headers.get("Content-Length", "0")
    try:
        length = int(raw_len)
    except ValueError:
        raise ValueError("无效的 Content-Length") from None
    if length < 0 or length > MAX_JSON_BODY:
        raise ValueError("请求体超过限制")
    raw = handler.rfile.read(length) if length else b"{}"
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("请求体必须为 JSON 对象")
    return data


def _serve_static(handler: http.server.BaseHTTPRequestHandler, url_path: str) -> None:
    rel = url_path.lstrip("/") or "index.html"
    candidate = (PUBLIC_DIR / rel).resolve()
    if PUBLIC_DIR.resolve() not in candidate.parents and candidate != PUBLIC_DIR.resolve():
        _json_response(handler, 403, {"ok": False, "error": "禁止访问"})
        return
    if candidate.is_dir():
        candidate = candidate / "index.html"
    if not candidate.exists() or not candidate.is_file():
        _json_response(handler, 404, {"ok": False, "error": "文件不存在"})
        return
    ctype, _ = mimetypes.guess_type(str(candidate))
    if candidate.suffix == ".js":
        ctype = "application/javascript; charset=utf-8"
    elif candidate.suffix == ".css":
        ctype = "text/css; charset=utf-8"
    elif candidate.suffix == ".html":
        ctype = "text/html; charset=utf-8"
    elif candidate.suffix == ".svg":
        ctype = "image/svg+xml"
    data = candidate.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", ctype or "application/octet-stream")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(data)


def dispatch_api_post(path: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    try:
        if path == "/api/verify-token":
            res = verify_token_and_inspect(str(body.get("token") or ""))
            return 200, res

        if path == "/api/list-projects":
            projects = list_account_projects(str(body.get("token") or ""), str(body.get("account_id") or ""))
            return 200, {"ok": True, "projects": projects}

        if path == "/api/deploy":
            res = deploy_edgetunnel_pages(
                token=str(body.get("token") or ""),
                account_id=str(body.get("account_id") or ""),
                project_name=body.get("project_name"),
                user_uuid=body.get("uuid"),
                admin_password=body.get("admin_password"),
                ws_path=str(body.get("ws_path") or "/"),
                proxy_ip=str(body.get("proxy_ip") or ""),
                outbound_proxy=str(body.get("outbound_proxy") or ""),
                custom_domain=body.get("custom_domain"),
                node_prefix=str(body.get("node_prefix") or "CF节点"),
            )
            return 200, res

        if path == "/api/update-kv-config":
            endpoints = body.get("endpoints")
            if isinstance(body.get("endpoints_text"), str) and body["endpoints_text"].strip():
                endpoints = parse_endpoints_text(body["endpoints_text"])
            res = update_kv_meta(
                token=str(body.get("token") or ""),
                account_id=str(body.get("account_id") or ""),
                project_name=str(body.get("project_name") or ""),
                kv_id=body.get("kv_namespace_id"),
                proxy_ip=body.get("proxy_ip") if "proxy_ip" in body else None,
                outbound_proxy=body.get("outbound_proxy") if "outbound_proxy" in body else None,
                endpoints=endpoints if isinstance(endpoints, list) else None,
            )
            return 200, res

        if path == "/api/screen-proxyips":
            res = screen_proxyip_candidates(str(body.get("candidates_text") or ""))
            return 200, res

        if path == "/api/auto-hunt-proxyips":
            res = auto_hunt_proxyips(
                region=str(body.get("region") or "ALL"),
                custom_feed_url=str(body.get("custom_feed_url") or ""),
            )
            return 200, res

        if path == "/api/recover-pages":
            res = recover_pages_project(
                token=str(body.get("token") or ""),
                account_id=str(body.get("account_id") or ""),
                project_name=str(body.get("project_name") or ""),
            )
            return 200, res

        if path == "/api/bind-domain":
            bind_res = bind_custom_domain(
                token=str(body.get("token") or ""),
                account_id=str(body.get("account_id") or ""),
                project_name=str(body.get("project_name") or ""),
                domain=str(body.get("domain") or ""),
                kv_id=body.get("kv_namespace_id"),
            )
            if body.get("uuid"):
                bind_res["subscription"] = build_subscription_bundle(
                    host=bind_res["hostname"],
                    user_uuid=str(body["uuid"]),
                    ws_path=str(body.get("ws_path") or "/"),
                    node_prefix=str(body.get("node_prefix") or "CF节点"),
                )
            return 200, bind_res

        if path == "/api/check-domain":
            res = check_domain_readiness(
                host=str(body.get("host") or ""),
                token=body.get("token"),
                account_id=body.get("account_id"),
                project_name=body.get("project_name"),
            )
            return 200, res

        if path == "/api/quick-sub":
            custom_eps = (
                parse_endpoints_text(str(body.get("endpoints_text") or ""))
                if body.get("endpoints_text")
                else None
            )
            sub = build_subscription_bundle(
                host=str(body.get("host") or ""),
                user_uuid=str(body.get("uuid") or ""),
                ws_path=str(body.get("ws_path") or "/"),
                node_prefix=str(body.get("node_prefix") or "CF节点"),
                endpoints=custom_eps if custom_eps else None,
            )
            return 200, {"ok": True, "subscription": sub}

        if path == "/api/test-nodes":
            sni_host = str(body.get("host") or "")
            raw_nodes = body.get("nodes")
            if isinstance(raw_nodes, list) and raw_nodes:
                nodes = raw_nodes
            else:
                nodes = [
                    {"id": idx + 1, "label": ep["label"], "server": ep["host"], "port": ep["port"]}
                    for idx, ep in enumerate(DEFAULT_ENDPOINTS)
                ]
            res = test_endpoints_locally(sni_host, nodes)
            return 200, res

        return 404, {"ok": False, "error": "未知接口路径"}
    except CloudflareError as exc:
        return exc.status, {"ok": False, "error": str(exc), "code": exc.code}
    except ValueError as exc:
        return 400, {"ok": False, "error": str(exc)}
    except Exception as exc:
        return 500, {"ok": False, "error": f"本地服务处理异常：{type(exc).__name__}"}


class LauncherHandler(http.server.BaseHTTPRequestHandler):
    server_version = "CFNodeLauncher/1.2"

    def log_message(self, fmt: str, *args: object) -> None:
        # Keep logs clean and never print sensitive payloads
        sys.stderr.write(f"[一键部署工具] {self.address_string()} - {fmt % args}\n")

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/api/health":
            _json_response(
                self,
                200,
                {
                    "ok": True,
                    "mode": "local",
                    "app": "一键部署工具",
                    "version": "1.2.0",
                    "python": sys.version.split()[0],
                    "default_endpoints": len(DEFAULT_ENDPOINTS),
                },
            )
            return

        if parsed.path == "/api/sub":
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                host = normalize_host((qs.get("host") or [""])[0])
                user_uuid = normalize_uuid((qs.get("uuid") or [""])[0])
                ws_path = normalize_ws_path((qs.get("path") or ["/"])[0])
                target = ((qs.get("target") or ["clash"])[0]).lower()
                prefix = (qs.get("name") or ["CF节点"])[0] or "CF节点"
            except ValueError as exc:
                _json_response(self, 400, {"ok": False, "error": str(exc)})
                return

            if target == "clash":
                _text_response(
                    self,
                    200,
                    build_clash_yaml(host, user_uuid, ws_path, prefix),
                    "text/yaml; charset=utf-8",
                    "cf-node-clash.yaml",
                )
            elif target in ("singbox", "sing-box"):
                _text_response(
                    self,
                    200,
                    build_singbox_json(host, user_uuid, ws_path, prefix),
                    "application/json; charset=utf-8",
                    "cf-node-singbox.json",
                )
            else:
                _text_response(
                    self,
                    200,
                    build_base64_sub(host, user_uuid, ws_path, prefix),
                    "text/plain; charset=utf-8",
                    "cf-node-base64.txt",
                )
            return

        _serve_static(self, parsed.path)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if not parsed.path.startswith("/api/"):
            _json_response(self, 404, {"ok": False, "error": "未知路径"})
            return
        try:
            body = _read_json_body(self)
        except Exception as exc:
            _json_response(self, 400, {"ok": False, "error": f"无效请求：{exc}"})
            return
        status, payload = dispatch_api_post(parsed.path, body)
        _json_response(self, status, payload)


def run_server(host: str = "127.0.0.1", port: int = 8787) -> None:
    httpd = http.server.ThreadingHTTPServer((host, port), LauncherHandler)
    print(f"一键部署工具已启动：http://{host}:{port}", flush=True)
    print("按 Ctrl+C 停止服务。所有 Cloudflare API Token 仅在内存中使用，不落盘、不上传第三方。", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭一键部署工具...", flush=True)
    finally:
        httpd.server_close()


def main() -> int:
    parser = argparse.ArgumentParser(description="一键部署工具 — 本地 Cloudflare Pages EdgeTunnel 可视化部署台")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"), help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8787")), help="监听端口（默认 8787）")
    args = parser.parse_args()
    run_server(args.host, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
