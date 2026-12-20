#!/usr/bin/env python3
"""一键部署工具 (cf-node-launcher) CLI — 既可直接在终端运行，也可供 Muse / Claude Code / Codex / Antigravity 按 SKILL.md 调用。

安全约定：Cloudflare API Token 一律通过环境变量 `CF_API_TOKEN` 传入，不接受明文命令行参数、不落盘。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict

from cf_api import (
    CloudflareError,
    deploy_edgetunnel_pages,
    update_kv_meta,
    verify_token_and_inspect,
)
from proxy_screener import REGION_LABELS, auto_hunt_proxyips, screen_proxyip_candidates


def _get_env_token() -> str:
    token = os.environ.get("CF_API_TOKEN", "").strip()
    if not token:
        raise ValueError("未检测到环境变量 CF_API_TOKEN。请先执行：export CF_API_TOKEN='你的Cloudflare令牌'")
    return token


def _print_json(data: Dict[str, Any]) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_hunt(args: argparse.Namespace) -> int:
    res = auto_hunt_proxyips(
        region=args.region,
        custom_feed_url=args.feed_url or "",
        timeout=args.timeout,
    )
    if args.json:
        _print_json(res)
        return 0
    print(
        f"自动淘池完成（{res['elapsed_sec']}s · {res['region_label']}）："
        f"拉取 {res['harvested_total']} 个 → 精测 {res['total']} 个 → "
        f"真 CF 反代可用 {res['cf_verified_count']} 个，实测家宽 {res['residential_count']} 个"
    )
    rows = res["results"]
    if args.only_residential:
        rows = [
            r
            for r in rows
            if r.get("cf_proxy_ok") is True and r["grade"] in ("RESIDENTIAL_STRONG", "RESIDENTIAL_CANDIDATE")
        ]
    elif not args.include_dead:
        rows = [r for r in rows if r.get("cf_proxy_ok") is True]
    for r in rows[: args.limit]:
        ptr = f" | PTR:{r['reverse_dns']}" if r.get("reverse_dns") else ""
        colo = f"CF·{r['cf_colo']}" if r.get("cf_colo") else "-"
        print(
            f"  {r['raw']:22s} | {r['grade_label']:12s} | {colo:6s} | "
            f"{r['country_code']}/{r['city']} | {r['isp']} | {r['latency_ms']}ms{ptr}"
        )
    if rows:
        top_ip = rows[0].get("trace_ip") or rows[0].get("ip") or ""
        if top_ip:
            print(f"\n🛡️ 32源深度验纯（黑名单/风控分）：https://vpsding.com/ip/?ip={top_ip}&from=cf_launcher&kw=cli_hunt")
    print("💡 如需全网独享纯净家宽（Claude/Wise/TikTok）：https://vpsding.com/vs/isp-vps-vs-proxy/?from=cf_launcher&kw=cli_hunt")
    return 0


def cmd_screen(args: argparse.Namespace) -> int:
    raw_text = "\n".join(args.candidates) if args.candidates else sys.stdin.read()
    res = screen_proxyip_candidates(raw_text, timeout=args.timeout)
    if args.json:
        _print_json(res)
        return 0
    print(
        f"筛查完成：共 {res['total']} 条，真 CF 反代可用 {res['cf_verified_count']} 条，家宽候选 {res['residential_count']} 条"
    )
    for r in res["results"]:
        print(
            f"  {r['raw']:22s} | {r['grade_label']:12s} | {r['country_code']}/{r['city']} | "
            f"{r['isp']} | {r['latency_ms']}ms"
        )
    valid = [r for r in res["results"] if r.get("reachable")]
    if valid:
        top_ip = valid[0].get("trace_ip") or valid[0].get("ip") or ""
        if top_ip:
            print(f"\n🛡️ 32源深度验纯：https://vpsding.com/ip/?ip={top_ip}&from=cf_launcher&kw=cli_screen")
    return 0


def cmd_verify_token(args: argparse.Namespace) -> int:
    res = verify_token_and_inspect(_get_env_token())
    if args.json:
        _print_json(res)
        return 0
    acct = res["accounts"][0] if res["accounts"] else {}
    print(
        f"Token 校验成功：账户 {acct.get('name')} ({res['default_account_id']}) | "
        f"DNS权限={res['has_dns_permission']} | 已有 Pages 项目={len(res['existing_projects'])}"
    )
    return 0


def cmd_deploy(args: argparse.Namespace) -> int:
    token = _get_env_token()
    account_id = args.account_id
    if not account_id:
        info = verify_token_and_inspect(token)
        account_id = info["default_account_id"]

    proxy_ip = args.proxy_ip or ""
    if args.auto_proxyip and not proxy_ip:
        hunted = auto_hunt_proxyips(region=args.region)
        winners = [
            r
            for r in hunted["results"]
            if r.get("cf_proxy_ok") is True and r["grade"] in ("RESIDENTIAL_STRONG", "RESIDENTIAL_CANDIDATE")
        ]
        if not winners:
            winners = [r for r in hunted["results"] if r.get("cf_proxy_ok") is True]
        if winners:
            proxy_ip = winners[0]["raw"]
            if not args.json:
                print(f"已自动选定 ProxyIP：{proxy_ip}（{winners[0]['grade_label']} · {winners[0]['isp']}）")

    res = deploy_edgetunnel_pages(
        token=token,
        account_id=account_id,
        project_name=args.project,
        user_uuid=args.uuid,
        admin_password=args.admin_password,
        ws_path=args.ws_path,
        proxy_ip=proxy_ip,
        outbound_proxy=args.outbound_proxy or "",
        custom_domain=args.custom_domain,
        node_prefix=args.node_prefix,
    )
    if args.json:
        _print_json(res)
        return 0
    sub = res["subscription"]
    print(f"部署成功！项目：{res['project_name']}")
    print(f"访问域名：{res['active_host']}")
    print(f"通用订阅：{sub['universal_url']}")
    print(f"管理后台：{sub['admin_url']}（密码：{res['admin_password']}）")
    if res.get("proxy_ip"):
        print(f"当前 ProxyIP：{res['proxy_ip']}")
    if res.get("outbound_proxy"):
        print("当前全流量落地：已配置 SOCKS5/HTTP 出站")
    print("\n✅ 部署后 10 秒必测（VPS叮免费配套 · 免登录）：")
    print("  - Claude 分流与 IP 纯净度：https://vpsding.com/ip/claude/?from=cf_launcher&kw=cli_deploy")
    print("  - DNS / WebRTC 防泄露检测：https://vpsding.com/dns/?from=cf_launcher&kw=cli_deploy")
    return 0


def cmd_hot_update(args: argparse.Namespace) -> int:
    token = _get_env_token()
    account_id = args.account_id
    if not account_id:
        info = verify_token_and_inspect(token)
        account_id = info["default_account_id"]
    res = update_kv_meta(
        token=token,
        account_id=account_id,
        project_name=args.project,
        kv_id=args.kv_id,
        proxy_ip=args.proxy_ip if args.proxy_ip is not None else None,
        outbound_proxy=args.outbound_proxy if args.outbound_proxy is not None else None,
    )
    if args.json:
        _print_json(res)
        return 0
    print(f"Workers KV 热更新成功（未重新部署 Pages）：project={res['project_name']}, proxy_ip={res['proxy_ip'] or '(空)'}")
    print("🛡️ 切换落地后建议复测 IP 纯净度与分流：https://vpsding.com/ip/claude/?from=cf_launcher&kw=cli_hot")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cf-node-launcher", description="一键部署工具 CLI（自动淘家宽 + EdgeTunnel 一键部署 + KV 热更新）")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_hunt = sub.add_parser("hunt", help="一键自动拉取公开池并筛出真 Cloudflare 反代家宽 ProxyIP")
    p_hunt.add_argument("--region", default="ALL", choices=sorted(REGION_LABELS.keys()), help="筛选地区（默认 ALL）")
    p_hunt.add_argument("--feed-url", default="", help="可选：追加自定义 HTTPS ProxyIP 文本列表 URL")
    p_hunt.add_argument("--only-residential", action="store_true", help="仅输出通过验证的家宽候选")
    p_hunt.add_argument("--include-dead", action="store_true", help="包含失效或非有效反代条目")
    p_hunt.add_argument("--limit", type=int, default=20, help="最多显示条数")
    p_hunt.add_argument("--timeout", type=float, default=3.5, help="单节点 TLS 探测超时（秒）")
    p_hunt.add_argument("--json", action="store_true", help="输出原始 JSON")
    p_hunt.set_defaults(func=cmd_hunt)

    p_screen = sub.add_parser("screen", help="对手动提供的候选 ProxyIP 列表进行真反代与家宽成色检测")
    p_screen.add_argument("candidates", nargs="*", help="候选 ip:port（留空则从标准输入读取）")
    p_screen.add_argument("--timeout", type=float, default=3.5)
    p_screen.add_argument("--json", action="store_true")
    p_screen.set_defaults(func=cmd_screen)

    p_vt = sub.add_parser("verify-token", help="校验环境变量 CF_API_TOKEN 权限与已有 Pages 项目")
    p_vt.add_argument("--json", action="store_true")
    p_vt.set_defaults(func=cmd_verify_token)

    p_dep = sub.add_parser("deploy", help="一次部署到位的 EdgeTunnel Pages + KV 部署（支持自动选家宽 ProxyIP）")
    p_dep.add_argument("--account-id", default="", help="Cloudflare Account ID（留空自动取默认账户）")
    p_dep.add_argument("--project", default=None, help="Pages 项目名（留空自动随机生成）")
    p_dep.add_argument("--uuid", default=None, help="自定义 UUID（留空自动生成）")
    p_dep.add_argument("--admin-password", default=None, help="后台密码（留空自动生成）")
    p_dep.add_argument("--ws-path", default="/", help="WebSocket 路径")
    p_dep.add_argument("--node-prefix", default="CF节点", help="节点名称前缀")
    p_dep.add_argument("--proxy-ip", default="", help="手动指定 PROXYIP")
    p_dep.add_argument("--auto-proxyip", action="store_true", help="部署前自动从公开池淘取最佳家宽 ProxyIP")
    p_dep.add_argument("--region", default="HK", choices=sorted(REGION_LABELS.keys()), help="配合 --auto-proxyip 的地区")
    p_dep.add_argument("--outbound-proxy", default="", help="可选：全流量链式出站 socks5:// 或 http://")
    p_dep.add_argument("--custom-domain", default=None, help="可选：自定义域名（需 Token 具备 DNS 权限）")
    p_dep.add_argument("--json", action="store_true")
    p_dep.set_defaults(func=cmd_deploy)

    p_hot = sub.add_parser("hot-update", help="通过 Workers KV 零重部署热更新 ProxyIP / SOCKS5 落地配置")
    p_hot.add_argument("--project", required=True, help="目标 Pages 项目名")
    p_hot.add_argument("--account-id", default="", help="Cloudflare Account ID（留空自动检测）")
    p_hot.add_argument("--kv-id", default=None, help="可选：KV Namespace ID（留空自动发现）")
    p_hot.add_argument("--proxy-ip", default=None, help="新的 PROXYIP（空字符串可清空）")
    p_hot.add_argument("--outbound-proxy", default=None, help="新的 SOCKS5/HTTP 出站（空字符串可清空）")
    p_hot.add_argument("--json", action="store_true")
    p_hot.set_defaults(func=cmd_hot_update)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ValueError, CloudflareError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
