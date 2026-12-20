#!/usr/bin/env python3
"""Automated public ProxyIP harvester & residential screener for cf-node-launcher (一键部署工具).

Capabilities:
  1. Auto-harvest candidates from live community ProxyIP DNS pools (via Cloudflare DoH)
     and public GitHub raw ProxyIP lists (no AI / manual search needed).
  2. Ultra-fast Stage-1 batch ASN/ISP/hosting/proxy coarse filter (up to 100 IPs/batch)
     that discards ~98% datacenter/cloud IPs in 1-2 seconds.
  3. Stage-2 real Cloudflare reverse-proxy verification (`TLS SNI -> /cdn-cgi/trace`)
     confirming the target genuinely proxies Cloudflare traffic and exposing the true
     exit IP (`trace_ip`) and Cloudflare PoP (`colo`), plus HTTPS IPQuery double-check
     and local reverse DNS (PTR).
"""

from __future__ import annotations

import concurrent.futures
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Sequence, Tuple

RESIDENTIAL_PTR_PATTERNS = [
    r"\.sbcglobal\.net$",
    r"\.comcast\.net$",
    r"\.res\.spectrum\.com$",
    r"\.rr\.com$",
    r"\.verizon\.net$",
    r"\.cox\.net$",
    r"\.centurylink\.net$",
    r"\.frontiernet\.net$",
    r"\.att\.net$",
    r"\.googlefiber\.net$",
    r"\.optimum\.net$",
    r"\.charter\.com$",
    r"\.bbtec\.net$",
    r"\.ocn\.ne\.jp$",
    r"\.home\.ne\.jp$",
    r"\.so-net\.ne\.jp$",
    r"\.iij\.ad\.jp$",
    r"\.flets-east\.jp$",
    r"\.flets-west\.jp$",
    r"\.biglobe\.ne\.jp$",
    r"\.btcentralplus\.com$",
    r"\.virginm\.net$",
    r"\.zen\.co\.uk$",
    r"\.skybroadband\.com$",
    r"\.t-ipconnect\.de$",
    r"\.vodafone\.de$",
    r"\.proxad\.net$",
    r"\.orange\.fr$",
    r"\.telus\.net$",
    r"\.rogers\.com$",
    r"\.bell\.ca$",
    r"\.hinet\.net$",
    r"\.seed\.net\.tw$",
    r"\.tfn\.net\.tw$",
    r"\.netvigator\.com$",
    r"\.hkbn\.net$",
    r"\.hkcable\.com\.hk$",
    r"\.hgc\.com\.hk$",
    r"\.singnet\.com\.sg$",
    r"\.starhub\.net\.sg$",
    r"\.m1net\.com\.sg$",
    r"\.myrepublic\.com\.sg$",
    r"\.kornet\.net$",
    r"\.skbroadband\.com$",
    r"\.uplus\.co\.kr$",
    r"\.telstra\.net$",
    r"\.aussiebb\.net$",
    r"\.kpn\.net$",
    r"\.ziggo\.nl$",
]

DATACENTER_PTR_PATTERNS = [
    r"amazonaws\.com$",
    r"googleusercontent\.com$",
    r"digitalocean\.com$",
    r"vultr\.com$",
    r"linode\.com$",
    r"hetzner\.",
    r"ovh\.(net|com)$",
    r"contabo\.",
    r"oraclecloud\.com$",
    r"azure\.com$",
    r"cloudflare\.com$",
    r"choopa\.net$",
    r"scaleway\.com$",
    r"m247\.",
    r"datacamp\.co\.uk$",
    r"upcloud\.host$",
    r"leaseweb\.",
]

DATACENTER_ORG_KEYWORDS = (
    "amazon",
    "aws",
    "google cloud",
    "digitalocean",
    "vultr",
    "linode",
    "akamai connected cloud",
    "hetzner",
    "ovh",
    "oracle",
    "microsoft",
    "azure",
    "choopa",
    "contabo",
    "scaleway",
    "m247",
    "datacamp",
    "leaseweb",
    "psychz",
    "kamatera",
    "cloudflare",
    "alibaba",
    "tencent",
    "huawei cloud",
    "datacenter",
    "data center",
    "hosting",
    "server",
    "vps",
    "cloud",
)

EU_COUNTRIES = {"DE", "GB", "UK", "FR", "NL", "CH", "SE", "IT", "ES", "PL", "FI", "NO", "IE", "AT", "BE", "DK"}

