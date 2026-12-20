# ⚡ cf-node-launcher — Cloudflare 节点一键部署 & 自动淘家宽工具

[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B%20Stdlib%20Only-3776ab?logo=python&logoColor=white)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero-10b981)](#核心特性)
[![License: MIT](https://img.shields.io/badge/License-MIT-f97316)](LICENSE)
[![Maintained by VPS叮](https://img.shields.io/badge/Maintained%20by-VPS%E5%8F%AE%20(vpsding.com)-0ea5e9)](https://vpsding.com/?from=cf_launcher&kw=readme_badge)

> **10 秒把 EdgeTunnel 免费部署到你自己的 Cloudflare Pages + 一键从公开池自动淘「真 Cloudflare 反代家宽 ProxyIP」**
>
> - **零外部依赖**：仅需 Python 3.9+ 标准库（无需 Node / Docker / `pip install` / AI 额度）。
> - **纯本机运行**：Token 只在内存或单次环境变量中使用，绝不落盘、绝不上传任何第三方服务器。
> - **双模式通吃**：附带**中文极简 Web 控制台**（适合所有人，双击启动）+ **CLI & `SKILL.md`**（原生适配 Claude Code / Codex / Muse / Antigravity）。
> - **打通 32 源验纯**：筛出的每个家宽 ProxyIP 支持一键跳转 [VPS叮 IP 纯净度实验室](https://vpsding.com/ip/?from=cf_launcher&kw=readme_top) 查 32 源黑名单、原生/广播属性与 Claude 分流一致性。

---

## 📸 界面预览

### 极简 3 步部署台（左侧预填最小权限 Token · 右侧粘贴 10 秒出订阅与二维码）

![cf-node-launcher 主界面](docs/preview-home.png)

### 一键自动淘家宽（真 CF TLS 反代验证 + 双库复核 + 一键 32 源验纯）

![cf-node-launcher 一键自动淘家宽 ProxyIP 筛选器](docs/preview-screener.png)

---

## 🚀 30 秒快速上手

### 方式一：打开中文可视化 Web 台（推荐，零门槛）

**macOS / Linux：**

```bash
git clone https://github.com/0xkaka/cf-node-launcher.git
cd cf-node-launcher
./start.sh        # 默认监听 http://127.0.0.1:8787（可用 ./start.sh 9090 指定端口）
```

**Windows：**

1. 点击右上角 **Code → Download ZIP** 解压（或 `git clone`）。
2. 直接双击运行根目录的 **`start.bat`**，会自动拉起服务并打开浏览器 `http://127.0.0.1:8787`。

进入页面后：
1. **想先淘家宽**：点右上角 **「家宽筛选」→ 选地区 →「🔍 一键自动淘家宽」**，几秒即可自动筛出通过真实 Cloudflare TLS 反代验证的家宽 ProxyIP；点击每行右侧 **「🛡️ 32源验纯」** 可直接用 [VPS叮 IP 检测实验室](https://vpsding.com/ip/?from=cf_launcher&kw=readme_screener) 复查该真实出口 IP 的黑名单与风控分。
2. **一键部署节点**：按界面 3 步粘贴仅含 3 项最小权限的 Cloudflare Token，10 秒完成 Pages + KV 部署，直接获得 Clash / 小火箭 / v2rayNG / sing-box 订阅与纯离线二维码。

### 方式二：CLI 命令行或交给 AI Agent（内置 `SKILL.md`）

```bash
# 1. 一键自动淘香港 / 全球真反代家宽 ProxyIP（无需 Cloudflare Token、无需 AI）
python3 cli.py hunt --region HK --only-residential
python3 cli.py hunt --region ALL --only-residential

# 2. 一次部署到位（Token 仅通过环境变量传入，绝不落盘）
export CF_API_TOKEN="你的_3项最小权限_Cloudflare_Token"
python3 cli.py deploy --auto-proxyip --region HK

# 3. 如需全网稳定独享家宽：接入自有 SOCKS5 / HTTP 落地
python3 cli.py deploy --outbound-proxy "socks5://user:pass@host:1080"

# 4. 后续换家宽 / 换 SOCKS5 落地：直接热写入 Workers KV，零重部署避风控
python3 cli.py hot-update --project cfnode-xxxx --proxy-ip "<筛选出的家宽IP:端口>"
```

---

## ✨ 核心特性

1. **一键全自动淘家宽 ProxyIP（免找池子、免接 AI）**：
   - 自动并发通过 Cloudflare DoH 解析多地区公开社区 ProxyIP 池 + 拉取公开 GitHub 列表源。
   - **第一阶段**批量查 ASN / ISP / `hosting` / `proxy` 标记，~1-2 秒淘汰约 98% 机房段。
   - **第二阶段**对候选节点发起**真实 Cloudflare TLS SNI `/cdn-cgi/trace` 反代实测**（排除直连 CF 边缘假阳性）+ **HTTPS `api.ipquery.io` 双库复核** + **本地 PTR 反向解析**，精准区分「真反代·高置信家宽」「真反代·机房 IP」与「失效/非反代」。
   - 每条可用结果自带 **「🛡️ 32源验纯」** 按钮，一键把真实 `trace_ip` 送往 [VPS叮 32 源风控库](https://vpsding.com/ip/?from=cf_launcher&kw=readme_feature) 深查黑名单与同段污染。
2. **原生 `PROXYIP` 借道 + `SOCKS5 / HTTP` 全流量双出站**：
   - [edgetunnel_worker.js](templates/edgetunnel_worker.js) 同时支持 `PROXYIP`（针对套 Cloudflare 的目标站）与标准 RFC 1928 `SOCKS5` / `HTTP CONNECT` 链式出站（对全网所有站点生效）。
3. **Workers KV 零重部署热更新**：
   - 首次部署完成后，更换 `PROXYIP`、`SOCKS5/HTTP` 落地或优选入口全部直接写入 **Workers KV** 即时生效，避免反复重发 Pages 触发 Cloudflare 滥用风控。
4. **31 节点本机真实测速与自定义优选**：
   - 内置 30 个多地区 Cloudflare 优选入口（含直连共 31 个节点），支持本机并发 TCP+TLS 握手测速、批量粘贴自定义优选 IP，以及一键将最快 16 个入口热写回 KV。
5. **最小权限预填授权 & 离线全格式导出**：
   - 默认仅需 3 项最小权限（`Account Settings:Read`、`Pages:Edit`、`Workers KV Storage:Edit`）；内置 Clash YAML、sing-box JSON、Base64、小火箭/v2rayNG 一键导入与本地 SVG 二维码。

---

## 🛡️ 部署后 10 秒必测（配套免费工具 · 免登录）

节点导入客户端后，建议立刻完成这 3 项免费核验，避免出口被污染或 DNS 泄露导致 Claude / Wise / TikTok 触发风控：

1. **IP 纯净度 & Claude 20 域名分流一致性检测**：[https://vpsding.com/ip/claude/](https://vpsding.com/ip/claude/?from=cf_launcher&kw=readme_check_claude)（终端快速查本机出口：`curl -sL https://vpsding.com/check`）
2. **DNS / WebRTC 防泄露检测**：[https://vpsding.com/dns/](https://vpsding.com/dns/?from=cf_launcher&kw=readme_check_dns)
3. **想要全网独享稳定家宽（而不只是套 CF 站点借道）？** 先看这份实测对比：[月均 $0.7 静态家宽代理 vs 双 ISP VPS 怎么选](https://vpsding.com/vs/isp-vps-vs-proxy/?from=cf_launcher&kw=readme_check_vs)

---

## 🧰 配套免费生态工具（由 VPS叮 / 0xkaka 开源维护）

| 工具 / 页面 | 解决什么问题 | 直达入口 |
| :--- | :--- | :--- |
| **VPS叮 · 实时库存监控** | 24 家高性价比 CN2 GIA / CMIN2 / 9929 / 双 ISP VPS 实时有货监控与 TG 秒推 | [vpsding.com](https://vpsding.com/?from=cf_launcher&kw=readme_eco_home) |
| **IP 纯净度 & Claude 分流实验室** | 32 源融合风控评分、原生/家宽识别、Claude 20 域名分流一致性 + 6 客户端规则生成 | [vpsding.com/ip/claude/](https://vpsding.com/ip/claude/?from=cf_launcher&kw=readme_eco_claude) |
| **DNS / WebRTC 防泄露检测** | 10 秒排查国内 DNS 抢答、WebRTC 暴露真实内网/公网 IP 与时区偏差 | [vpsding.com/dns/](https://vpsding.com/dns/?from=cf_launcher&kw=readme_eco_dns) |
| **静态家宽代理 vs 双 ISP VPS 对比** | 给 `SOCKS5` 全流量落地选型的避坑指南（Claude / Wise / TikTok / 跨境实测） | [vpsding.com/vs/isp-vps-vs-proxy/](https://vpsding.com/vs/isp-vps-vs-proxy/?from=cf_launcher&kw=readme_eco_vs) |
| **HomePort · 自宅节点一键装** | 把自有 VPS 一键变成低延迟加密代理节点与落地机 | [0xkaka/homeport](https://github.com/0xkaka/homeport) |
| **claude-ip-check · 终端一键验纯** | 命令行快速核验当前代理出口的 Claude 可用性与风险分 | [0xkaka/claude-ip-check](https://github.com/0xkaka/claude-ip-check) |

---

## ⚠️ 诚实说明与合规提示

- **关于 `PROXYIP` 性质**：公开池淘出的 `PROXYIP` 属于**借道公共出口**，只对**套了 Cloudflare 的网站**生效，且陌生人的主机随时可能下线或切换 IP；如需全网所有站点走稳定独享家宽，请使用内置的 `SOCKS5 / HTTP` 全流量落地功能对接自有住宅代理或双 ISP VPS。
- **关于隐私与安全**：所有 Cloudflare API Token 仅在内存或单次环境变量中使用，**不写入磁盘、不打印到日志、不发送给任何第三方服务器**。服务默认仅监听 `127.0.0.1`；部署完成后可随时前往 [Cloudflare API 令牌页](https://dash.cloudflare.com/profile/api-tokens) 吊销一次性 Token。
- **关于合规与致谢**：本工具仅用于网络技术学习、自有站点与自建边缘连通性测试，请遵守 Cloudflare 服务条款及当地法律法规。Worker 模板参考社区开源 EdgeTunnel 实现并精简适配了 Workers KV 热更新与双出站能力。

## 🧪 运行测试

```bash
python3 -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)
