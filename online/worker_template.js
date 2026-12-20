/**
 * cf-node-launcher Online Edition — Cloudflare Pages Advanced Mode Worker (`_worker.js`).
 *
 * Security & privacy invariants:
 * - Zero persistence: Cloudflare API tokens are forwarded in-memory directly to
 *   `https://api.cloudflare.com/client/v4` and never logged, stored, or echoed.
 * - Same-origin enforcement on all POST /api/* endpoints.
 * - Zero SSRF / zero port-scanning: custom feed URLs, arbitrary IP screening,
 *   and server-side endpoint TCP sweeps are disabled online. Auto-hunt reads ONLY
 *   the pre-verified GitHub Actions snapshot from `proxyip-data` with edge caching.
 */

const CF_API_BASE = 'https://api.cloudflare.com/client/v4';
const PROXYIP_FEED_URL = 'https://raw.githubusercontent.com/0xkaka/cf-node-launcher/proxyip-data/proxyips.json';
const MAX_JSON_BODY = 262144;

const DEFAULT_ENDPOINTS = __DEFAULT_ENDPOINTS_JSON__;
const EDGETUNNEL_TEMPLATE = __EDGETUNNEL_TEMPLATE_JSON__;
const ROBOTS_MD5 = __ROBOTS_MD5_JSON__;
const ROBOTS_B64 = __ROBOTS_B64_JSON__;

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const HOST_RE = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/i;
const PROJECT_NAME_RE = /^[a-z0-9][a-z0-9-]{1,56}[a-z0-9]$/;
const IPV4_LITERAL_RE = /^\d{1,3}(?:\.\d{1,3}){3}$/;

const FREE_SECOND_LEVEL_SUFFIXES = new Set([
  'ccwu.cc', 'cc.cd', 'us.ci', 'de5.net', 'us.kg',
  'dpdns.org', 'eu.org', 'qzz.io', 'xx.kg',
]);

const EU_COUNTRIES = new Set([
  'DE', 'GB', 'UK', 'FR', 'NL', 'CH', 'SE', 'IT',
  'ES', 'PL', 'FI', 'NO', 'IE', 'AT', 'BE', 'DK',
]);

const REGION_LABELS = {
  ALL: '全球全池',
  HK: '香港',
  TW: '台湾',
  JP: '日本',
  SG: '新加坡',
  KR: '韩国',
  US: '美国',
  EU: '欧洲',
};

class AppError extends Error {
  constructor(message, status = 400, code = null) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

function baseHeaders(extra = {}) {
  return {
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'Referrer-Policy': 'strict-origin-when-cross-origin',
    ...extra,
  };
}

function jsonResp(status, payload) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: baseHeaders({ 'Content-Type': 'application/json; charset=utf-8' }),
  });
}

function textResp(status, text, contentType, filename = '') {
  const extra = { 'Content-Type': contentType };
  if (filename) extra['Content-Disposition'] = `attachment; filename="${filename}"`;
  return new Response(text, { status, headers: baseHeaders(extra) });
}

function utf8ToBase64(str) {
  const bytes = new TextEncoder().encode(str);
  let bin = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    bin += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(bin);
}

