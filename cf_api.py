#!/usr/bin/env python3
"""Stateless Cloudflare REST API v4 client for 一键部署工具 (cf-node-launcher).

Zero third-party dependencies (Python 3.9+ stdlib only).
Never persists user API tokens to disk or prints them to logs.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import ssl
import string
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sub_builder import (
    DEFAULT_ENDPOINTS,
    build_subscription_bundle,
    normalize_host,
    normalize_uuid,
    normalize_ws_path,
)

CF_API_BASE = "https://api.cloudflare.com/client/v4"
TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "edgetunnel_worker.js"
PROJECT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,56}[a-z0-9]$")

FREE_SECOND_LEVEL_SUFFIXES = (
    "ccwu.cc",
    "cc.cd",
    "us.ci",
    "de5.net",
    "us.kg",
    "dpdns.org",
    "eu.org",
    "qzz.io",
    "xx.kg",
)


class CloudflareError(RuntimeError):
    def __init__(self, message: str, status: int = 400, code: Optional[int] = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def validate_token_format(token: str) -> str:
    t = (token or "").strip()
    if not t or len(t) < 20 or any(c.isspace() or ord(c) < 33 or ord(c) > 126 for c in t):
        raise CloudflareError("Cloudflare API Token 格式不正确，请确认已完整复制（不要包含空格或换行）。", status=400)
    return t


def _js_escape(value: str) -> str:
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace("\n", "\\n")
        .replace("\r", "")
    )


def render_edgetunnel_worker(
    *,
    user_uuid: str,
    proxy_ip: str = "",
    outbound_proxy: str = "",
    ws_path: str = "/",
    admin_password: str = "",
    node_prefix: str = "CF节点",
) -> bytes:
    src = TEMPLATE_PATH.read_text(encoding="utf-8")
    rendered = (
        src.replace("__YUNFAN_UUID__", _js_escape(user_uuid))
        .replace("__YUNFAN_PROXYIP__", _js_escape(proxy_ip))
        .replace("__YUNFAN_OUTBOUND_PROXY__", _js_escape(outbound_proxy))
        .replace("__YUNFAN_WS_PATH__", _js_escape(ws_path))
        .replace("__YUNFAN_ADMIN_PASSWORD__", _js_escape(admin_password))
        .replace("__YUNFAN_NODE_PREFIX__", _js_escape(node_prefix))
    )
    return rendered.encode("utf-8")


def build_multipart_form(
    fields: List[Tuple[str, str]],
    files: List[Tuple[str, str, str, bytes]],
) -> Tuple[str, bytes]:
    boundary = "----CFNodeBoundary" + secrets.token_hex(12)
    chunks: List[bytes] = []
    for name, value in fields:
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(value.encode("utf-8"))
        chunks.append(b"\r\n")
    for name, filename, content_type, data in files:
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(
            f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'.encode("utf-8")
        )
        chunks.append(f"Content-Type: {content_type}\r\n\r\n".encode("ascii"))
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    return f"multipart/form-data; boundary={boundary}", b"".join(chunks)


def _friendly_cf_error(status: int, payload: Dict[str, Any], default_msg: str) -> CloudflareError:
    errors = payload.get("errors") if isinstance(payload, dict) else None
    code = None
    msg = default_msg
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        code = errors[0].get("code")
        raw_msg = str(errors[0].get("message") or "").strip()
        if status in (401, 403) or code in (9109, 10000):
            msg = f"Cloudflare 权限不足或 Token 无效（{raw_msg or f'HTTP {status}'}）。请确认已按指引勾选 Account 级 Pages、Workers KV、Account Settings 权限。"
        elif code == 8000007:
            msg = "同名 Pages 项目已存在，请换一个项目名或直接从已有项目恢复。"
        elif code == 8000015:
            msg = "该自定义域名已绑定到当前或其它 Pages 项目。"
        elif raw_msg:
            msg = f"Cloudflare API 返回错误：{raw_msg}"
    return CloudflareError(msg, status=status or 502, code=code)


def cf_request(
    method: str,
    path: str,
    token: str,
    *,
    json_body: Any = None,
    raw_body: Optional[bytes] = None,
    content_type: Optional[str] = None,
    timeout: int = 30,
    expect_raw_text: bool = False,
) -> Any:
    url = f"{CF_API_BASE}{path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": "cf-node-launcher/1.2",
    }
    data: Optional[bytes] = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif raw_body is not None:
        data = raw_body
        if content_type:
            headers["Content-Type"] = content_type

    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(8_388_608)
            if expect_raw_text:
                return raw.decode("utf-8", errors="replace")
            payload = json.loads(raw.decode("utf-8", errors="replace"))
            if isinstance(payload, dict) and payload.get("success") is False:
                raise _friendly_cf_error(resp.status, payload, "Cloudflare 请求失败")
            return payload
    except urllib.error.HTTPError as exc:
        body_bytes = exc.read(1_048_576) if exc.fp else b""
        try:
            payload = json.loads(body_bytes.decode("utf-8", errors="replace"))
        except Exception:
            payload = {}
        raise _friendly_cf_error(exc.code, payload, f"Cloudflare 接口返回 HTTP {exc.code}") from None
    except urllib.error.URLError as exc:
        raise CloudflareError(f"无法连接 Cloudflare API（{exc.reason}），请检查网络或代理设置。", status=502) from None
    except TimeoutError:
        raise CloudflareError("连接 Cloudflare API 超时，请稍后重试。", status=504) from None


def verify_token_and_inspect(token: str) -> Dict[str, Any]:
    token = validate_token_format(token)
    verify_res = cf_request("GET", "/user/tokens/verify", token)
    token_status = (verify_res.get("result") or {}).get("status")
    if token_status != "active":
        raise CloudflareError("该 API Token 未处于激活状态，请重新创建。", status=401)

    acct_res = cf_request("GET", "/accounts?per_page=50", token)
    raw_accounts = acct_res.get("result") or []
    if not raw_accounts:
        raise CloudflareError(
            "无法读取 Cloudflare 账户列表。请确认 Token 分类选择了「账户（Account）」而非「用户（User）」，且包含 Account Settings: Read 权限。",
            status=403,
        )

    accounts = [{"id": a.get("id"), "name": a.get("name") or a.get("id")} for a in raw_accounts if a.get("id")]

    # Check whether DNS/Zone permissions are granted on this token
    has_dns_permission = False
    zones: List[Dict[str, str]] = []
    try:
        z_res = cf_request("GET", "/zones?per_page=50", token, timeout=15)
        raw_zones = z_res.get("result") or []
        has_dns_permission = True
        zones = [
            {"id": z.get("id"), "name": z.get("name"), "status": z.get("status") or ""}
            for z in raw_zones
            if z.get("id") and z.get("name")
        ]
    except CloudflareError:
        has_dns_permission = False

    # List existing Pages projects on the primary account
    primary_account_id = accounts[0]["id"]
    projects_by_account: Dict[str, List[Dict[str, Any]]] = {}
    pages_permission_ok = True
    try:
        p_res = cf_request("GET", f"/accounts/{primary_account_id}/pages/projects", token, timeout=20)
        raw_projects = p_res.get("result") or []
        projects_by_account[primary_account_id] = [
            _summarize_project(p) for p in raw_projects if isinstance(p, dict) and p.get("name")
        ]
    except CloudflareError as exc:
        if exc.status in (401, 403):
            pages_permission_ok = False
        projects_by_account[primary_account_id] = []

    if not pages_permission_ok:
        raise CloudflareError(
            "该 Token 缺少 Cloudflare Pages 权限，请按第 1 步指引勾选 Account -> Cloudflare Pages -> Edit。",
            status=403,
        )

    return {
        "ok": True,
        "token_status": token_status,
        "accounts": accounts,
        "default_account_id": primary_account_id,
        "has_dns_permission": has_dns_permission,
        "zones": zones,
        "existing_projects": projects_by_account.get(primary_account_id, []),
    }


def _summarize_project(p: Dict[str, Any]) -> Dict[str, Any]:
    prod_cfg = ((p.get("deployment_configs") or {}).get("production")) or {}
    kv_bindings = prod_cfg.get("kv_namespaces") or {}
    env_vars = prod_cfg.get("env_vars") or {}
    is_managed = bool(
        str(p.get("name", "")).startswith(("cfnode-", "yunfan-"))
        or ("UUID" in env_vars)
        or ("KV" in kv_bindings)
    )
    return {
        "name": p.get("name"),
        "subdomain": p.get("subdomain") or f"{p.get('name')}.pages.dev",
        "domains": p.get("domains") or [],
        "created_on": p.get("created_on") or "",
        "is_managed": is_managed,
    }


def list_account_projects(token: str, account_id: str) -> List[Dict[str, Any]]:
    token = validate_token_format(token)
    p_res = cf_request("GET", f"/accounts/{account_id}/pages/projects", token, timeout=20)
    return [_summarize_project(p) for p in (p_res.get("result") or []) if isinstance(p, dict) and p.get("name")]


def _generate_password(length: int = 14) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _sanitize_project_name(raw_name: Optional[str]) -> str:
    if not raw_name or not raw_name.strip():
        return f"cfnode-{secrets.token_hex(4)}"
    name = raw_name.strip().lower()
    if not PROJECT_NAME_RE.fullmatch(name):
        raise CloudflareError(
            "项目名称仅支持小写字母、数字和连字符（3~58位，且不能以连字符开头或结尾）。",
            status=400,
        )
    return name


def _ensure_kv_namespace(token: str, account_id: str, title: str) -> str:
    try:
        res = cf_request(
            "POST",
            f"/accounts/{account_id}/storage/kv/namespaces",
            token,
            json_body={"title": title},
        )
        kv_id = (res.get("result") or {}).get("id")
        if kv_id:
            return str(kv_id)
    except CloudflareError as exc:
        if exc.status in (401, 403):
            raise CloudflareError(
                "创建 Workers KV 失败：Token 缺少 Workers KV Storage: Edit 权限。", status=403
            ) from None
        # Might already exist — try finding it by title
        list_res = cf_request("GET", f"/accounts/{account_id}/storage/kv/namespaces?per_page=100", token)
        for ns in list_res.get("result") or []:
            if isinstance(ns, dict) and ns.get("title") == title and ns.get("id"):
                return str(ns["id"])
        raise
    raise CloudflareError("创建 Workers KV 空间失败，未返回命名空间 ID。", status=502)


def _kv_put_json(token: str, account_id: str, kv_id: str, key: str, value: Dict[str, Any]) -> None:
    cf_request(
        "PUT",
        f"/accounts/{account_id}/storage/kv/namespaces/{kv_id}/values/{urllib.parse.quote(key, safe='')}",
        token,
        raw_body=json.dumps(value, ensure_ascii=False).encode("utf-8"),
        content_type="text/plain; charset=utf-8",
    )


def _kv_get_json(token: str, account_id: str, kv_id: str, key: str) -> Optional[Dict[str, Any]]:
    try:
        text = cf_request(
            "GET",
            f"/accounts/{account_id}/storage/kv/namespaces/{kv_id}/values/{urllib.parse.quote(key, safe='')}",
            token,
            expect_raw_text=True,
        )
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _normalize_bind_hostname(raw_domain: str) -> str:
    host = normalize_host(raw_domain)
    parts = host.split(".")
    # If user typed apex domain (e.g. example.com or myname.ccwu.cc), attach a clean subdomain `node.`
    if len(parts) == 2:
        return f"node.{host}"
    if len(parts) == 3 and ".".join(parts[-2:]) in FREE_SECOND_LEVEL_SUFFIXES:
        return f"node.{host}"
    return host


def bind_custom_domain(
    *,
    token: str,
    account_id: str,
    project_name: str,
    domain: str,
    kv_id: Optional[str] = None,
) -> Dict[str, Any]:
    token = validate_token_format(token)
    hostname = _normalize_bind_hostname(domain)
    pages_target = f"{project_name}.pages.dev"

    # 1. Locate Cloudflare Zone
    z_res = cf_request("GET", "/zones?per_page=50", token)
    zones = z_res.get("result") or []
    matched_zone = None
    best_len = -1
    for z in zones:
        z_name = str(z.get("name") or "").lower().rstrip(".")
        if not z_name:
            continue
        if hostname == z_name or hostname.endswith("." + z_name):
            if len(z_name) > best_len:
                best_len = len(z_name)
                matched_zone = z
    if not matched_zone:
        raise CloudflareError(
            f"当前 Cloudflare 账号下未找到与 {hostname} 匹配的托管域名（Zone）。请先将域名的 NS 托管进 Cloudflare，并确保 Token 具有 Zone:Read 和 DNS:Edit 权限。",
            status=400,
        )
    zone_id = matched_zone["id"]

    # 2. Upsert proxied CNAME record pointing to <project>.pages.dev
    rec_res = cf_request(
        "GET",
        f"/zones/{zone_id}/dns_records?name={urllib.parse.quote(hostname, safe='')}",
        token,
    )
    existing_records = rec_res.get("result") or []
    cname_payload = {
        "type": "CNAME",
        "name": hostname,
        "content": pages_target,
        "ttl": 1,
        "proxied": True,
    }
    if existing_records:
        rec_id = existing_records[0]["id"]
        cf_request("PUT", f"/zones/{zone_id}/dns_records/{rec_id}", token, json_body=cname_payload)
    else:
        cf_request("POST", f"/zones/{zone_id}/dns_records", token, json_body=cname_payload)

    # 3. Attach custom domain to Cloudflare Pages project
    domain_status = "pending"
    try:
        d_res = cf_request(
            "POST",
            f"/accounts/{account_id}/pages/projects/{project_name}/domains",
            token,
            json_body={"name": hostname},
        )
        domain_status = str((d_res.get("result") or {}).get("status") or "pending")
    except CloudflareError as exc:
        if exc.code == 8000015:
            domain_status = "active"
        else:
            raise

    # 4. Persist custom_domain into KV meta if available
    if not kv_id:
        try:
            proj = cf_request("GET", f"/accounts/{account_id}/pages/projects/{project_name}", token).get("result") or {}
            kv_bindings = ((proj.get("deployment_configs") or {}).get("production") or {}).get("kv_namespaces") or {}
            kv_id = (kv_bindings.get("KV") or {}).get("namespace_id")
        except Exception:
            kv_id = None
    if kv_id:
        meta = _kv_get_json(token, account_id, kv_id, "meta") or {}
        meta["custom_domain"] = hostname
        meta["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        try:
            _kv_put_json(token, account_id, kv_id, "meta", meta)
        except Exception:
            pass

    return {
        "ok": True,
        "hostname": hostname,
        "pages_target": pages_target,
        "zone_name": matched_zone.get("name"),
        "status": domain_status,
    }


def deploy_edgetunnel_pages(
    *,
    token: str,
    account_id: str,
    project_name: Optional[str] = None,
    user_uuid: Optional[str] = None,
    admin_password: Optional[str] = None,
    ws_path: str = "/",
    proxy_ip: str = "",
    outbound_proxy: str = "",
    custom_domain: Optional[str] = None,
    node_prefix: str = "CF节点",
) -> Dict[str, Any]:
    token = validate_token_format(token)
    if not account_id or not str(account_id).strip():
        raise CloudflareError("缺少 Cloudflare Account ID。", status=400)

    proj_name = _sanitize_project_name(project_name)
    final_uuid = normalize_uuid(user_uuid) if (user_uuid and user_uuid.strip()) else str(uuid.uuid4())
    final_pwd = (admin_password or "").strip() or _generate_password(12)
    final_ws_path = normalize_ws_path(ws_path)
    final_proxy_ip = (proxy_ip or "").strip()
    final_outbound = (outbound_proxy or "").strip()
    final_prefix = (node_prefix or "CF节点").strip()[:32] or "CF节点"

    # 1. Create or reuse Workers KV namespace
    kv_title = f"{proj_name}-kv"
    kv_id = _ensure_kv_namespace(token, account_id, kv_title)

    # 2. Save metadata into KV for recovery & zero-redeploy live updates
    meta_doc = {
        "project_name": proj_name,
        "uuid": final_uuid,
        "admin_password": final_pwd,
        "ws_path": final_ws_path,
        "proxy_ip": final_proxy_ip,
        "outbound_proxy": final_outbound,
        "node_prefix": final_prefix,
        "custom_domain": "",
        "endpoints": DEFAULT_ENDPOINTS,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    _kv_put_json(token, account_id, kv_id, "meta", meta_doc)

    # 3. Create or update Cloudflare Pages project with env_vars + KV binding
    prod_config = {
        "compatibility_date": "2024-09-23",
        "env_vars": {
            "UUID": {"type": "plain_text", "value": final_uuid},
            "ADMIN_PASSWORD": {"type": "secret_text", "value": final_pwd},
            "PROXYIP": {"type": "plain_text", "value": final_proxy_ip},
            "OUTBOUND_PROXY": {"type": "secret_text", "value": final_outbound},
            "WS_PATH": {"type": "plain_text", "value": final_ws_path},
        },
        "kv_namespaces": {
            "KV": {"namespace_id": kv_id},
        },
    }
    pages_subdomain = f"{proj_name}.pages.dev"
    try:
        proj_res = cf_request(
            "POST",
            f"/accounts/{account_id}/pages/projects",
            token,
            json_body={
                "name": proj_name,
                "production_branch": "main",
                "deployment_configs": {
                    "production": prod_config,
                    "preview": prod_config,
                },
            },
        )
        pages_subdomain = (proj_res.get("result") or {}).get("subdomain") or pages_subdomain
    except CloudflareError as exc:
        if exc.code == 8000007:
            patch_res = cf_request(
                "PATCH",
                f"/accounts/{account_id}/pages/projects/{proj_name}",
                token,
                json_body={"deployment_configs": {"production": prod_config, "preview": prod_config}},
            )
            pages_subdomain = (patch_res.get("result") or {}).get("subdomain") or pages_subdomain
        else:
            raise

    # 4. Direct Upload minimal placeholder asset + _worker.js
    tok_res = cf_request(
        "GET",
        f"/accounts/{account_id}/pages/projects/{proj_name}/upload-token",
        token,
    )
    upload_jwt = (tok_res.get("result") or {}).get("jwt")
    if not upload_jwt:
        raise CloudflareError("未能获取 Cloudflare Pages Direct Upload 临时凭证。", status=502)

    robots_bytes = b"User-agent: *\nDisallow: /\n"
    asset_hash = hashlib.md5(robots_bytes).hexdigest()
    cf_request(
        "POST",
        "/pages/assets/upload",
        upload_jwt,
        json_body=[
            {
                "key": asset_hash,
                "value": base64.b64encode(robots_bytes).decode("ascii"),
                "metadata": {"contentType": "text/plain; charset=utf-8"},
                "base64": True,
            }
        ],
    )
    cf_request(
        "POST",
        "/pages/assets/upsert-hashes",
        upload_jwt,
        json_body={"hashes": [asset_hash]},
    )

    worker_bytes = render_edgetunnel_worker(
        user_uuid=final_uuid,
        proxy_ip=final_proxy_ip,
        outbound_proxy=final_outbound,
        ws_path=final_ws_path,
        admin_password=final_pwd,
        node_prefix=final_prefix,
    )
    manifest_json = json.dumps({"/robots.txt": asset_hash})
    ctype, body = build_multipart_form(
        fields=[("manifest", manifest_json), ("branch", "main")],
        files=[("_worker.js", "_worker.js", "application/javascript", worker_bytes)],
    )
    dep_res = cf_request(
        "POST",
        f"/accounts/{account_id}/pages/projects/{proj_name}/deployments",
        token,
        raw_body=body,
        content_type=ctype,
        timeout=60,
    )
    deployment_id = (dep_res.get("result") or {}).get("id") or ""
    deployment_url = (dep_res.get("result") or {}).get("url") or f"https://{pages_subdomain}"

    # 5. Optional custom domain binding
    domain_bind_info = None
    active_host = pages_subdomain
    if custom_domain and custom_domain.strip():
        try:
            domain_bind_info = bind_custom_domain(
                token=token,
                account_id=account_id,
                project_name=proj_name,
                domain=custom_domain.strip(),
                kv_id=kv_id,
            )
            active_host = domain_bind_info["hostname"]
        except CloudflareError as exc:
            domain_bind_info = {"ok": False, "error": str(exc), "hostname": custom_domain.strip()}

    sub_bundle = build_subscription_bundle(
        host=active_host,
        user_uuid=final_uuid,
        ws_path=final_ws_path,
        node_prefix=final_prefix,
    )
    return {
        "ok": True,
        "account_id": account_id,
        "project_name": proj_name,
        "kv_namespace_id": kv_id,
        "deployment_id": deployment_id,
        "deployment_url": deployment_url,
        "pages_host": pages_subdomain,
        "active_host": active_host,
        "custom_domain_result": domain_bind_info,
        "uuid": final_uuid,
        "admin_password": final_pwd,
        "ws_path": final_ws_path,
        "proxy_ip": final_proxy_ip,
        "outbound_proxy": final_outbound,
        "subscription": sub_bundle,
    }


def update_kv_meta(
    *,
    token: str,
    account_id: str,
    project_name: str,
    kv_id: Optional[str] = None,
    proxy_ip: Optional[str] = None,
    outbound_proxy: Optional[str] = None,
    endpoints: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Hot-update node config in Workers KV without redeploying Cloudflare Pages."""
    token = validate_token_format(token)
    if not kv_id:
        proj = cf_request("GET", f"/accounts/{account_id}/pages/projects/{project_name}", token).get("result") or {}
        kv_bindings = ((proj.get("deployment_configs") or {}).get("production") or {}).get("kv_namespaces") or {}
        kv_id = (kv_bindings.get("KV") or {}).get("namespace_id")
    if not kv_id:
        raise CloudflareError("未找到该项目绑定的 Workers KV，无法热更新配置。", status=400)

    meta = _kv_get_json(token, account_id, kv_id, "meta") or {"project_name": project_name}
    if proxy_ip is not None:
        meta["proxy_ip"] = str(proxy_ip).strip()
    if outbound_proxy is not None:
        meta["outbound_proxy"] = str(outbound_proxy).strip()
    if endpoints is not None and len(endpoints) > 0:
        meta["endpoints"] = [
            {
                "host": str(ep.get("host") or ep.get("server") or "").strip(),
                "port": int(ep.get("port") or 443),
                "label": str(ep.get("label") or f"优选-{idx + 1:02d}").strip(),
                "region": str(ep.get("region") or "实测优选").strip(),
            }
            for idx, ep in enumerate(endpoints)
            if str(ep.get("host") or ep.get("server") or "").strip()
        ]
    meta["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    _kv_put_json(token, account_id, kv_id, "meta", meta)

    active_host = meta.get("custom_domain") or f"{project_name}.pages.dev"
    sub_bundle = None
    if meta.get("uuid"):
        sub_bundle = build_subscription_bundle(
            host=active_host,
            user_uuid=str(meta["uuid"]),
            ws_path=str(meta.get("ws_path") or "/"),
            node_prefix=str(meta.get("node_prefix") or "CF节点"),
            endpoints=meta.get("endpoints") if isinstance(meta.get("endpoints"), list) else None,
        )
    return {
        "ok": True,
        "kv_namespace_id": kv_id,
        "proxy_ip": meta.get("proxy_ip") or "",
        "outbound_proxy": meta.get("outbound_proxy") or "",
        "endpoints_count": len(meta.get("endpoints") or []),
        "subscription": sub_bundle,
    }


def recover_pages_project(*, token: str, account_id: str, project_name: str) -> Dict[str, Any]:
    token = validate_token_format(token)
    proj_res = cf_request("GET", f"/accounts/{account_id}/pages/projects/{project_name}", token)
    proj = proj_res.get("result") or {}
    pages_host = proj.get("subdomain") or f"{project_name}.pages.dev"
    prod_cfg = ((proj.get("deployment_configs") or {}).get("production")) or {}
    env_vars = prod_cfg.get("env_vars") or {}
    kv_bindings = prod_cfg.get("kv_namespaces") or {}
    kv_id = (kv_bindings.get("KV") or {}).get("namespace_id")

    meta = _kv_get_json(token, account_id, kv_id, "meta") if kv_id else None
    meta = meta or {}

    recovered_uuid = (meta.get("uuid") or (env_vars.get("UUID") or {}).get("value") or "").strip()
    if not recovered_uuid:
        raise CloudflareError(
            f"项目 {project_name} 中未找到 EdgeTunnel 的 UUID 配置，可能不是本工具创建的节点项目。",
            status=400,
        )
    recovered_pwd = (meta.get("admin_password") or "").strip()
    recovered_ws_path = normalize_ws_path(meta.get("ws_path") or (env_vars.get("WS_PATH") or {}).get("value") or "/")
    recovered_proxy_ip = (meta.get("proxy_ip") or (env_vars.get("PROXYIP") or {}).get("value") or "").strip()
    recovered_outbound = (meta.get("outbound_proxy") or "").strip()
    recovered_prefix = (meta.get("node_prefix") or "CF节点").strip()
    recovered_endpoints = meta.get("endpoints") if isinstance(meta.get("endpoints"), list) else None

    active_host = pages_host
    try:
        dom_res = cf_request("GET", f"/accounts/{account_id}/pages/projects/{project_name}/domains", token)
        for d in dom_res.get("result") or []:
            if isinstance(d, dict) and d.get("name") and d.get("status") == "active":
                active_host = str(d["name"])
                break
    except Exception:
        if meta.get("custom_domain"):
            active_host = str(meta["custom_domain"])

    sub_bundle = build_subscription_bundle(
        host=active_host,
        user_uuid=recovered_uuid,
        ws_path=recovered_ws_path,
        node_prefix=recovered_prefix,
        endpoints=recovered_endpoints,
    )
    return {
        "ok": True,
        "recovered": True,
        "account_id": account_id,
        "project_name": project_name,
        "kv_namespace_id": kv_id or "",
        "pages_host": pages_host,
        "active_host": active_host,
        "uuid": recovered_uuid,
        "admin_password": recovered_pwd,
        "ws_path": recovered_ws_path,
        "proxy_ip": recovered_proxy_ip,
        "outbound_proxy": recovered_outbound,
        "subscription": sub_bundle,
    }


def check_domain_readiness(
    *,
    host: str,
    token: Optional[str] = None,
    account_id: Optional[str] = None,
    project_name: Optional[str] = None,
) -> Dict[str, Any]:
    host = normalize_host(host)
    cf_domain_status = None
    if token and account_id and project_name and not host.endswith(".pages.dev"):
        try:
            d_res = cf_request(
                "GET",
                f"/accounts/{account_id}/pages/projects/{project_name}/domains/{urllib.parse.quote(host, safe='')}",
                validate_token_format(token),
                timeout=12,
            )
            cf_domain_status = (d_res.get("result") or {}).get("status")
        except Exception:
            cf_domain_status = None

    http_code = 0
    latency_ms = None
    probe_error = None
    start = time.monotonic()
    req = urllib.request.Request(f"https://{host}/health", headers={"User-Agent": "cf-node-launcher/1.2"})
    try:
        with urllib.request.urlopen(req, timeout=8, context=ssl.create_default_context()) as resp:
            http_code = resp.status
            latency_ms = int((time.monotonic() - start) * 1000)
    except urllib.error.HTTPError as exc:
        http_code = exc.code
        latency_ms = int((time.monotonic() - start) * 1000)
    except Exception as exc:
        probe_error = type(exc).__name__

    ready = (200 <= http_code < 400) or (cf_domain_status == "active")
    return {
        "ok": True,
        "host": host,
        "ready": ready,
        "cf_domain_status": cf_domain_status,
        "http_code": http_code,
        "latency_ms": latency_ms,
        "error": probe_error,
    }
