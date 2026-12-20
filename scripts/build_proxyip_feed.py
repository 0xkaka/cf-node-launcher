#!/usr/bin/env python3
"""Generate pre-verified public ProxyIP residential feed JSON for online Cloudflare Pages mode.

Intended to run on GitHub Actions every 30 minutes and publish to the orphan `proxyip-data` branch
so online users get instant (<0.3s) real-verified results with zero SSRF or ip-api rate-limit risks.
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from proxy_screener import auto_hunt_proxyips  # noqa: E402


def build_feed(output_path: Path, max_deep_probe: int = 64, timeout: float = 4.0) -> dict:
    res = auto_hunt_proxyips(region="ALL", timeout=timeout, max_deep_probe=max_deep_probe)
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    now_cst = now_utc + datetime.timedelta(hours=8)

    # Keep only verified / reachable rows so online JSON stays compact and high-signal
    clean_results = [
        r
        for r in res.get("results", [])
        if r.get("reachable") and r.get("cf_proxy_ok") is not False
    ]

    payload = {
        "ok": True,
        "mode": "auto_cached",
        "region": "ALL",
        "region_label": "全球全池",
        "updated_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "updated_at_cst": now_cst.strftime("%Y-%m-%d %H:%M CST"),
        "elapsed_sec": res.get("elapsed_sec", 0),
        "sources": res.get("sources", []),
        "harvested_total": res.get("harvested_total", 0),
        "coarse_residential": res.get("coarse_residential", 0),
        "total": res.get("total", 0),
        "reachable": res.get("reachable", 0),
        "cf_verified_count": res.get("cf_verified_count", 0),
        "residential_count": res.get("residential_count", 0),
        "results": clean_results,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Build pre-verified ProxyIP JSON feed")
    parser.add_argument("--out", default="proxyips.json", help="Output JSON file path")
    parser.add_argument("--max-deep-probe", type=int, default=64)
    parser.add_argument("--timeout", type=float, default=4.0)
    args = parser.parse_args()

    payload = build_feed(Path(args.out), max_deep_probe=args.max_deep_probe, timeout=args.timeout)
    print(
        f"Built {args.out}: harvested={payload['harvested_total']}, "
        f"cf_verified={payload['cf_verified_count']}, "
        f"residential={payload['residential_count']}, "
        f"saved={len(payload['results'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
