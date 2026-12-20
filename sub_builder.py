#!/usr/bin/env python3
"""Subscription, client config, deep-link, and local node latency builder."""

from __future__ import annotations

import base64
import concurrent.futures
import json
import os
import re
import socket
import ssl
import time
import urllib.parse
from typing import Any, Dict, List, Optional

DEFAULT_ENDPOINTS: List[Dict[str, Any]] = [
    {"host": "visa.cn", "port": 443, "label": "优选节点-01", "region": "官方优选"},
    {"host": "www.visa.com.sg", "port": 443, "label": "优选节点-02", "region": "新加坡入口"},
    {"host": "www.visa.com.hk", "port": 443, "label": "优选节点-03", "region": "香港入口"},
    {"host": "www.visa.com.tw", "port": 443, "label": "优选节点-04", "region": "台湾入口"},
    {"host": "www.visakorea.com", "port": 443, "label": "优选节点-05", "region": "韩国入口"},
    {"host": "www.visa.co.jp", "port": 443, "label": "优选节点-06", "region": "日本入口"},
    {"host": "usa.visa.com", "port": 443, "label": "优选节点-07", "region": "美国入口"},
    {"host": "myanmar.visa.com", "port": 443, "label": "优选节点-08", "region": "亚太入口"},
    {"host": "www.visa.com", "port": 443, "label": "优选节点-09", "region": "欧美入口"},
    {"host": "africa.visa.com", "port": 443, "label": "优选节点-10", "region": "全球入口"},
    {"host": "icook.hk", "port": 443, "label": "优选节点-11", "region": "香港入口"},
    {"host": "icook.tw", "port": 443, "label": "优选节点-12", "region": "台湾入口"},
    {"host": "shopify.com", "port": 443, "label": "优选节点-13", "region": "全球Anycast"},
    {"host": "time.is", "port": 443, "label": "优选节点-14", "region": "全球Anycast"},
    {"host": "www.gov.ua", "port": 443, "label": "优选节点-15", "region": "欧洲入口"},
    {"host": "www.csgo.com", "port": 443, "label": "优选节点-16", "region": "欧美入口"},
    {"host": "japan.com", "port": 443, "label": "优选节点-17", "region": "日本入口"},
    {"host": "singapore.com", "port": 443, "label": "优选节点-18", "region": "新加坡入口"},
    {"host": "skk.moe", "port": 443, "label": "优选节点-19", "region": "亚太优选"},
    {"host": "www.shopify.com", "port": 443, "label": "优选节点-20", "region": "全球Anycast"},
    {"host": "www.udemy.com", "port": 443, "label": "优选节点-21", "region": "美国入口"},
    {"host": "www.wto.org", "port": 443, "label": "优选节点-22", "region": "欧洲入口"},
    {"host": "www.who.int", "port": 443, "label": "优选节点-23", "region": "欧洲入口"},
    {"host": "www.ipget.net", "port": 443, "label": "优选节点-24", "region": "亚太入口"},
    {"host": "www.digitalocean.com", "port": 443, "label": "优选节点-25", "region": "欧美入口"},
    {"host": "www.cloudflare.com", "port": 443, "label": "优选节点-26", "region": "官方入口"},
    {"host": "cloudflare.182682.xyz", "port": 443, "label": "优选节点-27", "region": "社区优选"},
    {"host": "cdn.xn--b6gac.eu.org", "port": 443, "label": "优选节点-28", "region": "社区优选"},
    {"host": "edgetunnel.anycast.eu.org", "port": 443, "label": "优选节点-29", "region": "社区优选"},
    {"host": "bestcf.top", "port": 443, "label": "优选节点-30", "region": "社区优选"},
]