function jsEscape(val) {
  return String(val || '')
    .replace(/\\/g, '\\\\')
    .replace(/'/g, "\\'")
    .replace(/\n/g, '\\n')
    .replace(/\r/g, '');
}

function validateTokenFormat(token) {
  const t = String(token || '').trim();
  if (!t || t.length < 20 || /[\s\x00-\x20\x7f-\uffff]/.test(t)) {
    throw new AppError('Cloudflare API Token 格式不正确，请确认已完整复制（不要包含空格或换行）。', 400);
  }
  return t;
}

function normalizeHost(value) {
  let s = String(value || '').trim();
  if (s.includes('://')) {
    try {
      s = new URL(s).hostname || '';
    } catch {
      s = '';
    }
  }
  s = s.split('/')[0].split(':')[0].trim().toLowerCase().replace(/\.+$/, '');
  if (!s || !HOST_RE.test(s) || IPV4_LITERAL_RE.test(s)) {
    throw new AppError('请输入合法的域名（例如 demo.pages.dev 或 node.example.com）', 400);
  }
  if (s === 'localhost' || s.endsWith('.local') || s.endsWith('.internal') || s.endsWith('.localhost')) {
    throw new AppError('不允许填写本机或内网域名。', 400);
  }
  return s;
}

function normalizeUuid(value) {
  const s = String(value || '').trim().toLowerCase();
  if (!UUID_RE.test(s)) {
    throw new AppError('UUID 格式不正确，应为 36 位标准 UUID（如 xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx）', 400);
  }
  return s;
}

function normalizeWsPath(value) {
  let s = String(value || '/').trim();
  if (!s) return '/';
  if (!s.startsWith('/')) s = '/' + s;
  if (/[\s\x00-\x1f\x7f"'<>]/.test(s)) {
    throw new AppError('WebSocket 路径不能包含空格或特殊控制字符', 400);
  }
  return s;
}

function fullWsPath(wsPath) {
  const p = normalizeWsPath(wsPath);
  if (p.includes('ed=')) return p;
  return `${p}${p.includes('?') ? '&' : '?'}ed=2048`;
}

function parseEndpointsText(rawText, maxItems = 80) {
  const out = [];
  const seen = new Set();
  for (const rawLine of String(rawText || '').split(/\r?\n/)) {
    let line = rawLine.trim();
    if (!line || line.startsWith('#')) continue;
    let label = '';
    const hashIdx = line.indexOf('#');
    if (hashIdx >= 0) {
      label = line.slice(hashIdx + 1).trim();
      line = line.slice(0, hashIdx).trim();
    }
    if (!line) continue;
    let host = line;
    let port = 443;
    const colonParts = line.split(':');
    if (colonParts.length === 2 && !line.endsWith(']')) {
      const pNum = Number(colonParts[1]);
      if (Number.isInteger(pNum) && pNum >= 1 && pNum <= 65535) {
        host = colonParts[0].trim();
        port = pNum;
      }
    }
    host = host.replace(/^\[|\]$/g, '').trim();
    if (!host || /\s/.test(host)) continue;
    const key = `${host.toLowerCase()}:${port}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({
      host,
      port,
      label: label || `自选优选-${String(out.length + 1).padStart(2, '0')}`,
      region: '自定义入口',
    });
    if (out.length >= maxItems) break;
  }
  return out;
}

function buildNodeList(host, userUuid, wsPath = '/', nodePrefix = 'CF节点', endpoints = null) {
  const eps = Array.isArray(endpoints) && endpoints.length ? endpoints : DEFAULT_ENDPOINTS;
  const allEps = [{ host, port: 443, label: `${nodePrefix}-默认直连`, region: '默认入口' }, ...eps];
  const encodedPath = encodeURIComponent(fullWsPath(wsPath));
  const encodedHost = encodeURIComponent(host);
  return allEps.map((ep, idx) => {
    const epHost = String(ep.host || '').trim();
    const epPort = Number(ep.port) || 443;
    const label = String(ep.label || `${nodePrefix}-${String(idx + 1).padStart(2, '0')}`).trim();
    const hostFmt = epHost.includes(':') && !epHost.startsWith('[') ? `[${epHost}]` : epHost;
    const uri =
      `vless://${userUuid}@${hostFmt}:${epPort}` +
      `?encryption=none&security=tls&sni=${encodedHost}&fp=chrome` +
      `&type=ws&host=${encodedHost}&path=${encodedPath}` +
      `#${encodeURIComponent(label)}`;
    return {
      id: idx + 1,
      label,
      server: epHost,
      port: epPort,
      region: ep.region || '优选入口',
      uri,
    };
  });
}

function buildClashYaml(host, userUuid, wsPath = '/', nodePrefix = 'CF节点', endpoints = null) {
  const nodes = buildNodeList(host, userUuid, wsPath, nodePrefix, endpoints);
  const pathStr = fullWsPath(wsPath);
  const names = [];
  const proxiesLines = nodes.map((n) => {
    const safeName = n.label.replace(/["\r\n]/g, '');
    names.push(safeName);
    return [
      `  - name: "${safeName}"`,
      '    type: vless',
      `    server: ${n.server}`,
      `    port: ${n.port}`,
      `    uuid: ${userUuid}`,
      '    udp: true',
      '    tls: true',
      `    servername: ${host}`,
      '    client-fingerprint: chrome',
      '    network: ws',
      '    ws-opts:',
      `      path: "${pathStr}"`,
      '      headers:',
      `        Host: ${host}`,
    ].join('\n');
  });
  const nameYaml = names.map((nm) => `      - "${nm}"`).join('\n');
  return [
    'port: 7890',
    'socks-port: 7891',
    'allow-lan: false',
    'mode: rule',
    'log-level: info',
    'dns:',
    '  enable: true',
    '  enhanced-mode: fake-ip',
    '  nameserver:',
    '    - 223.5.5.5',
    '    - 119.29.29.29',
    'proxies:',
    proxiesLines.join('\n'),
    'proxy-groups:',
    '  - name: "节点选择"',
    '    type: select',
    '    proxies:',
    '      - "自动优选"',
    nameYaml,
    '  - name: "自动优选"',
    '    type: url-test',
    '    url: "https://www.gstatic.com/generate_204"',
    '    interval: 300',
    '    tolerance: 50',
    '    proxies:',
    nameYaml,
    'rules:',
    '  - GEOIP,CN,DIRECT',
    '  - MATCH,节点选择',
    '',
  ].join('\n');
}

function buildSingboxJson(host, userUuid, wsPath = '/', nodePrefix = 'CF节点', endpoints = null) {
  const nodes = buildNodeList(host, userUuid, wsPath, nodePrefix, endpoints);
  const pathStr = fullWsPath(wsPath);
  const tags = nodes.map((n) => n.label);
  const outbounds = nodes.map((n) => ({
    type: 'vless',
    tag: n.label,
    server: n.server,
    server_port: n.port,
    uuid: userUuid,
    tls: {
      enabled: true,
      server_name: host,
      utls: { enabled: true, fingerprint: 'chrome' },
    },
    transport: {
      type: 'ws',
      path: pathStr,
      headers: { Host: host },
    },
  }));
  return JSON.stringify(
    {
      log: { level: 'info' },
      outbounds: [
        { type: 'selector', tag: '节点选择', outbounds: ['自动优选', ...tags], default: '自动优选' },
        {
          type: 'urltest',
          tag: '自动优选',
          outbounds: tags,
          url: 'https://www.gstatic.com/generate_204',
          interval: '5m',
        },
        ...outbounds,
        { type: 'direct', tag: 'direct' },
      ],
    },
    null,
    2,
  );
}

function buildBase64Sub(host, userUuid, wsPath = '/', nodePrefix = 'CF节点', endpoints = null) {
  const nodes = buildNodeList(host, userUuid, wsPath, nodePrefix, endpoints);
  return utf8ToBase64(nodes.map((n) => n.uri).join('\n'));
}

function buildSubscriptionBundle(host, userUuid, wsPath = '/', nodePrefix = 'CF节点', endpoints = null) {
  const h = normalizeHost(host);
  const u = normalizeUuid(userUuid);
  const wp = normalizeWsPath(wsPath);
  const nodes = buildNodeList(h, u, wp, nodePrefix, endpoints);
  const universalUrl = `https://${h}/sub?token=${encodeURIComponent(u)}`;
  const clashUrl = `${universalUrl}&target=clash`;
  const singboxUrl = `${universalUrl}&target=singbox`;
  const base64Url = `${universalUrl}&target=base64`;
  const subB64Url = utf8ToBase64(base64Url);
  return {
    host: h,
    uuid: u,
    ws_path: wp,
    admin_url: `https://${h}/admin`,
    universal_url: universalUrl,
    clash_url: clashUrl,
    singbox_url: singboxUrl,
    base64_url: base64Url,
    deep_links: {
      clash: `clash://install-config?url=${encodeURIComponent(clashUrl)}&name=${encodeURIComponent('CF节点')}`,
      shadowrocket: `shadowrocket://add/sub://${subB64Url}?remark=${encodeURIComponent('CF节点')}`,
      v2rayng: `v2rayng://install-sub?url=${encodeURIComponent(base64Url)}&name=${encodeURIComponent('CF节点')}`,
    },
    clash_yaml: buildClashYaml(h, u, wp, nodePrefix, endpoints),
    singbox_json: buildSingboxJson(h, u, wp, nodePrefix, endpoints),
    base64_content: buildBase64Sub(h, u, wp, nodePrefix, endpoints),
    nodes,
  };
}

function randomHex(bytesLen) {
  const arr = new Uint8Array(bytesLen);
  crypto.getRandomValues(arr);
  return Array.from(arr, (b) => b.toString(16).padStart(2, '0')).join('');
}

function generatePassword(length = 12) {
  const alphabet = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789';
  const arr = new Uint8Array(length);
  crypto.getRandomValues(arr);
  return Array.from(arr, (b) => alphabet[b % alphabet.length]).join('');
}

function sanitizeProjectName(rawName) {
  if (!rawName || !String(rawName).trim()) {
    return `cfnode-${randomHex(4)}`;
  }
  const name = String(rawName).trim().toLowerCase();
  if (!PROJECT_NAME_RE.test(name)) {
    throw new AppError('项目名称仅支持小写字母、数字和连字符（3~58位，且不能以连字符开头或结尾）。', 400);
  }
  return name;
}

function friendlyCfError(status, payload, defaultMsg) {
  const errors = payload && Array.isArray(payload.errors) ? payload.errors : null;
  let code = null;
  let msg = defaultMsg;
  if (errors && errors[0] && typeof errors[0] === 'object') {
    code = errors[0].code ?? null;
    const rawMsg = String(errors[0].message || '').trim();
    if (status === 401 || status === 403 || code === 9109 || code === 10000) {
      msg = `Cloudflare 权限不足或 Token 无效（${rawMsg || `HTTP ${status}`}）。请确认已按指引勾选 Account 级 Pages、Workers KV、Account Settings 权限。`;
    } else if (code === 8000007) {
      msg = '同名 Pages 项目已存在，请换一个项目名或直接从已有项目恢复。';
    } else if (code === 8000015) {
      msg = '该自定义域名已绑定到当前或其它 Pages 项目。';
    } else if (rawMsg) {
      msg = `Cloudflare API 返回错误：${rawMsg}`;
    }
  }
  return new AppError(msg, status || 502, code);
}

async function cfRequest(method, path, token, opts = {}) {
  const url = `${CF_API_BASE}${path}`;
  const headers = {
    Authorization: `Bearer ${token}`,
    'User-Agent': 'cf-node-launcher/1.2-web',
  };
  let body;
  if (opts.jsonBody !== undefined) {
    body = JSON.stringify(opts.jsonBody);
    headers['Content-Type'] = 'application/json';
  } else if (opts.formData !== undefined) {
    body = opts.formData;
  } else if (opts.rawBody !== undefined) {
    body = opts.rawBody;
    if (opts.contentType) headers['Content-Type'] = opts.contentType;
  }

  let resp;
  try {
    resp = await fetch(url, { method: method.toUpperCase(), headers, body });
  } catch (err) {
    throw new AppError(`无法连接 Cloudflare API（${err && err.name ? err.name : 'NetworkError'}），请稍后重试。`, 502);
  }

  if (opts.expectRawText) {
    const text = await resp.text();
    if (!resp.ok) {
      let parsed = {};
      try { parsed = JSON.parse(text); } catch {}
      throw friendlyCfError(resp.status, parsed, `Cloudflare 接口返回 HTTP ${resp.status}`);
    }
    return text;
  }

  let payload = {};
  try {
    payload = await resp.json();
  } catch {
    payload = {};
  }
  if (!resp.ok || (payload && payload.success === false)) {
    throw friendlyCfError(resp.status, payload, `Cloudflare 接口返回 HTTP ${resp.status}`);
  }
  return payload;
}

function summarizeProject(p) {
  const prodCfg = (p.deployment_configs && p.deployment_configs.production) || {};
  const kvBindings = prodCfg.kv_namespaces || {};
  const envVars = prodCfg.env_vars || {};
  const name = String(p.name || '');
  const isManaged = Boolean(
    name.startsWith('cfnode-') || name.startsWith('yunfan-') || ('UUID' in envVars) || ('KV' in kvBindings),
  );
  return {
    name,
    subdomain: p.subdomain || `${name}.pages.dev`,
    domains: Array.isArray(p.domains) ? p.domains : [],
    created_on: p.created_on || '',
    is_managed: isManaged,
  };
}

async function verifyTokenAndInspect(rawToken) {
  const token = validateTokenFormat(rawToken);
  const verifyRes = await cfRequest('GET', '/user/tokens/verify', token);
  const tokenStatus = verifyRes.result && verifyRes.result.status;
  if (tokenStatus !== 'active') {
    throw new AppError('该 API Token 未处于激活状态，请重新创建。', 401);
  }

  const acctRes = await cfRequest('GET', '/accounts?per_page=50', token);
  const rawAccounts = Array.isArray(acctRes.result) ? acctRes.result : [];
  if (!rawAccounts.length) {
    throw new AppError(
      '无法读取 Cloudflare 账户列表。请确认 Token 分类选择了「账户（Account）」而非「用户（User）」，且包含 Account Settings: Read 权限。',
      403,
    );
  }
  const accounts = rawAccounts
    .filter((a) => a && a.id)
    .map((a) => ({ id: a.id, name: a.name || a.id }));

  let hasDnsPermission = false;
  let zones = [];
  try {
    const zRes = await cfRequest('GET', '/zones?per_page=50', token);
    const rawZones = Array.isArray(zRes.result) ? zRes.result : [];
    hasDnsPermission = true;
    zones = rawZones
      .filter((z) => z && z.id && z.name)
      .map((z) => ({ id: z.id, name: z.name, status: z.status || '' }));
  } catch {
    hasDnsPermission = false;
  }

  const primaryAccountId = accounts[0].id;
  let existingProjects = [];
  try {
    const pRes = await cfRequest('GET', `/accounts/${primaryAccountId}/pages/projects`, token);
    existingProjects = (Array.isArray(pRes.result) ? pRes.result : [])
      .filter((p) => p && p.name)
      .map(summarizeProject);
  } catch (err) {
    if (err instanceof AppError && (err.status === 401 || err.status === 403)) {
      throw new AppError('该 Token 缺少 Cloudflare Pages 权限，请按第 1 步指引勾选 Account -> Cloudflare Pages -> Edit。', 403);
    }
  }

  return {
    ok: true,
    token_status: tokenStatus,
    accounts,
    default_account_id: primaryAccountId,
    has_dns_permission: hasDnsPermission,
    zones,
    existing_projects: existingProjects,
  };
}

async function listAccountProjects(rawToken, accountId) {
  const token = validateTokenFormat(rawToken);
  const pRes = await cfRequest('GET', `/accounts/${encodeURIComponent(accountId)}/pages/projects`, token);
  return (Array.isArray(pRes.result) ? pRes.result : [])
    .filter((p) => p && p.name)
    .map(summarizeProject);
}

async function ensureKvNamespace(token, accountId, title) {
  try {
    const res = await cfRequest('POST', `/accounts/${accountId}/storage/kv/namespaces`, token, {
      jsonBody: { title },
    });
    if (res.result && res.result.id) return String(res.result.id);
  } catch (err) {
    if (err instanceof AppError && (err.status === 401 || err.status === 403)) {
      throw new AppError('创建 Workers KV 失败：Token 缺少 Workers KV Storage: Edit 权限。', 403);
    }
    const listRes = await cfRequest('GET', `/accounts/${accountId}/storage/kv/namespaces?per_page=100`, token);
    for (const ns of Array.isArray(listRes.result) ? listRes.result : []) {
      if (ns && ns.title === title && ns.id) return String(ns.id);
    }
    throw err;
  }
  throw new AppError('创建 Workers KV 空间失败，未返回命名空间 ID。', 502);
}

async function kvPutJson(token, accountId, kvId, key, value) {
  await cfRequest(
    'PUT',
    `/accounts/${accountId}/storage/kv/namespaces/${kvId}/values/${encodeURIComponent(key)}`,
    token,
    {
      rawBody: JSON.stringify(value),
      contentType: 'text/plain; charset=utf-8',
    },
  );
}

async function kvGetJson(token, accountId, kvId, key) {
  try {
    const text = await cfRequest(
      'GET',
      `/accounts/${accountId}/storage/kv/namespaces/${kvId}/values/${encodeURIComponent(key)}`,
      token,
      { expectRawText: true },
    );
    const data = JSON.parse(text);
    return data && typeof data === 'object' ? data : null;
  } catch {
    return null;
  }
}

function normalizeBindHostname(rawDomain) {
  const host = normalizeHost(rawDomain);
  const parts = host.split('.');
  if (parts.length === 2) return `node.${host}`;
  if (parts.length === 3 && FREE_SECOND_LEVEL_SUFFIXES.has(parts.slice(-2).join('.'))) {
    return `node.${host}`;
  }
  return host;
}

async function bindCustomDomain({ token: rawToken, accountId, projectName, domain, kvId = null }) {
  const token = validateTokenFormat(rawToken);
  const hostname = normalizeBindHostname(domain);
  const pagesTarget = `${projectName}.pages.dev`;

  const zRes = await cfRequest('GET', '/zones?per_page=50', token);
  const zones = Array.isArray(zRes.result) ? zRes.result : [];
  let matchedZone = null;
  let bestLen = -1;
  for (const z of zones) {
    const zName = String(z.name || '').toLowerCase().replace(/\.+$/, '');
    if (!zName) continue;
    if (hostname === zName || hostname.endsWith('.' + zName)) {
      if (zName.length > bestLen) {
        bestLen = zName.length;
        matchedZone = z;
      }
    }
  }
  if (!matchedZone) {
    throw new AppError(
      `当前 Cloudflare 账号下未找到与 ${hostname} 匹配的托管域名（Zone）。请先将域名的 NS 托管进 Cloudflare，并确保 Token 具有 Zone:Read 和 DNS:Edit 权限。`,
      400,
    );
  }
  const zoneId = matchedZone.id;

  const recRes = await cfRequest('GET', `/zones/${zoneId}/dns_records?name=${encodeURIComponent(hostname)}`, token);
  const existingRecords = Array.isArray(recRes.result) ? recRes.result : [];
  const cnamePayload = { type: 'CNAME', name: hostname, content: pagesTarget, ttl: 1, proxied: true };
  if (existingRecords.length) {
    await cfRequest('PUT', `/zones/${zoneId}/dns_records/${existingRecords[0].id}`, token, { jsonBody: cnamePayload });
  } else {
    await cfRequest('POST', `/zones/${zoneId}/dns_records`, token, { jsonBody: cnamePayload });
  }

  let domainStatus = 'pending';
  try {
    const dRes = await cfRequest('POST', `/accounts/${accountId}/pages/projects/${projectName}/domains`, token, {
      jsonBody: { name: hostname },
    });
    domainStatus = String((dRes.result && dRes.result.status) || 'pending');
  } catch (err) {
    if (err instanceof AppError && err.code === 8000015) {
      domainStatus = 'active';
    } else {
      throw err;
    }
  }

  let targetKvId = kvId;
  if (!targetKvId) {
    try {
      const proj = (await cfRequest('GET', `/accounts/${accountId}/pages/projects/${projectName}`, token)).result || {};
      const kvBindings = ((proj.deployment_configs || {}).production || {}).kv_namespaces || {};
      targetKvId = (kvBindings.KV || {}).namespace_id || null;
    } catch {
      targetKvId = null;
    }
  }
  if (targetKvId) {
    const meta = (await kvGetJson(token, accountId, targetKvId, 'meta')) || {};
    meta.custom_domain = hostname;
    meta.updated_at = new Date().toISOString();
    try {
      await kvPutJson(token, accountId, targetKvId, 'meta', meta);
    } catch {}
  }

  return {
    ok: true,
    hostname,
    pages_target: pagesTarget,
    zone_name: matchedZone.name,
    status: domainStatus,
  };
}

function renderEdgetunnelWorker({ userUuid, proxyIp = '', outboundProxy = '', wsPath = '/', adminPassword = '', nodePrefix = 'CF节点' }) {
  return EDGETUNNEL_TEMPLATE
    .replaceAll('__YUNFAN_UUID__', jsEscape(userUuid))
    .replaceAll('__YUNFAN_PROXYIP__', jsEscape(proxyIp))
    .replaceAll('__YUNFAN_OUTBOUND_PROXY__', jsEscape(outboundProxy))
    .replaceAll('__YUNFAN_WS_PATH__', jsEscape(wsPath))
    .replaceAll('__YUNFAN_ADMIN_PASSWORD__', jsEscape(adminPassword))
    .replaceAll('__YUNFAN_NODE_PREFIX__', jsEscape(nodePrefix));
}

async function deployEdgetunnelPages(body) {
  const token = validateTokenFormat(body.token);
  const accountId = String(body.account_id || '').trim();
  if (!accountId) throw new AppError('缺少 Cloudflare Account ID。', 400);

  const projName = sanitizeProjectName(body.project_name);
  const finalUuid = body.uuid && String(body.uuid).trim() ? normalizeUuid(body.uuid) : crypto.randomUUID();
  const finalPwd = String(body.admin_password || '').trim() || generatePassword(12);
  const finalWsPath = normalizeWsPath(body.ws_path || '/');
  const finalProxyIp = String(body.proxy_ip || '').trim();
  const finalOutbound = String(body.outbound_proxy || '').trim();
  const finalPrefix = (String(body.node_prefix || 'CF节点').trim() || 'CF节点').slice(0, 32);

  // 1. Ensure KV namespace
  const kvId = await ensureKvNamespace(token, accountId, `${projName}-kv`);

  // 2. Write KV meta
  await kvPutJson(token, accountId, kvId, 'meta', {
    project_name: projName,
    uuid: finalUuid,
    admin_password: finalPwd,
    ws_path: finalWsPath,
    proxy_ip: finalProxyIp,
    outbound_proxy: finalOutbound,
    node_prefix: finalPrefix,
    custom_domain: '',
    endpoints: DEFAULT_ENDPOINTS,
    created_at: new Date().toISOString(),
  });

  // 3. Create or patch Pages project
  const prodConfig = {
    compatibility_date: '2024-09-23',
    env_vars: {
      UUID: { type: 'plain_text', value: finalUuid },
      ADMIN_PASSWORD: { type: 'secret_text', value: finalPwd },
      PROXYIP: { type: 'plain_text', value: finalProxyIp },
      OUTBOUND_PROXY: { type: 'secret_text', value: finalOutbound },
      WS_PATH: { type: 'plain_text', value: finalWsPath },
    },
    kv_namespaces: {
      KV: { namespace_id: kvId },
    },
  };
  let pagesSubdomain = `${projName}.pages.dev`;
  try {
    const projRes = await cfRequest('POST', `/accounts/${accountId}/pages/projects`, token, {
      jsonBody: {
        name: projName,
        production_branch: 'main',
        deployment_configs: { production: prodConfig, preview: prodConfig },
      },
    });
    pagesSubdomain = (projRes.result && projRes.result.subdomain) || pagesSubdomain;
  } catch (err) {
    if (err instanceof AppError && err.code === 8000007) {
      const patchRes = await cfRequest('PATCH', `/accounts/${accountId}/pages/projects/${projName}`, token, {
        jsonBody: { deployment_configs: { production: prodConfig, preview: prodConfig } },
      });
      pagesSubdomain = (patchRes.result && patchRes.result.subdomain) || pagesSubdomain;
    } else {
      throw err;
    }
  }

  // 4. Direct upload minimal placeholder asset + _worker.js
  const tokRes = await cfRequest('GET', `/accounts/${accountId}/pages/projects/${projName}/upload-token`, token);
  const uploadJwt = tokRes.result && tokRes.result.jwt;
  if (!uploadJwt) throw new AppError('未能获取 Cloudflare Pages Direct Upload 临时凭证。', 502);

  await cfRequest('POST', '/pages/assets/upload', uploadJwt, {
    jsonBody: [
      {
        key: ROBOTS_MD5,
        value: ROBOTS_B64,
        metadata: { contentType: 'text/plain; charset=utf-8' },
        base64: true,
      },
    ],
  });
  await cfRequest('POST', '/pages/assets/upsert-hashes', uploadJwt, {
    jsonBody: { hashes: [ROBOTS_MD5] },
  });

  const workerSrc = renderEdgetunnelWorker({
    userUuid: finalUuid,
    proxyIp: finalProxyIp,
    outboundProxy: finalOutbound,
    wsPath: finalWsPath,
    adminPassword: finalPwd,
    nodePrefix: finalPrefix,
  });
  const form = new FormData();
  form.append('manifest', JSON.stringify({ '/robots.txt': ROBOTS_MD5 }));
  form.append('branch', 'main');
  form.append('_worker.js', new Blob([workerSrc], { type: 'application/javascript' }), '_worker.js');

  const depRes = await cfRequest('POST', `/accounts/${accountId}/pages/projects/${projName}/deployments`, token, {
    formData: form,
  });
  const deploymentId = (depRes.result && depRes.result.id) || '';
  const deploymentUrl = (depRes.result && depRes.result.url) || `https://${pagesSubdomain}`;

  // 5. Optional custom domain
  let domainBindInfo = null;
  let activeHost = pagesSubdomain;
  if (body.custom_domain && String(body.custom_domain).trim()) {
    try {
      domainBindInfo = await bindCustomDomain({
        token,
        accountId,
        projectName: projName,
        domain: String(body.custom_domain).trim(),
        kvId,
      });
      activeHost = domainBindInfo.hostname;
    } catch (err) {
      domainBindInfo = {
        ok: false,
        error: err.message || '域名绑定失败',
        hostname: String(body.custom_domain).trim(),
      };
    }
  }

  return {
    ok: true,
    account_id: accountId,
    project_name: projName,
    kv_namespace_id: kvId,
    deployment_id: deploymentId,
    deployment_url: deploymentUrl,
    pages_host: pagesSubdomain,
    active_host: activeHost,
    custom_domain_result: domainBindInfo,
    uuid: finalUuid,
    admin_password: finalPwd,
    ws_path: finalWsPath,
    proxy_ip: finalProxyIp,
    outbound_proxy: finalOutbound,
    subscription: buildSubscriptionBundle(activeHost, finalUuid, finalWsPath, finalPrefix),
  };
}

async function updateKvMeta(body) {
  const token = validateTokenFormat(body.token);
  const accountId = String(body.account_id || '').trim();
  const projectName = String(body.project_name || '').trim();
  let kvId = body.kv_namespace_id || null;

  if (!kvId) {
    const proj = (await cfRequest('GET', `/accounts/${accountId}/pages/projects/${projectName}`, token)).result || {};
    const kvBindings = ((proj.deployment_configs || {}).production || {}).kv_namespaces || {};
    kvId = (kvBindings.KV || {}).namespace_id || null;
  }
  if (!kvId) throw new AppError('未找到该项目绑定的 Workers KV，无法热更新配置。', 400);

  const meta = (await kvGetJson(token, accountId, kvId, 'meta')) || { project_name: projectName };
  if ('proxy_ip' in body && body.proxy_ip !== null) meta.proxy_ip = String(body.proxy_ip).trim();
  if ('outbound_proxy' in body && body.outbound_proxy !== null) meta.outbound_proxy = String(body.outbound_proxy).trim();

  let endpoints = body.endpoints;
  if (typeof body.endpoints_text === 'string' && body.endpoints_text.trim()) {
    endpoints = parseEndpointsText(body.endpoints_text);
  }
  if (Array.isArray(endpoints) && endpoints.length) {
    meta.endpoints = endpoints
      .map((ep, idx) => ({
        host: String(ep.host || ep.server || '').trim(),
        port: Number(ep.port) || 443,
        label: String(ep.label || `优选-${String(idx + 1).padStart(2, '0')}`).trim(),
        region: String(ep.region || '实测优选').trim(),
      }))
      .filter((ep) => ep.host);
  }
  meta.updated_at = new Date().toISOString();
  await kvPutJson(token, accountId, kvId, 'meta', meta);

  const activeHost = meta.custom_domain || `${projectName}.pages.dev`;
  const subBundle = meta.uuid
    ? buildSubscriptionBundle(
        activeHost,
        String(meta.uuid),
        String(meta.ws_path || '/'),
        String(meta.node_prefix || 'CF节点'),
        Array.isArray(meta.endpoints) ? meta.endpoints : null,
      )
    : null;

  return {
    ok: true,
    kv_namespace_id: kvId,
    proxy_ip: meta.proxy_ip || '',
    outbound_proxy: meta.outbound_proxy || '',
    endpoints_count: Array.isArray(meta.endpoints) ? meta.endpoints.length : 0,
    subscription: subBundle,
  };
}

async function recoverPagesProject(body) {
  const token = validateTokenFormat(body.token);
  const accountId = String(body.account_id || '').trim();
  const projectName = String(body.project_name || '').trim();

  const proj = (await cfRequest('GET', `/accounts/${accountId}/pages/projects/${projectName}`, token)).result || {};
  const pagesHost = proj.subdomain || `${projectName}.pages.dev`;
  const prodCfg = (proj.deployment_configs && proj.deployment_configs.production) || {};
  const envVars = prodCfg.env_vars || {};
  const kvBindings = prodCfg.kv_namespaces || {};
  const kvId = (kvBindings.KV || {}).namespace_id || null;

  const meta = (kvId ? await kvGetJson(token, accountId, kvId, 'meta') : null) || {};
  const recoveredUuid = String(meta.uuid || (envVars.UUID && envVars.UUID.value) || '').trim();
  if (!recoveredUuid) {
    throw new AppError(`项目 ${projectName} 中未找到 EdgeTunnel 的 UUID 配置，可能不是本工具创建的节点项目。`, 400);
  }
  const recoveredPwd = String(meta.admin_password || '').trim();
  const recoveredWsPath = normalizeWsPath(meta.ws_path || (envVars.WS_PATH && envVars.WS_PATH.value) || '/');
  const recoveredProxyIp = String(meta.proxy_ip || (envVars.PROXYIP && envVars.PROXYIP.value) || '').trim();
  const recoveredOutbound = String(meta.outbound_proxy || '').trim();
  const recoveredPrefix = String(meta.node_prefix || 'CF节点').trim() || 'CF节点';
  const recoveredEndpoints = Array.isArray(meta.endpoints) ? meta.endpoints : null;

  let activeHost = pagesHost;
  try {
    const domRes = await cfRequest('GET', `/accounts/${accountId}/pages/projects/${projectName}/domains`, token);
    for (const d of Array.isArray(domRes.result) ? domRes.result : []) {
      if (d && d.name && d.status === 'active') {
        activeHost = String(d.name);
        break;
      }
    }
  } catch {
    if (meta.custom_domain) activeHost = String(meta.custom_domain);
  }

  return {
    ok: true,
    recovered: true,
    account_id: accountId,
    project_name: projectName,
    kv_namespace_id: kvId || '',
    pages_host: pagesHost,
    active_host: activeHost,
    uuid: recoveredUuid,
    admin_password: recoveredPwd,
    ws_path: recoveredWsPath,
    proxy_ip: recoveredProxyIp,
    outbound_proxy: recoveredOutbound,
    subscription: buildSubscriptionBundle(activeHost, recoveredUuid, recoveredWsPath, recoveredPrefix, recoveredEndpoints),
  };
}

async function checkDomainReadiness(body) {
  const host = normalizeHost(body.host);
  let cfDomainStatus = null;
  if (body.token && body.account_id && body.project_name && !host.endsWith('.pages.dev')) {
    try {
      const token = validateTokenFormat(body.token);
      const dRes = await cfRequest(
        'GET',
        `/accounts/${body.account_id}/pages/projects/${body.project_name}/domains/${encodeURIComponent(host)}`,
        token,
      );
      cfDomainStatus = (dRes.result && dRes.result.status) || null;
    } catch {
      cfDomainStatus = null;
    }
  }

  let httpCode = 0;
  let latencyMs = null;
  let probeError = null;
  const start = Date.now();
  try {
    const r = await fetch(`https://${host}/health`, {
      headers: { 'User-Agent': 'cf-node-launcher/1.2-web' },
      redirect: 'manual',
    });
    httpCode = r.status;
    latencyMs = Date.now() - start;
  } catch (err) {
    probeError = err && err.name ? err.name : 'FetchError';
  }

  const ready = (httpCode >= 200 && httpCode < 400) || cfDomainStatus === 'active';
  return {
    ok: true,
    host,
    ready,
    cf_domain_status: cfDomainStatus,
    http_code: httpCode,
    latency_ms: latencyMs,
    error: probeError,
  };
}

function matchesRegion(cc, region) {
  const reg = String(region || 'ALL').toUpperCase();
  if (reg === 'ALL') return true;
  const code = String(cc || '').toUpperCase();
  if (reg === 'EU') return EU_COUNTRIES.has(code);
  return code === reg;
}

async function fetchCachedProxyIps(regionInput) {
  const reg = REGION_LABELS[String(regionInput || 'ALL').toUpperCase()]
    ? String(regionInput || 'ALL').toUpperCase()
    : 'ALL';

  let resp;
  try {
    resp = await fetch(PROXYIP_FEED_URL, {
      headers: { 'User-Agent': 'cf-node-launcher/1.2-web' },
      cf: { cacheTtl: 180, cacheEverything: true },
    });
  } catch {
    throw new AppError('无法拉取定时家宽快照，请稍后重试。', 502);
  }
  if (!resp.ok) {
    throw new AppError(`实时家宽快照暂不可用（HTTP ${resp.status}），请稍后重试。`, 502);
  }
  const feed = await resp.json();
  const allRows = Array.isArray(feed.results) ? feed.results : [];
  const filtered = allRows.filter((r) => matchesRegion(r.country_code, reg));
  const cfVerifiedCount = filtered.filter((r) => r.cf_proxy_ok === true).length;
  const residentialCount = filtered.filter(
    (r) => r.cf_proxy_ok === true && (r.grade === 'RESIDENTIAL_STRONG' || r.grade === 'RESIDENTIAL_CANDIDATE'),
  ).length;

  return {
    ok: true,
    mode: 'auto_cached',
    region: reg,
    region_label: REGION_LABELS[reg],
    updated_at: feed.updated_at || '',
    updated_at_cst: feed.updated_at_cst || '',
    elapsed_sec: 0.2,
    sources: feed.sources || [],
    harvested_total: feed.harvested_total || allRows.length,
    total: filtered.length,
    reachable: filtered.filter((r) => r.reachable).length,
    cf_verified_count: cfVerifiedCount,
    residential_count: residentialCount,
    results: filtered,
  };
}

function verifySameOrigin(request, url) {
  const origin = request.headers.get('Origin');
  if (origin) {
    if (origin !== url.origin) {
      throw new AppError('仅允许从本站页面发起接口调用。', 403);
    }
    return;
  }
  const referer = request.headers.get('Referer');
  if (referer) {
    try {
      if (new URL(referer).origin === url.origin) return;
    } catch {}
  }
  throw new AppError('缺少合法来源头（Origin/Referer），请求已拒绝。', 403);
}

async function readJsonBody(request) {
  const len = Number(request.headers.get('Content-Length') || '0');
  if (len > MAX_JSON_BODY) throw new AppError('请求体超过大小限制。', 413);
  const text = await request.text();
  if (text.length > MAX_JSON_BODY) throw new AppError('请求体超过大小限制。', 413);
  if (!text.trim()) return {};
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    throw new AppError('请求体不是合法的 JSON 格式。', 400);
  }
  if (!data || typeof data !== 'object' || Array.isArray(data)) {
    throw new AppError('请求体必须为 JSON 对象。', 400);
  }
  return data;
}

async function handleApi(request, url) {
  const path = url.pathname;

  if (request.method === 'GET') {
    if (path === '/api/health') {
      return jsonResp(200, {
        ok: true,
        mode: 'online',
        app: '一键部署工具',
        version: '1.2.0-web',
        default_endpoints: DEFAULT_ENDPOINTS.length,
        repo_url: 'https://github.com/0xkaka/cf-node-launcher',
      });
    }
    if (path === '/api/sub') {
      try {
        const host = normalizeHost(url.searchParams.get('host') || '');
        const userUuid = normalizeUuid(url.searchParams.get('uuid') || '');
        const wsPath = normalizeWsPath(url.searchParams.get('path') || '/');
        const target = (url.searchParams.get('target') || 'clash').toLowerCase();
        const prefix = (url.searchParams.get('name') || 'CF节点').slice(0, 32) || 'CF节点';
        if (target === 'clash') {
          return textResp(200, buildClashYaml(host, userUuid, wsPath, prefix), 'text/yaml; charset=utf-8', 'cf-node-clash.yaml');
        }
        if (target === 'singbox' || target === 'sing-box') {
          return textResp(200, buildSingboxJson(host, userUuid, wsPath, prefix), 'application/json; charset=utf-8', 'cf-node-singbox.json');
        }
        return textResp(200, buildBase64Sub(host, userUuid, wsPath, prefix), 'text/plain; charset=utf-8', 'cf-node-base64.txt');
      } catch (err) {
        return jsonResp(err.status || 400, { ok: false, error: err.message });
      }
    }
    return jsonResp(404, { ok: false, error: '未知接口路径' });
  }

  if (request.method !== 'POST') {
    return jsonResp(405, { ok: false, error: '仅支持 GET / POST 请求' });
  }

  try {
    verifySameOrigin(request, url);
    const body = await readJsonBody(request);

    if (path === '/api/verify-token') {
      return jsonResp(200, await verifyTokenAndInspect(body.token));
    }
    if (path === '/api/list-projects') {
      const projects = await listAccountProjects(body.token, body.account_id);
      return jsonResp(200, { ok: true, projects });
    }
    if (path === '/api/deploy') {
      return jsonResp(200, await deployEdgetunnelPages(body));
    }
    if (path === '/api/update-kv-config') {
      return jsonResp(200, await updateKvMeta(body));
    }
    if (path === '/api/recover-pages') {
      return jsonResp(200, await recoverPagesProject(body));
    }
    if (path === '/api/bind-domain') {
      const bindRes = await bindCustomDomain({
        token: body.token,
        accountId: String(body.account_id || '').trim(),
        projectName: String(body.project_name || '').trim(),
        domain: String(body.domain || '').trim(),
        kvId: body.kv_namespace_id || null,
      });
      if (body.uuid) {
        bindRes.subscription = buildSubscriptionBundle(
          bindRes.hostname,
          String(body.uuid),
          String(body.ws_path || '/'),
          String(body.node_prefix || 'CF节点'),
        );
      }
      return jsonResp(200, bindRes);
    }
    if (path === '/api/check-domain') {
      return jsonResp(200, await checkDomainReadiness(body));
    }
    if (path === '/api/quick-sub') {
      const customEps = body.endpoints_text ? parseEndpointsText(body.endpoints_text) : null;
      const sub = buildSubscriptionBundle(
        body.host,
        body.uuid,
        body.ws_path || '/',
        body.node_prefix || 'CF节点',
        customEps && customEps.length ? customEps : null,
      );
      return jsonResp(200, { ok: true, subscription: sub });
    }
    if (path === '/api/auto-hunt-proxyips') {
      return jsonResp(200, await fetchCachedProxyIps(body.region));
    }
    if (path === '/api/screen-proxyips') {
      return jsonResp(400, {
        ok: false,
        error: '线上版为防端口扫描/SSRF 滥用已关闭自定义目标探测，请直接点上方「一键自动淘家宽」（每 30 分钟真探针更新），或下载 GitHub 本地版检测私有列表。',
      });
    }
    if (path === '/api/test-nodes') {
      return jsonResp(400, {
        ok: false,
        error: '线上版运行在 Cloudflare 边缘节点，无法替代测你本地宽带延迟；请直接复制订阅或下载 GitHub 本地版做本机 TLS 测速。',
      });
    }
    return jsonResp(404, { ok: false, error: '未知接口路径' });
  } catch (err) {
    if (err instanceof AppError) {
      return jsonResp(err.status, { ok: false, error: err.message, code: err.code });
    }
    return jsonResp(500, { ok: false, error: `边缘服务处理异常：${err && err.name ? err.name : 'Error'}` });
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname.startsWith('/api/')) {
      return handleApi(request, url);
    }
    const resp = await env.ASSETS.fetch(request);
    const headers = new Headers(resp.headers);
    headers.set('X-Content-Type-Options', 'nosniff');
    headers.set('X-Frame-Options', 'DENY');
    headers.set('Referrer-Policy', 'strict-origin-when-cross-origin');
    return new Response(resp.body, {
      status: resp.status,
      statusText: resp.statusText,
      headers,
    });
  },
};
