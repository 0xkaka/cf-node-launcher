# 一键部署工具（cf-node-launcher）

> **零依赖 Cloudflare Pages + EdgeTunnel 一键节点生成器 & 自动淘家宽工具包**  
> 仅需 Python 3.9+ 标准库（无需 Node / Docker / AI 额度），纯本机运行，不存储任何 Cloudflare API Token。  
> 同时提供 **中文极简 Web 控制台** 与 **CLI + `SKILL.md`**（原生支持 Muse / Claude Code / Codex / Antigravity）。

## 方式一：打开中文可视化 Web 台（推荐，零门槛）

```bash
git clone https://github.com/0xkaka/cf-node-launcher.git
cd cf-node-launcher
./start.sh        # 默认监听 http://127.0.0.1:8787
# 或指定端口：./start.sh 9090
```

启动后浏览器打开 `http://127.0.0.1:8787`：
- 点击顶部 **「家宽筛选」→「🔍 一键自动淘家宽」**，无需自己找任何池子、无需接 AI，几秒自动从公开池筛出通过真实 Cloudflare TLS 反代验证的家宽 ProxyIP。
- 按界面 3 步粘贴最小权限 Cloudflare Token，10 秒完成 Pages + KV 部署，直接生成 Clash / sing-box / Base64 / 离线二维码。

## 方式二：CLI 或交给 AI Agent（`SKILL.md`）

```bash
# 1. 一键自动淘香港 / 全球真反代家宽 ProxyIP（无需 Token、无需 AI）
python3 cli.py hunt --region HK --only-residential
python3 cli.py hunt --region ALL --only-residential

# 2. 一次部署到位（Token 通过环境变量传入，绝不落盘）
export CF_API_TOKEN="你的_3项最小权限_Cloudflare_Token"
python3 cli.py deploy --auto-proxyip --region HK

# 3. 后续换家宽 / 换 SOCKS5 落地：直接热更新 Workers KV，不重部署 Pages 避风控
python3 cli.py hot-update --project cfnode-xxxx --proxy-ip "<筛选出的家宽IP:端口>"
```

## 核心特性

1. **一键全自动淘家宽 ProxyIP（免找池子、免接 AI）**：内置多地区公开社区 ProxyIP DNS 池（Cloudflare DoH 解析全部 A 记录）与公开 GitHub 列表源；先经批量 ASN/ISP 粗筛淘汰 ~98% 机房段，再执行 **真实 Cloudflare TLS SNI `/cdn-cgi/trace` 反代实测** + **HTTPS `api.ipquery.io` 双库复核** + **本地 PTR 反向解析**，准确区分「真反代家宽」「真反代机房」与「直连 CF 边缘/失效 IP」。
2. **原生 `SOCKS5 / HTTP` 全流量落地 + `PROXYIP` 借道双出站**：[edgetunnel_worker.js](templates/edgetunnel_worker.js) 同时支持 `PROXYIP`（对套 CF 站点生效）和标准 RFC 1928 `SOCKS5` / `HTTP CONNECT` 链式出站（对全网所有站点生效）。
3. **Workers KV 零重部署热更新**：首次部署完成后，更换 `PROXYIP`、`SOCKS5/HTTP` 落地或优选入口全部直接写入 **Workers KV** 即时生效，避免反复重发 Pages 触发 Cloudflare 滥用封禁。
4. **31 节点本机真实测速与自定义优选**：内置 30 个多地区 Cloudflare 优选入口（含直连共 31 个节点），支持本机并发 TCP+TLS 测速、粘贴自定义优选 IP，以及一键将最快的 16 个入口热写入 KV。
5. **最小权限预填授权 & 离线全格式导出**：默认仅需 3 项账户权限（`Account Settings:Read`、`Pages:Edit`、`Workers KV Storage:Edit`）；内置 Clash YAML、sing-box JSON、Base64、小火箭/v2rayNG 一键导入与纯本地 SVG 二维码。

## 诚实说明

- 公开池淘出的 `PROXYIP` 属于**借道公共出口**，只对**套了 Cloudflare 的网站**生效，且随时可能下线或轮换；如需全网稳定的住宅出口，请使用内置的 `SOCKS5 / HTTP` 全流量落地功能对接自有住宅代理或双 ISP VPS。
- 所有 Cloudflare API Token 仅在内存或单次环境变量中使用，**不写入磁盘、不打印到日志、不发送给任何第三方服务器**。
- 服务默认仅监听 `127.0.0.1` 本地回环地址；部署完成后可随时前往 [Cloudflare API 令牌页](https://dash.cloudflare.com/profile/api-tokens) 吊销一次性 Token。

## 运行测试

```bash
python3 -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)
