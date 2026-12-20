# cf-node-launcher

[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B%20Stdlib%20Only-3776ab?logo=python&logoColor=white)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero-10b981)](#核心特性)
[![License: MIT](https://img.shields.io/badge/License-MIT-f97316)](LICENSE)

> **零依赖 Cloudflare Pages EdgeTunnel 一键部署 & 自动淘真反代家宽 ProxyIP 工具包**
>
> 仅依赖 Python 3.9+ 标准库（无需 Node / Docker / `pip install` / AI 额度），提供 **中文 Web 控制台**、**CLI** 与 **AI Agent `SKILL.md`**，支持纯本机运行（Token 仅存内存、不落盘）或部署为无状态 Cloudflare Pages 在线台。

- **在线免安装体验（无状态边缘转发）**：https://cf-edge-kit.pages.dev
- **源码本机运行（零中转，推荐技术用户）**：克隆本仓库执行 `./start.sh`（macOS / Linux）或双击 `start.bat`（Windows）

> [!CAUTION]
> **务必使用专门注册的 Cloudflare 免费小号，切勿使用主力大号！**
> 请勿在托管重要生产网站、主域名、付费订阅或企业资产的 Cloudflare 主账号上部署节点，避免因流量异常或平台风控导致主号受牵连。Cloudflare 免费注册无需绑卡，建议单独注册独立小号隔离使用。

---

## 界面预览

![Web 控制台主界面](docs/preview-home.png)

![一键自动淘家宽 ProxyIP 筛选器](docs/preview-screener.png)

---

## 快速上手

### 1. 本机 Web 控制台（零依赖）

**macOS / Linux：**

```bash
git clone https://github.com/0xkaka/cf-node-launcher.git
cd cf-node-launcher
./start.sh        # 默认监听 http://127.0.0.1:8787（可传端口：./start.sh 9090）
```

**Windows：**

下载仓库 ZIP 解压（或 `git clone`）后，直接双击根目录的 `start.bat` 即可启动并自动打开浏览器 `http://127.0.0.1:8787`。

### 2. CLI 或 AI Agent（内置 `SKILL.md`）

原生适配 Claude Code / Codex / Muse / Antigravity：

```bash
# 1. 自动拉取公开池并筛出真 Cloudflare 反代家宽 ProxyIP（无需 Token）
python3 cli.py hunt --region HK --only-residential
python3 cli.py hunt --region ALL --only-residential

# 2. 一次部署到位（Token 仅通过环境变量传入，不落盘）
export CF_API_TOKEN="你的_3项最小权限_Cloudflare_Token"
python3 cli.py deploy --auto-proxyip --region HK

# 3. 接入自有 SOCKS5 / HTTP 全流量落地
python3 cli.py deploy --outbound-proxy "socks5://user:pass@host:1080"

# 4. 后续更换 ProxyIP / 落地出站：直接热写入 Workers KV，零重部署避风控
python3 cli.py hot-update --project cfnode-xxxx --proxy-ip "<IP:端口>"
```

---

## 核心特性

1. **自动淘真反代家宽 ProxyIP**：通过 Cloudflare DoH 并发解析公开社区 ProxyIP DNS 池与 GitHub 列表源；先经批量 ASN/ISP 粗筛剔除 ~98% 机房段，再执行**真实 Cloudflare TLS SNI `/cdn-cgi/trace` 反代验证**（排除直连 CF 边缘假阳性）+ `api.ipquery.io` 双库复核 + 本地 PTR 反向解析。
2. **双出站架构（`PROXYIP` + `SOCKS5 / HTTP`）**：[templates/edgetunnel_worker.js](templates/edgetunnel_worker.js) 同时支持针对套 CF 站点的 `PROXYIP` 借道，以及对全网生效的 RFC 1928 `SOCKS5` / `HTTP CONNECT` 链式出站。
3. **Workers KV 零重部署热更新**：首次部署后，修改 `PROXYIP`、链式出站或优选入口全部直接写入 Workers KV 即时生效，避免反复重发 Pages 触发风控。
4. **31 节点本机 TLS 测速与离线导出**：内置 30 个多地区 Cloudflare 优选入口（含直连共 31 个），支持本机并发 TCP+TLS 测速、自定义粘贴入口并热写 KV；内置 Clash YAML、sing-box JSON、Base64、小火箭 / v2rayNG 一键导入与离线 SVG 二维码。
5. **最小权限预填授权**：默认仅申请 3 项账户权限（`Account Settings:Read`、`Pages:Edit`、`Workers KV Storage:Edit`）；支持按需构建无状态 Cloudflare Pages 在线版（见 `online/worker_template.js` 与 `scripts/build_cf_pages.py`）。

---

## 部署后验证（可选）

节点导入客户端后，可用以下免费在线检测工具排查出口 IP 风险与本地 DNS 泄露：

- **IP 纯净度 & Claude 20 域名分流一致性**：[vpsding.com/ip/claude/](https://vpsding.com/ip/claude/?from=cf_launcher&kw=readme) （终端快速查当前出口：`curl -sL https://vpsding.com/check`）
- **DNS / WebRTC 防泄露检测**：[vpsding.com/dns/](https://vpsding.com/dns/?from=cf_launcher&kw=readme)
- **全网独享住宅方案参考（静态家宽代理 vs 双 ISP VPS）**：[vpsding.com/vs/isp-vps-vs-proxy/](https://vpsding.com/vs/isp-vps-vs-proxy/?from=cf_launcher&kw=readme)

---

## 安全边界与诚实说明

- **账号隔离（强烈建议）**：请务必使用单独注册的 **Cloudflare 免费小号**（无需绑卡）进行部署，**切勿使用主力大号**或绑定重要业务/主域名的账号，避免潜在风控连带影响。
- **关于公开 `PROXYIP`**：公开池淘出的 `PROXYIP` 属于共享公共中转出口，仅对套 Cloudflare 的站点生效且随时可能轮换；请勿用于登录银行、支付或高风控主力账号。如需全网稳定的独享住宅出口，请通过 `SOCKS5 / HTTP` 出站对接自有住宅代理或双 ISP VPS。
- **关于凭证安全**：本机模式下所有 Cloudflare API Token 仅在内存或单次环境变量中使用，**不落盘、不记日志、不经第三方中转**；服务默认仅监听 `127.0.0.1`。部署完成后可随时在 [Cloudflare API 令牌页](https://dash.cloudflare.com/profile/api-tokens) 吊销一次性 Token。
- **合规说明与致谢**：本项目仅用于网络连通性研究与边缘计算学习，请遵守 Cloudflare 服务条款与当地法律法规。Worker 模板基于开源社区 EdgeTunnel 架构精简并扩展了 Workers KV 热更新与双出站支持。

## 运行测试

```bash
python3 -m unittest discover -s tests -v
```

## Related

- [VPS叮 (vpsding.com)](https://vpsding.com/?from=cf_launcher&kw=readme_rel) — 实时 VPS 库存监控与免费 IP / DNS 检测实验室
- [0xkaka/homeport](https://github.com/0xkaka/homeport) — 自有 VPS 节点一键部署工具
- [0xkaka/claude-ip-check](https://github.com/0xkaka/claude-ip-check) — 终端一键核验出口 IP 与 Claude 风控状态

## License

[MIT](LICENSE)