def parse_endpoints_text(raw_text: str, max_items: int = 80) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    for raw_line in (raw_text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        label = ""
        if "#" in line:
            line, label = line.split("#", 1)
            line, label = line.strip(), label.strip()
        if not line:
            continue
        host = line
        port = 443
        if ":" in line and not line.endswith("]"):
            if line.count(":") == 1:
                h, p = line.rsplit(":", 1)
                if p.isdigit() and 1 <= int(p) <= 65535:
                    host, port = h.strip(), int(p)
        host = host.strip("[]").strip()
        if not host or any(c.isspace() for c in host):
            continue
        key = f"{host.lower()}:{port}"
        if key in seen:
            continue
        seen.add(key)
        out.append({"host": host, "port": port, "label": label or f"自选优选-{len(out) + 1:02d}", "region": "自定义入口"})
        if len(out) >= max_items:
            break
    return out

UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
HOST_RE = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+$")


def normalize_host(value: str) -> str:
    s = (value or "").strip()
    if "://" in s:
        s = urllib.parse.urlparse(s).hostname or ""
    s = s.split("/")[0].split(":")[0].strip().lower().rstrip(".")
    if not s or not HOST_RE.fullmatch(s):
        raise ValueError("请输入合法的域名（例如 demo.pages.dev 或 node.example.com）")
    return s


def normalize_uuid(value: str) -> str:
    s = (value or "").strip().lower()
    if not UUID_RE.fullmatch(s):
        raise ValueError("UUID 格式不正确，应为 36 位标准 UUID（如 xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx）")
    return s


def normalize_ws_path(value: Optional[str]) -> str:
    s = (value or "/").strip()
    if not s:
        return "/"
    if not s.startswith("/"):
        s = "/" + s
    if re.search(r"[\s\x00-\x1f\x7f\"'<>]", s):
        raise ValueError("WebSocket 路径不能包含空格或特殊控制字符")
    return s


def full_ws_path(ws_path: str) -> str:
    p = normalize_ws_path(ws_path)
    if "ed=" in p:
        return p
    sep = "&" if "?" in p else "?"
    return f"{p}{sep}ed=2048"


def build_node_list(
    host: str,
    user_uuid: str,
    ws_path: str = "/",
    node_prefix: str = "CF节点",
    endpoints: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    eps = endpoints if endpoints else DEFAULT_ENDPOINTS
    all_eps = [{"host": host, "port": 443, "label": f"{node_prefix}-默认直连", "region": "默认入口"}, *eps]
    encoded_path = urllib.parse.quote(full_ws_path(ws_path), safe="")
    encoded_host = urllib.parse.quote(host, safe="")
    nodes: List[Dict[str, Any]] = []
    for idx, ep in enumerate(all_eps):
        ep_host = str(ep["host"]).strip()
        ep_port = int(ep.get("port") or 443)
        label = str(ep.get("label") or f"{node_prefix}-{idx + 1:02d}").strip()
        host_fmt = f"[{ep_host}]" if (":" in ep_host and not ep_host.startswith("[")) else ep_host
        vless_uri = (
            f"vless://{user_uuid}@{host_fmt}:{ep_port}"
            f"?encryption=none&security=tls&sni={encoded_host}&fp=chrome"
            f"&type=ws&host={encoded_host}&path={encoded_path}"
            f"#{urllib.parse.quote(label, safe='')}"
        )
        nodes.append(
            {
                "id": idx + 1,
                "label": label,
                "server": ep_host,
                "port": ep_port,
                "region": ep.get("region") or "优选入口",
                "uri": vless_uri,
            }
        )
    return nodes


def build_clash_yaml(
    host: str,
    user_uuid: str,
    ws_path: str = "/",
    node_prefix: str = "CF节点",
    endpoints: Optional[List[Dict[str, Any]]] = None,
) -> str:
    nodes = build_node_list(host, user_uuid, ws_path, node_prefix, endpoints)
    path_str = full_ws_path(ws_path)
    proxies_lines: List[str] = []
    names: List[str] = []
    for n in nodes:
        safe_name = n["label"].replace('"', "").replace("\n", "").replace("\r", "")
        names.append(safe_name)
        proxies_lines.append(
            "\n".join(
                [
                    f'  - name: "{safe_name}"',
                    "    type: vless",
                    f"    server: {n['server']}",
                    f"    port: {n['port']}",
                    f"    uuid: {user_uuid}",
                    "    udp: true",
                    "    tls: true",
                    f"    servername: {host}",
                    "    client-fingerprint: chrome",
                    "    network: ws",
                    "    ws-opts:",
                    f'      path: "{path_str}"',
                    "      headers:",
                    f"        Host: {host}",
                ]
            )
        )
    name_yaml = "\n".join(f'      - "{name}"' for name in names)
    return "\n".join(
        [
            "port: 7890",
            "socks-port: 7891",
            "allow-lan: false",
            "mode: rule",
            "log-level: info",
            "dns:",
            "  enable: true",
            "  enhanced-mode: fake-ip",
            "  nameserver:",
            "    - 223.5.5.5",
            "    - 119.29.29.29",
            "proxies:",
            "\n".join(proxies_lines),
            "proxy-groups:",
            '  - name: "节点选择"',
            "    type: select",
            "    proxies:",
            '      - "自动优选"',
            name_yaml,
            '  - name: "自动优选"',
            "    type: url-test",
            '    url: "https://www.gstatic.com/generate_204"',
            "    interval: 300",
            "    tolerance: 50",
            "    proxies:",
            name_yaml,
            "rules:",
            "  - GEOIP,CN,DIRECT",
            "  - MATCH,节点选择",
            "",
        ]
    )


def build_singbox_json(
    host: str,
    user_uuid: str,
    ws_path: str = "/",
    node_prefix: str = "CF节点",
    endpoints: Optional[List[Dict[str, Any]]] = None,
) -> str:
    nodes = build_node_list(host, user_uuid, ws_path, node_prefix, endpoints)
    path_str = full_ws_path(ws_path)
    tags: List[str] = []
    outbounds: List[Dict[str, Any]] = []
    for n in nodes:
        tags.append(n["label"])
        outbounds.append(
            {
                "type": "vless",
                "tag": n["label"],
                "server": n["server"],
                "server_port": n["port"],
                "uuid": user_uuid,
                "tls": {
                    "enabled": True,
                    "server_name": host,
                    "utls": {"enabled": True, "fingerprint": "chrome"},
                },
                "transport": {
                    "type": "ws",
                    "path": path_str,
                    "headers": {"Host": host},
                },
            }
        )
    doc = {
        "log": {"level": "info"},
        "outbounds": [
            {"type": "selector", "tag": "节点选择", "outbounds": ["自动优选", *tags], "default": "自动优选"},
            {
                "type": "urltest",
                "tag": "自动优选",
                "outbounds": tags,
                "url": "https://www.gstatic.com/generate_204",
                "interval": "5m",
            },
            *outbounds,
            {"type": "direct", "tag": "direct"},
        ],
    }
    return json.dumps(doc, indent=2, ensure_ascii=False)


def build_base64_sub(
    host: str,
    user_uuid: str,
    ws_path: str = "/",
    node_prefix: str = "CF节点",
    endpoints: Optional[List[Dict[str, Any]]] = None,
) -> str:
    nodes = build_node_list(host, user_uuid, ws_path, node_prefix, endpoints)
    raw = "\n".join(n["uri"] for n in nodes)
    return base64.b64encode(raw.encode("utf-8")).decode("ascii")


def build_subscription_bundle(
    host: str,
    user_uuid: str,
    ws_path: str = "/",
    node_prefix: str = "CF节点",
    endpoints: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    host = normalize_host(host)
    user_uuid = normalize_uuid(user_uuid)
    ws_path = normalize_ws_path(ws_path)
    nodes = build_node_list(host, user_uuid, ws_path, node_prefix, endpoints)
    universal_url = f"https://{host}/sub?token={urllib.parse.quote(user_uuid, safe='')}"
    clash_url = f"{universal_url}&target=clash"
    singbox_url = f"{universal_url}&target=singbox"
    base64_url = f"{universal_url}&target=base64"

    sub_b64_url = base64.b64encode(base64_url.encode("utf-8")).decode("ascii")
    return {
        "host": host,
        "uuid": user_uuid,
        "ws_path": ws_path,
        "admin_url": f"https://{host}/admin",
        "universal_url": universal_url,
        "clash_url": clash_url,
        "singbox_url": singbox_url,
        "base64_url": base64_url,
        "deep_links": {
            "clash": f"clash://install-config?url={urllib.parse.quote(clash_url, safe='')}&name={urllib.parse.quote('CF节点', safe='')}",
            "shadowrocket": f"shadowrocket://add/sub://{sub_b64_url}?remark={urllib.parse.quote('CF节点', safe='')}",
            "v2rayng": f"v2rayng://install-sub?url={urllib.parse.quote(base64_url, safe='')}&name={urllib.parse.quote('CF节点', safe='')}",
        },
        "clash_yaml": build_clash_yaml(host, user_uuid, ws_path, node_prefix, endpoints),
        "singbox_json": build_singbox_json(host, user_uuid, ws_path, node_prefix, endpoints),
        "base64_content": build_base64_sub(host, user_uuid, ws_path, node_prefix, endpoints),
        "nodes": nodes,
    }


def _probe_single_endpoint(ep: Dict[str, Any], sni_host: str, timeout: float = 3.5) -> Dict[str, Any]:
    server = str(ep["server"])
    port = int(ep.get("port") or 443)
    ctx = ssl.create_default_context()
    start = time.monotonic()
    try:
        with socket.create_connection((server, port), timeout=timeout) as sock:
            tcp_ms = int((time.monotonic() - start) * 1000)
            with ctx.wrap_socket(sock, server_hostname=sni_host) as tls_sock:
                tls_ms = int((time.monotonic() - start) * 1000)
                tls_sock.settimeout(timeout)
        return {
            "id": ep.get("id"),
            "label": ep.get("label"),
            "server": server,
            "port": port,
            "ok": True,
            "tcp_ms": tcp_ms,
            "latency_ms": tls_ms,
            "error": None,
        }
    except Exception as exc:
        return {
            "id": ep.get("id"),
            "label": ep.get("label"),
            "server": server,
            "port": port,
            "ok": False,
            "tcp_ms": None,
            "latency_ms": None,
            "error": type(exc).__name__,
        }


def test_endpoints_locally(
    sni_host: str,
    nodes: List[Dict[str, Any]],
    timeout: float = 3.5,
) -> Dict[str, Any]:
    sni_host = normalize_host(sni_host)
    proxy_env_detected = any(
        os.environ.get(k) for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
    )
    results: List[Dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        futs = [pool.submit(_probe_single_endpoint, n, sni_host, timeout) for n in nodes[:40]]
        for fut in concurrent.futures.as_completed(futs):
            results.append(fut.result())
    results.sort(key=lambda r: (not r["ok"], r["latency_ms"] if r["latency_ms"] is not None else 999999))
    ok_count = sum(1 for r in results if r["ok"])
    return {
        "ok": True,
        "sni_host": sni_host,
        "tested": len(results),
        "reachable": ok_count,
        "proxy_env_detected": proxy_env_detected,
        "results": results,
    }