# Verified live community ProxyIP DNS pools (resolved via Cloudflare DoH for all A records)
PUBLIC_DOH_POOLS: Dict[str, List[Tuple[str, str]]] = {
    "HK": [
        ("ProxyIP.HK.CMLiussss.net", "HK DNS池"),
        ("proxyip.hk.fxxk.dedyn.io", "HK 社区池"),
    ],
    "TW": [
        ("ProxyIP.TW.CMLiussss.net", "TW DNS池"),
    ],
    "JP": [
        ("ProxyIP.JP.CMLiussss.net", "JP DNS池"),
        ("proxyip.jp.fxxk.dedyn.io", "JP 社区池"),
    ],
    "SG": [
        ("ProxyIP.SG.CMLiussss.net", "SG DNS池"),
    ],
    "KR": [
        ("ProxyIP.KR.CMLiussss.net", "KR DNS池"),
    ],
    "US": [
        ("ProxyIP.US.CMLiussss.net", "US DNS池"),
    ],
    "EU": [
        ("ProxyIP.DE.CMLiussss.net", "DE DNS池"),
        ("ProxyIP.GB.CMLiussss.net", "GB DNS池"),
        ("ProxyIP.FR.CMLiussss.net", "FR DNS池"),
        ("ProxyIP.NL.CMLiussss.net", "NL DNS池"),
    ],
    "GLOBAL": [
        ("ProxyIP.CMLiussss.net", "全球 DNS池"),
        ("proxyip.fxxk.dedyn.io", "全球 社区池"),
    ],
}

# Verified live public GitHub raw ProxyIP feeds
PUBLIC_RAW_FEEDS: Dict[str, List[Tuple[str, str]]] = {
    "HK": [
        ("https://raw.githubusercontent.com/lioil522/CF-Workers-ip/main/hk-proxyip.txt", "GitHub HK池"),
    ],
    "TW": [
        ("https://raw.githubusercontent.com/lioil522/CF-Workers-ip/main/tw-proxyip.txt", "GitHub TW池"),
    ],
    "US": [
        ("https://raw.githubusercontent.com/lioil522/CF-Workers-ip/main/us-proxyip.txt", "GitHub US池"),
    ],
    "GLOBAL": [
        ("https://raw.githubusercontent.com/ymyuuu/IPDB/main/BestProxy/proxy.txt", "GitHub BestProxy池"),
    ],
}

REGION_LABELS: Dict[str, str] = {
    "ALL": "全球全池",
    "HK": "香港",
    "TW": "台湾",
    "JP": "日本",
    "SG": "新加坡",
    "KR": "韩国",
    "US": "美国",
    "EU": "欧洲",
}


def parse_candidates_text(raw_text: str, max_items: int = 80, source_label: str = "") -> List[Dict[str, Any]]:
    """Parse multiline candidate ProxyIP strings (`ip[:port][#note]` or `host[:port]`)."""
    items: List[Dict[str, Any]] = []
    seen = set()
    for raw_line in (raw_text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("<"):
            continue
        remark = ""
        if "#" in line:
            line, remark = line.split("#", 1)
            line = line.strip()
            remark = remark.strip()
        if not line:
            continue
        parts = line.split()
        addr = parts[0]
        port = 443
        if len(parts) >= 2 and parts[1].isdigit():
            p = int(parts[1])
            if 1 <= p <= 65535:
                port = p
        elif ":" in addr and not addr.endswith("]"):
            if addr.startswith("[") and "]:" in addr:
                h_part, p_part = addr[1:].rsplit("]:", 1)
                if p_part.isdigit() and 1 <= int(p_part) <= 65535:
                    addr, port = h_part, int(p_part)
            elif addr.count(":") == 1:
                h_part, p_part = addr.rsplit(":", 1)
                if p_part.isdigit() and 1 <= int(p_part) <= 65535:
                    addr, port = h_part, int(p_part)
        addr = addr.strip("[]").strip()
        if not addr or any(c.isspace() or ord(c) < 33 for c in addr):
            continue
        key = f"{addr.lower()}:{port}"
        if key in seen:
            continue
        seen.add(key)
        items.append(
            {
                "raw": f"{addr}:{port}",
                "host": addr,
                "port": port,
                "remark": remark or source_label,
                "source": source_label,
            }
        )
        if len(items) >= max_items:
            break
    return items


def _is_public_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
            return False
        return bool(addr.is_global and not addr.is_multicast and not addr.is_reserved)
    except ValueError:
        return False


def _reverse_dns(ip_str: str, timeout: float = 2.0) -> str:
    out: List[str] = []

    def _run() -> None:
        try:
            out.append(socket.gethostbyaddr(ip_str)[0])
        except Exception:
            pass

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(timeout)
    return out[0] if out else ""


def _resolve_doh_a_records(domain: str, timeout: float = 5.0) -> List[str]:
    """Query all A records for a DNS pool hostname via Cloudflare DoH (with Google DoH & local fallback)."""
    for url in (
        f"https://cloudflare-dns.com/dns-query?name={urllib.parse.quote(domain)}&type=A",
        f"https://dns.google/resolve?name={urllib.parse.quote(domain)}&type=A",
    ):
        try:
            req = urllib.request.Request(
                url,
                headers={"Accept": "application/dns-json", "User-Agent": "cf-node-launcher/1.2"},
            )
            with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as resp:
                data = json.loads(resp.read(131072).decode("utf-8", errors="replace"))
            ips = [
                str(ans.get("data", "")).strip()
                for ans in (data.get("Answer") or [])
                if ans.get("type") == 1 and _is_public_ip(str(ans.get("data", "")).strip())
            ]
            if ips:
                return list(dict.fromkeys(ips))
        except Exception:
            continue
    try:
        infos = socket.getaddrinfo(domain, 443, socket.AF_INET, socket.SOCK_STREAM)
        ips = [str(info[4][0]) for info in infos if _is_public_ip(str(info[4][0]))]
        return list(dict.fromkeys(ips))
    except Exception:
        return []


def _fetch_raw_feed(url: str, source_label: str, timeout: float = 6.0, max_items: int = 260) -> List[Dict[str, Any]]:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        return []
    # Basic SSRF guard for any custom URL
    try:
        ip_resolved = socket.gethostbyname(parsed.hostname)
        if not _is_public_ip(ip_resolved):
            return []
    except Exception:
        return []
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "cf-node-launcher/1.2"})
        with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as resp:
            text = resp.read(262144).decode("utf-8", errors="replace")
        return parse_candidates_text(text, max_items=max_items, source_label=source_label)
    except Exception:
        return []


def harvest_public_pools(
    region: str = "ALL",
    custom_feed_url: str = "",
    max_candidates: int = 480,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Concurrently pull fresh ProxyIP candidates from community DNS pools and GitHub raw lists."""
    reg = (region or "ALL").strip().upper()
    if reg not in REGION_LABELS:
        reg = "ALL"

    doh_targets: List[Tuple[str, str]] = []
    raw_targets: List[Tuple[str, str]] = []

    if reg == "ALL":
        for key in ("HK", "TW", "JP", "SG", "KR", "US", "EU", "GLOBAL"):
            doh_targets.extend(PUBLIC_DOH_POOLS.get(key, []))
        for key in ("HK", "TW", "US", "GLOBAL"):
            raw_targets.extend(PUBLIC_RAW_FEEDS.get(key, []))
    else:
        doh_targets.extend(PUBLIC_DOH_POOLS.get(reg, []))
        raw_targets.extend(PUBLIC_RAW_FEEDS.get(reg, []))
        # Also pull global BestProxy feed so single-region hunts have plenty of fresh candidates to filter
        raw_targets.extend(PUBLIC_RAW_FEEDS.get("GLOBAL", []))

    if custom_feed_url and custom_feed_url.strip():
        raw_targets.append((custom_feed_url.strip(), "自定义源"))

    harvested: List[Dict[str, Any]] = []
    sources_hit: List[str] = []
    seen = set()

    def _add(item: Dict[str, Any]) -> None:
        key = f"{item['host'].lower()}:{item['port']}"
        if key not in seen and len(harvested) < max_candidates:
            seen.add(key)
            harvested.append(item)

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        doh_futs = {pool.submit(_resolve_doh_a_records, dom): (dom, lbl) for dom, lbl in doh_targets}
        raw_futs = {pool.submit(_fetch_raw_feed, u, lbl, 6.0, 200): (u, lbl) for u, lbl in raw_targets}

        # Preserve regional diversity: collect all DoH results first in deterministic regional order
        doh_results: Dict[Tuple[str, str], List[str]] = {}
        for fut in concurrent.futures.as_completed(doh_futs):
            doh_results[doh_futs[fut]] = fut.result()

        per_pool_cap = 45 if reg == "ALL" else 120
        for dom, lbl in doh_targets:
            ips = doh_results.get((dom, lbl), [])
            if ips:
                sources_hit.append(f"{lbl}({len(ips)})")
                for ip in ips[:per_pool_cap]:
                    _add({"raw": f"{ip}:443", "host": ip, "port": 443, "remark": lbl, "source": lbl})

        for fut in concurrent.futures.as_completed(raw_futs):
            _, lbl = raw_futs[fut]
            rows = fut.result()
            if rows:
                sources_hit.append(f"{lbl}({len(rows)})")
                for row in rows:
                    _add(row)

    return harvested, sources_hit


def _batch_lookup_ipapi(ips: Sequence[str], timeout: float = 7.0) -> Dict[str, Dict[str, Any]]:
    """Fast coarse ASN/ISP/hosting/proxy lookup via ip-api.com/batch (up to 100 IPs per request)."""
    unique_ips = [ip for ip in dict.fromkeys(ips) if _is_public_ip(ip)]
    if not unique_ips:
        return {}

    chunks = [unique_ips[i : i + 100] for i in range(0, len(unique_ips), 100)]
    results: Dict[str, Dict[str, Any]] = {}

    def _query_chunk(chunk: List[str]) -> List[Dict[str, Any]]:
        payload = json.dumps(chunk).encode("utf-8")
        req = urllib.request.Request(
            "http://ip-api.com/batch?fields=query,status,country,countryCode,city,isp,org,as,hosting,proxy,mobile,reverse",
            data=payload,
            method="POST",
            headers={"Content-Type": "application/json", "User-Agent": "cf-node-launcher/1.2"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read(262144).decode("utf-8", errors="replace"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for batch in pool.map(_query_chunk, chunks):
            for entry in batch:
                if not isinstance(entry, dict) or entry.get("status") != "success":
                    continue
                ip = str(entry.get("query") or "")
                if not ip:
                    continue
                results[ip] = {
                    "country": entry.get("country") or "",
                    "country_code": str(entry.get("countryCode") or "").upper(),
                    "city": entry.get("city") or "",
                    "isp": entry.get("isp") or "",
                    "org": entry.get("org") or "",
                    "asn": entry.get("as") or "",
                    "hosting": entry.get("hosting") if isinstance(entry.get("hosting"), bool) else None,
                    "proxy": entry.get("proxy") if isinstance(entry.get("proxy"), bool) else None,
                    "mobile": entry.get("mobile") if isinstance(entry.get("mobile"), bool) else None,
                    "reverse": entry.get("reverse") or "",
                }
    return results


def _lookup_ipquery(ip_str: str, timeout: float = 5.5) -> Dict[str, Any]:
    """Secondary HTTPS IP reputation lookup via api.ipquery.io + local PTR."""
    if not _is_public_ip(ip_str):
        return {"lookup_error": "非公网 IP"}
    req = urllib.request.Request(
        f"https://api.ipquery.io/{ip_str}?format=json",
        headers={"User-Agent": "cf-node-launcher/1.2"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as resp:
            data = json.loads(resp.read(65536).decode("utf-8", errors="replace"))
        if not isinstance(data, dict):
            return {"lookup_error": "归属数据异常"}
        isp = data.get("isp") or {}
        loc = data.get("location") or {}
        risk = data.get("risk") or {}
        flags = [risk.get("is_vpn"), risk.get("is_proxy"), risk.get("is_tor")]
        proxy_flag: Optional[bool] = (
            True if any(x is True for x in flags) else (False if all(x is False for x in flags) else None)
        )
        return {
            "country": loc.get("country") or "",
            "country_code": (loc.get("country_code") or "").upper(),
            "city": loc.get("city") or "",
            "isp": isp.get("isp") or "",
            "org": isp.get("org") or "",
            "asn": isp.get("asn") or "",
            "hosting": risk.get("is_datacenter") if isinstance(risk.get("is_datacenter"), bool) else None,
            "proxy": proxy_flag,
            "mobile": risk.get("is_mobile") if isinstance(risk.get("is_mobile"), bool) else None,
            "reverse": _reverse_dns(ip_str),
        }
    except Exception as exc:
        return {"lookup_error": f"归属查询失败({type(exc).__name__})"}


def _get_local_public_ip(timeout: float = 3.5) -> Optional[str]:
    """Fetch caller's own egress IP via speed.cloudflare.com/cdn-cgi/trace to distinguish real proxies from direct CF edges."""
    try:
        req = urllib.request.Request(
            "https://speed.cloudflare.com/cdn-cgi/trace",
            headers={"User-Agent": "cf-node-launcher/1.2"},
        )
        with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as resp:
            text = resp.read(4096).decode("utf-8", errors="replace")
        for line in text.splitlines():
            if line.startswith("ip="):
                ip = line.split("=", 1)[1].strip()
                if _is_public_ip(ip):
                    return ip
    except Exception:
        pass
    return None


def _probe_cf_proxy(
    ip_str: str,
    port: int,
    timeout: float = 3.5,
    caller_ip: Optional[str] = None,
) -> Dict[str, Any]:
    """Verify whether `ip_str:port` actually acts as a live Cloudflare reverse proxy.

    Sends a real TLS request with SNI `speed.cloudflare.com` for `/cdn-cgi/trace`.
    If it returns Cloudflare trace headers (`colo=` and `h=speed.cloudflare.com`) AND
    its reported exit `ip=` is NOT the caller's own local IP (meaning it is a true
    third-party reverse proxy rather than a direct Cloudflare edge IP), `cf_proxy_ok` is True.
    """
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    start = time.monotonic()
    try:
        with socket.create_connection((ip_str, port), timeout=timeout) as raw_sock:
            tcp_ms = int((time.monotonic() - start) * 1000)
            try:
                with ctx.wrap_socket(raw_sock, server_hostname="speed.cloudflare.com") as tls_sock:
                    tls_sock.settimeout(timeout)
                    tls_sock.sendall(
                        b"GET /cdn-cgi/trace HTTP/1.1\r\n"
                        b"Host: speed.cloudflare.com\r\n"
                        b"User-Agent: cf-node-probe/1.2\r\n"
                        b"Connection: close\r\n\r\n"
                    )
                    chunks: List[bytes] = []
                    total = 0
                    while total < 4096:
                        chunk = tls_sock.recv(2048)
                        if not chunk:
                            break
                        chunks.append(chunk)
                        total += len(chunk)
                total_ms = int((time.monotonic() - start) * 1000)
            except Exception as exc:
                return {
                    "reachable": True,
                    "latency_ms": tcp_ms,
                    "cf_proxy_ok": False,
                    "cf_colo": "",
                    "trace_ip": "",
                    "conn_error": f"TLS反代失败({type(exc).__name__})",
                }
    except Exception as exc:
        return {
            "reachable": False,
            "latency_ms": None,
            "cf_proxy_ok": False,
            "cf_colo": "",
            "trace_ip": "",
            "conn_error": type(exc).__name__,
        }

    text = b"".join(chunks).decode("utf-8", errors="replace")
    _, _, body = text.partition("\r\n\r\n")
    kv: Dict[str, str] = {}
    for line in body.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()

    colo = kv.get("colo", "")
    trace_ip = kv.get("ip", "")
    is_cf_trace = bool(colo and kv.get("h") == "speed.cloudflare.com")
    if is_cf_trace and caller_ip and trace_ip == caller_ip:
        return {
            "reachable": True,
            "latency_ms": total_ms,
            "cf_proxy_ok": False,
            "cf_colo": colo,
            "trace_ip": trace_ip,
            "conn_error": "直连CF边缘，非反代IP",
        }
    return {
        "reachable": True,
        "latency_ms": total_ms,
        "cf_proxy_ok": is_cf_trace,
        "cf_colo": colo,
        "trace_ip": trace_ip,
        "conn_error": None if is_cf_trace else "非CF有效反代",
    }


def _merge_meta(primary: Dict[str, Any], secondary: Dict[str, Any]) -> Dict[str, Any]:
    """Combine ip-api coarse metadata and HTTPS ipquery metadata conservatively.

    If EITHER source flags datacenter/hosting or proxy, treat it as flagged so we never
    overstate residential confidence.
    """
    if not primary:
        return secondary
    if not secondary or secondary.get("lookup_error"):
        return primary

    def _or_bool(a: Any, b: Any) -> Optional[bool]:
        if a is True or b is True:
            return True
        if a is False and b is False:
            return False
        if isinstance(b, bool):
            return b
        if isinstance(a, bool):
            return a
        return None

    return {
        "country": secondary.get("country") or primary.get("country") or "",
        "country_code": secondary.get("country_code") or primary.get("country_code") or "",
        "city": secondary.get("city") or primary.get("city") or "",
        "isp": secondary.get("isp") or primary.get("isp") or "",
        "org": secondary.get("org") or primary.get("org") or "",
        "asn": secondary.get("asn") or primary.get("asn") or "",
        "hosting": _or_bool(primary.get("hosting"), secondary.get("hosting")),
        "proxy": _or_bool(primary.get("proxy"), secondary.get("proxy")),
        "mobile": _or_bool(primary.get("mobile"), secondary.get("mobile")),
        "reverse": secondary.get("reverse") or primary.get("reverse") or "",
    }


def classify_candidate(
    reachable: bool,
    ip_str: Optional[str],
    meta: Dict[str, Any],
    cf_proxy_ok: Optional[bool] = None,
) -> Tuple[str, str, int]:
    """Return (grade, zh_label, sort_rank). Lower sort_rank = better candidate."""
    if not reachable or not ip_str:
        return "UNREACHABLE", "不可达", 60
    if not _is_public_ip(ip_str):
        return "NON_PUBLIC", "非公网段", 55
    if cf_proxy_ok is False:
        return "NOT_CF_PROXY", "非有效反代", 52
    if meta.get("lookup_error"):
        return "UNKNOWN", "归属未知", 45

    ptr = (meta.get("reverse") or "").lower().strip(".")
    isp_org = f"{meta.get('isp') or ''} {meta.get('org') or ''}".lower()
    hosting = meta.get("hosting")
    proxy_flag = meta.get("proxy")
    mobile = meta.get("mobile")

    is_dc = (
        hosting is True
        or any(re.search(p, ptr) for p in DATACENTER_PTR_PATTERNS)
        or any(kw in isp_org for kw in DATACENTER_ORG_KEYWORDS)
    )
    is_res_ptr = any(re.search(p, ptr) for p in RESIDENTIAL_PTR_PATTERNS)
    verified_prefix = "真反代·" if cf_proxy_ok is True else ""

    if is_dc:
        return "DATACENTER", f"{verified_prefix}机房 IP", 50
    if proxy_flag is True:
        return "PROXY_FLAGGED", f"{verified_prefix}代理标记", 40
    if mobile is True:
        return "MOBILE", f"{verified_prefix}移动宽带", 30
    if hosting is False and proxy_flag is False and mobile is False and is_res_ptr:
        return "RESIDENTIAL_STRONG", f"{verified_prefix}高置信家宽", 10
    if hosting is False and proxy_flag is False and mobile is False and isp_org.strip():
        return "RESIDENTIAL_CANDIDATE", f"{verified_prefix}家宽候选", 20
    return "UNKNOWN", f"{verified_prefix}需复核", 35


def _matches_region(country_code: str, region: str) -> bool:
    reg = (region or "ALL").upper()
    if reg == "ALL":
        return True
    cc = (country_code or "").upper()
    if reg == "EU":
        return cc in EU_COUNTRIES
    return cc == reg


def _deep_verify_one(
    item: Dict[str, Any],
    coarse_meta: Optional[Dict[str, Any]],
    timeout: float,
    caller_ip: Optional[str],
    verify_cf_proxy: bool = True,
) -> Dict[str, Any]:
    host = item["host"]
    port = int(item["port"])
    resolved_ip: Optional[str] = None
    try:
        ipaddress.ip_address(host)
        resolved_ip = host
    except ValueError:
        try:
            resolved_ip = socket.gethostbyname(host)
        except Exception:
            resolved_ip = None

    if not resolved_ip:
        return {
            "raw": item["raw"],
            "host": host,
            "port": port,
            "remark": item.get("remark") or "",
            "source": item.get("source") or "",
            "ip": None,
            "trace_ip": "",
            "cf_proxy_ok": False,
            "cf_colo": "",
            "reachable": False,
            "latency_ms": None,
            "conn_error": "DNS解析失败",
            "grade": "UNREACHABLE",
            "grade_label": "不可达",
            "sort_rank": 60,
            "country_code": "",
            "city": "",
            "isp": "",
            "asn": "",
            "reverse_dns": "",
            "hosting": None,
            "proxy": None,
            "mobile": None,
            "lookup_error": None,
        }

    if verify_cf_proxy:
        probe = _probe_cf_proxy(resolved_ip, port, timeout=timeout, caller_ip=caller_ip)
    else:
        start = time.monotonic()
        try:
            with socket.create_connection((resolved_ip, port), timeout=timeout):
                probe = {
                    "reachable": True,
                    "latency_ms": int((time.monotonic() - start) * 1000),
                    "cf_proxy_ok": None,
                    "cf_colo": "",
                    "trace_ip": "",
                    "conn_error": None,
                }
        except Exception as exc:
            probe = {
                "reachable": False,
                "latency_ms": None,
                "cf_proxy_ok": None,
                "cf_colo": "",
                "trace_ip": "",
                "conn_error": type(exc).__name__,
            }

    effective_ip = probe["trace_ip"] if (probe.get("trace_ip") and _is_public_ip(probe["trace_ip"])) else resolved_ip
    meta: Dict[str, Any] = dict(coarse_meta or {})
    if probe["reachable"] and (probe["cf_proxy_ok"] is not False):
        ipq = _lookup_ipquery(effective_ip)
        meta = _merge_meta(meta if effective_ip == resolved_ip else {}, ipq)

    grade, label, rank = classify_candidate(
        probe["reachable"],
        effective_ip,
        meta,
        cf_proxy_ok=probe["cf_proxy_ok"],
    )
    return {
        "raw": item["raw"],
        "host": host,
        "port": port,
        "remark": item.get("remark") or "",
        "source": item.get("source") or "",
        "ip": resolved_ip,
        "trace_ip": probe.get("trace_ip") or "",
        "cf_proxy_ok": probe.get("cf_proxy_ok"),
        "cf_colo": probe.get("cf_colo") or "",
        "reachable": probe["reachable"],
        "latency_ms": probe["latency_ms"],
        "conn_error": probe.get("conn_error"),
        "grade": grade,
        "grade_label": label,
        "sort_rank": rank,
        "country_code": meta.get("country_code") or "",
        "city": meta.get("city") or "",
        "isp": meta.get("isp") or meta.get("org") or "",
        "asn": meta.get("asn") or "",
        "reverse_dns": meta.get("reverse") or "",
        "hosting": meta.get("hosting"),
        "proxy": meta.get("proxy"),
        "mobile": meta.get("mobile"),
        "lookup_error": meta.get("lookup_error"),
    }


def screen_proxyip_candidates(
    raw_text: str,
    timeout: float = 3.5,
    max_items: int = 60,
    verify_cf_proxy: bool = True,
) -> Dict[str, Any]:
    """Screen a manually pasted list of candidate ProxyIPs."""
    items = parse_candidates_text(raw_text, max_items=max_items)
    if not items:
        raise ValueError("请粘贴至少一条候选 ProxyIP（每行一个，如 1.2.3.4:443 或 proxyip.example.com）")

    caller_ip = _get_local_public_ip() if verify_cf_proxy else None
    literal_ips = [it["host"] for it in items if _is_public_ip(it["host"])]
    coarse_map = _batch_lookup_ipapi(literal_ips) if len(literal_ips) >= 3 else {}

    results: List[Dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        futs = [
            pool.submit(_deep_verify_one, it, coarse_map.get(it["host"]), timeout, caller_ip, verify_cf_proxy)
            for it in items
        ]
        for fut in concurrent.futures.as_completed(futs):
            results.append(fut.result())

    results.sort(key=lambda r: (r["sort_rank"], r["latency_ms"] if r["latency_ms"] is not None else 999999))
    residential_count = sum(1 for r in results if r["grade"] in ("RESIDENTIAL_STRONG", "RESIDENTIAL_CANDIDATE"))
    cf_verified_count = sum(1 for r in results if r.get("cf_proxy_ok") is True)
    reachable_count = sum(1 for r in results if r["reachable"])
    return {
        "ok": True,
        "mode": "manual",
        "total": len(results),
        "harvested_total": len(results),
        "reachable": reachable_count,
        "cf_verified_count": cf_verified_count,
        "residential_count": residential_count,
        "results": results,
    }


def auto_hunt_proxyips(
    region: str = "ALL",
    custom_feed_url: str = "",
    timeout: float = 3.5,
    max_deep_probe: int = 36,
) -> Dict[str, Any]:
    """One-click automatic residential ProxyIP hunter (zero AI / zero manual hunting).

    1. Harvests fresh IPs from live public ProxyIP DNS pools + GitHub raw feeds.
    2. Stage-1 batch ASN/ISP coarse screens all harvested IPs in ~1-2s to discard ~98% datacenters.
    3. Stage-2 runs real Cloudflare TLS `/cdn-cgi/trace` reverse-proxy verification + HTTPS IPQuery
       + PTR double-check on all residential candidates plus a few datacenter fallbacks.
    """
    reg = (region or "ALL").strip().upper()
    if reg not in REGION_LABELS:
        reg = "ALL"

    t0 = time.monotonic()
    harvested, sources_hit = harvest_public_pools(region=reg, custom_feed_url=custom_feed_url)
    if not harvested:
        raise ValueError("未能从公开 ProxyIP 池拉取到候选地址，请检查本机网络连接或稍后重试。")

    # Stage 1: Batch coarse IP reputation + caller IP detection in parallel
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f_caller = pool.submit(_get_local_public_ip)
        f_coarse = pool.submit(_batch_lookup_ipapi, [it["host"] for it in harvested])
        caller_ip = f_caller.result()
        coarse_map = f_coarse.result()

    res_candidates: List[Dict[str, Any]] = []
    other_non_dc: List[Dict[str, Any]] = []
    dc_fallbacks: List[Dict[str, Any]] = []

    for it in harvested:
        ip = it["host"]
        meta = coarse_map.get(ip)
        if not meta:
            # If batch lookup skipped/failed for this IP, keep a handful as fallback
            if len(other_non_dc) < 8:
                other_non_dc.append(it)
            continue
        if not _matches_region(meta.get("country_code", ""), reg):
            continue
        grade, _, _ = classify_candidate(True, ip, meta, cf_proxy_ok=None)
        if grade in ("RESIDENTIAL_STRONG", "RESIDENTIAL_CANDIDATE"):
            res_candidates.append(it)
        elif grade in ("MOBILE", "UNKNOWN"):
            other_non_dc.append(it)
        elif grade == "DATACENTER" and "cloudflare" not in (meta.get("isp") or "").lower():
            dc_fallbacks.append(it)

    # Build Stage-2 deep verification queue: ALL residential candidates first, then non-DC, then a few DC fallbacks
    queue: List[Dict[str, Any]] = []
    queue.extend(res_candidates[:max_deep_probe])
    if len(queue) < max_deep_probe:
        queue.extend(other_non_dc[: max(0, min(8, max_deep_probe - len(queue)))])
    fallback_slots = max(6, min(10, max_deep_probe - len(queue)))
    if len(queue) < max_deep_probe:
        queue.extend(dc_fallbacks[:fallback_slots])

    if not queue:
        # Region had zero matches in coarse batch; fall back to first 16 harvested directly
        queue = harvested[:16]

    results: List[Dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        futs = [
            pool.submit(_deep_verify_one, it, coarse_map.get(it["host"]), timeout, caller_ip, True)
            for it in queue
        ]
        for fut in concurrent.futures.as_completed(futs):
            results.append(fut.result())

    results.sort(key=lambda r: (r["sort_rank"], r["latency_ms"] if r["latency_ms"] is not None else 999999))
    elapsed_sec = round(time.monotonic() - t0, 1)
    residential_verified = sum(
        1
        for r in results
        if r.get("cf_proxy_ok") is True and r["grade"] in ("RESIDENTIAL_STRONG", "RESIDENTIAL_CANDIDATE")
    )
    cf_verified_count = sum(1 for r in results if r.get("cf_proxy_ok") is True)
    reachable_count = sum(1 for r in results if r["reachable"])

    return {
        "ok": True,
        "mode": "auto",
        "region": reg,
        "region_label": REGION_LABELS[reg],
        "elapsed_sec": elapsed_sec,
        "sources": sources_hit,
        "harvested_total": len(harvested),
        "coarse_residential": len(res_candidates),
        "total": len(results),
        "reachable": reachable_count,
        "cf_verified_count": cf_verified_count,
        "residential_count": residential_verified,
        "results": results,
    }
