// 一键部署工具 (cf-node-launcher) — 极简流畅交互逻辑
(function () {
  'use strict';

  const CF_TOKEN_BASIC_URL =
    'https://dash.cloudflare.com/profile/api-tokens?permissionGroupKeys=' +
    encodeURIComponent(
      JSON.stringify([
        { key: 'account_settings', type: 'read' },
        { key: 'page', type: 'edit' },
        { key: 'workers_kv_storage', type: 'edit' },
      ]),
    ) +
    '&accountId=*&name=' +
    encodeURIComponent('一键部署工具-基础');

  const CF_TOKEN_FULL_URL =
    'https://dash.cloudflare.com/profile/api-tokens?permissionGroupKeys=' +
    encodeURIComponent(
      JSON.stringify([
        { key: 'account_settings', type: 'read' },
        { key: 'page', type: 'edit' },
        { key: 'workers_kv_storage', type: 'edit' },
        { key: 'zone', type: 'read' },
        { key: 'dns', type: 'edit' },
      ]),
    ) +
    '&accountId=*&zoneId=all&name=' +
    encodeURIComponent('一键部署工具-含域名');

  const HERO_COPY = {
    1: ['10 秒拥有自己的 Cloudflare 节点', '基于 EdgeTunnel · 零费用部署到你自己的 Cloudflare Pages，全程无需懂代码'],
    2: ['确认参数，一键完成部署', '自动建 KV、配环境变量并上传 EdgeTunnel 核心脚本'],
    3: ['节点已就绪，扫码或一键导入', '客户端导入后建议开启 12 小时自动更新订阅'],
  };

  const state = {
    step: 1,
    onlineMode: false,
    token: '',
    accounts: [],
    accountId: '',
    hasDnsPermission: false,
    zones: [],
    projects: [],
    deployment: null,
    fmt: 'clash',
    qrText: '',
    lastTestedSorted: [],
    screenerData: null,
    screenerRegion: 'ALL',
  };

  const $ = (id) => document.getElementById(id);

  function escapeHtml(str) {
    return String(str || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function showToast(msg) {
    const el = $('toast');
    el.textContent = msg;
    el.classList.remove('hidden');
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => el.classList.add('hidden'), 2200);
  }

  async function copyText(text, label) {
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
    } catch (_) {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
    }
    showToast(`已复制${label || ''}`);
  }

  function downloadFile(name, content, mime) {
    const blob = new Blob([content], { type: mime || 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
    showToast(`已下载 ${name}`);
  }

  async function apiPost(path, payload) {
    const res = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    let data = {};
    try {
      data = await res.json();
    } catch (_) {
      data = { ok: false, error: `服务端返回 HTTP ${res.status}` };
    }
    if (!res.ok || !data.ok) {
      throw new Error(data.error || `请求失败（HTTP ${res.status}）`);
    }
    return data;
  }

  function setStep(step) {
    state.step = step;
    $('step1View').classList.toggle('hidden', step !== 1);
    $('step2View').classList.toggle('hidden', step !== 2);
    $('step3View').classList.toggle('hidden', step !== 3);
    $('btnReset').classList.toggle('hidden', step === 1);

    const [h1, sub] = HERO_COPY[step];
    $('heroTitle').textContent = h1;
    $('heroSub').textContent = sub;

    [1, 2, 3].forEach((n) => {
      const el = $(`rail${n}`);
      el.classList.toggle('active', n === step);
      el.classList.toggle('done', n < step);
    });
    $('rail2').disabled = !state.token;
    $('rail3').disabled = !state.deployment;
    $('line12').classList.toggle('filled', step >= 2);
    $('line23').classList.toggle('filled', step >= 3);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function syncTokenLinks() {
    const full = $('chkIncludeDns').checked;
    $('cfTokenLink').href = full ? CF_TOKEN_FULL_URL : CF_TOKEN_BASIC_URL;
    $('cfDnsLink').href = CF_TOKEN_FULL_URL;
  }

  function renderProjects() {
    const box = $('recoverBox');
    const chips = $('recoverChips');
    chips.innerHTML = '';
    if (!state.projects || !state.projects.length) {
      box.classList.add('hidden');
      return;
    }
    box.classList.remove('hidden');
    for (const p of state.projects) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'chip';
      btn.innerHTML = `<span>${escapeHtml(p.name)}</span>${(p.is_managed || p.is_yunfan) ? '<span class="chip-tag">可恢复</span>' : ''}`;
      btn.addEventListener('click', () => recoverProject(p.name));
      chips.appendChild(btn);
    }
  }

  function renderFmtPreview() {
    if (!state.deployment) return;
    const sub = state.deployment.subscription;
    document.querySelectorAll('.seg-tab[data-fmt]').forEach((t) => {
      t.classList.toggle('active', t.getAttribute('data-fmt') === state.fmt);
    });
    const map = {
      clash: sub.clash_yaml,
      singbox: sub.singbox_json,
      base64: sub.base64_content,
      uuid: sub.uuid,
    };
    $('fmtPreview').textContent = map[state.fmt] || '';
    $('btnDownloadFmt').classList.toggle('hidden', state.fmt === 'uuid');
  }

  function renderNodes(nodes, latMap) {
    $('nodeCount').textContent = String(nodes.length);
    const list = $('nodeList');
    list.innerHTML = '';
    for (const n of nodes) {
      const r = latMap ? latMap.get(n.server) : null;
      let pill = '';
      if (r) {
        if (r.ok) {
          const cls = r.latency_ms <= 200 ? 'ms-good' : 'ms-mid';
          pill = `<span class="ms-pill ${cls}">${r.latency_ms} ms</span>`;
        } else {
          pill = `<span class="ms-pill ms-bad">超时</span>`;
        }
      }
      const row = document.createElement('div');
      row.className = 'node-row';
      row.innerHTML = `
        <div>
          <div style="font-weight:600;color:#f8fafc;">${escapeHtml(n.label)}</div>
          <div class="node-sub">${escapeHtml(n.server)}:${n.port}</div>
        </div>
        <div class="btn-row">
          ${pill}
          <button class="btn btn-ghost btn-sm" type="button" data-act="qr">扫码</button>
          <button class="btn btn-ghost btn-sm" type="button" data-act="copy">复制</button>
        </div>
      `;
      row.querySelector('[data-act="qr"]').addEventListener('click', () => openQr(n.label, n.uri));
      row.querySelector('[data-act="copy"]').addEventListener('click', () => copyText(n.uri, ` ${n.label}`));
      list.appendChild(row);
    }
  }

  function openQr(title, text) {
    state.qrText = text;
    $('qrTitle').textContent = title;
    try {
      $('qrPad').innerHTML = window.LauncherQR.toSvg(text, 220);
    } catch (err) {
      $('qrPad').textContent = err.message;
    }
    $('qrModal').classList.remove('hidden');
  }

  function showResult(dep) {
    state.deployment = dep;
    const sub = dep.subscription;
    $('resSubUrl').textContent = sub.universal_url;
    $('resHost').textContent = sub.host;
    $('resAdminLink').href = sub.admin_url;
    $('resPwdWrap').classList.toggle('hidden', !dep.admin_password);
    $('resAdminPwd').textContent = dep.admin_password || '';

    $('btnDeepClash').href = sub.deep_links.clash;
    $('btnDeepRocket').href = sub.deep_links.shadowrocket;
    $('btnDeepV2ray').href = sub.deep_links.v2rayng;

    try {
      $('inlineQrPad').innerHTML = window.LauncherQR.toSvg(sub.universal_url, 166);
    } catch (err) {
      $('inlineQrPad').textContent = err.message;
    }

    const hasKv = Boolean(dep.project_name && state.token);
    $('bindDomainDrawer').classList.toggle('hidden', !hasKv);
    $('outboundDrawer').classList.toggle('hidden', !hasKv);
    $('btnToggleCustomEps').classList.remove('hidden');
    $('btnApplyCustomEps').textContent = hasKv ? '热写入 KV 并刷新订阅' : '应用自定义入口并刷新订阅';
    $('customEpsHint').textContent = hasKv
      ? '直接更新 Workers KV，不会重新部署 Pages'
      : '免 Token 模式下将立即刷新本地 Clash / sing-box / Base64 与测速列表';
    $('btnSaveFastestKv').classList.add('hidden');
    $('customEpsBox').classList.add('hidden');
    $('kvProxyIpInput').value = dep.proxy_ip || '';
    $('kvOutboundProxyInput').value = dep.outbound_proxy || '';
    $('outboundMsg').classList.add('hidden');
    $('bindMsg').classList.add('hidden');
    $('testMsg').classList.add('hidden');
    state.lastTestedSorted = [];

    const rMsg = $('readyMsg');
    if (dep.custom_domain_result && dep.custom_domain_result.ok === false) {
      rMsg.className = 'msg msg-err';
      rMsg.textContent = `节点已部署到 ${dep.pages_host}，但自定义域名绑定失败：${dep.custom_domain_result.error}`;
      rMsg.classList.remove('hidden');
    } else if (dep.custom_domain_result && dep.custom_domain_result.ok) {
      rMsg.className = 'msg msg-ok';
      rMsg.textContent = `已自动建 CNAME 并绑定 ${dep.custom_domain_result.hostname}（状态：${dep.custom_domain_result.status}），SSL 约 1~3 分钟生效。`;
      rMsg.classList.remove('hidden');
    } else {
      rMsg.classList.add('hidden');
    }

    renderFmtPreview();
    renderNodes(sub.nodes, null);
    setStep(3);
  }

  // ---- Events ----
  $('chkIncludeDns').addEventListener('change', syncTokenLinks);
  $('rail1').addEventListener('click', () => setStep(1));
  $('rail2').addEventListener('click', () => state.token && setStep(2));
  $('rail3').addEventListener('click', () => state.deployment && setStep(3));
  $('btnBack1').addEventListener('click', () => setStep(1));
  $('btnReset').addEventListener('click', () => {
    state.deployment = null;
    setStep(1);
  });

  $('btnToggleEye').addEventListener('click', () => {
    const inp = $('cfTokenInput');
    const show = inp.type === 'password';
    inp.type = show ? 'text' : 'password';
    $('btnToggleEye').textContent = show ? '隐藏' : '显示';
  });

  // Verify token
  $('tokenForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const errEl = $('step1Err');
    errEl.classList.add('hidden');
    const token = $('cfTokenInput').value.trim();
    const btn = $('btnVerify');
    btn.disabled = true;
    btn.textContent = '校验中...';
    try {
      const data = await apiPost('/api/verify-token', { token });
      state.token = token;
      state.accounts = data.accounts || [];
      state.accountId = data.default_account_id;
      state.hasDnsPermission = Boolean(data.has_dns_permission);
      state.zones = data.zones || [];
      state.projects = data.existing_projects || [];

      const sel = $('accountSelect');
      sel.innerHTML = '';
      for (const a of state.accounts) {
        const opt = document.createElement('option');
        opt.value = a.id;
        opt.textContent = `${a.name} (${a.id.slice(0, 8)}...)`;
        sel.appendChild(opt);
      }
      $('accountRow').classList.toggle('hidden', state.accounts.length <= 1);

      const acctName = (state.accounts[0] && state.accounts[0].name) || state.accountId;
      $('step2Ok').textContent = `已连接 Cloudflare 账户「${acctName}」` +
        (state.hasDnsPermission ? ` · 已含域名 DNS 权限（${state.zones.length} 个托管域名）` : ' · 最小 3 项权限模式');

      const dInp = $('customDomainInput');
      if (state.hasDnsPermission) {
        dInp.disabled = false;
        $('dnsHint').textContent = state.zones.length
          ? `检测到托管域名：${state.zones.map((z) => z.name).slice(0, 4).join('、')}（填根域名会自动用 node.<域名>）`
          : '已具备 DNS 权限；若要绑域名，请先在 CF 添加站点。';
      } else {
        dInp.value = '';
        dInp.disabled = true;
        $('dnsHint').textContent = '当前为最小 3 项权限，默认使用 *.pages.dev 免费域名；部署完可随时补绑自有域名。';
      }

      renderProjects();
      setStep(2);
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove('hidden');
    } finally {
      btn.disabled = false;
      btn.textContent = '验证并下一步 →';
    }
  });

  $('accountSelect').addEventListener('change', async (e) => {
    state.accountId = e.target.value;
    try {
      const r = await apiPost('/api/list-projects', { token: state.token, account_id: state.accountId });
      state.projects = r.projects || [];
      renderProjects();
    } catch (_) {}
  });

  async function recoverProject(name) {
    const errEl = $('step2Err');
    errEl.classList.add('hidden');
    showToast(`正在恢复 ${name}...`);
    try {
      const data = await apiPost('/api/recover-pages', {
        token: state.token,
        account_id: state.accountId,
        project_name: name,
      });
      showResult(data);
      showToast(`已恢复项目 ${name}`);
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove('hidden');
    }
  }

  $('deployForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const errEl = $('step2Err');
    errEl.classList.add('hidden');
    const btn = $('btnDeploy');
    btn.disabled = true;
    btn.textContent = '正在创建 KV 并上传 EdgeTunnel...';
    try {
      const data = await apiPost('/api/deploy', {
        token: state.token,
        account_id: state.accountId,
        project_name: $('projectNameInput').value.trim() || null,
        admin_password: $('adminPasswordInput').value.trim() || null,
        uuid: $('customUuidInput').value.trim() || null,
        proxy_ip: $('proxyIpInput').value.trim(),
        outbound_proxy: $('outboundProxyInput').value.trim(),
        ws_path: $('wsPathInput').value.trim() || '/',
        node_prefix: $('nodePrefixInput').value.trim() || 'CF节点',
        custom_domain: $('customDomainInput').value.trim() || null,
      });
      showResult(data);
      showToast('部署成功！');
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove('hidden');
    } finally {
      btn.disabled = false;
      btn.textContent = '🚀 一键部署 EdgeTunnel（约 5~10 秒）';
    }
  });

  // Step 3 actions
  document.querySelectorAll('[data-copy]').forEach((b) => {
    b.addEventListener('click', () => {
      const el = $(b.getAttribute('data-copy'));
      if (el) copyText(el.textContent.trim(), '');
    });
  });

  document.querySelectorAll('.seg-tab[data-fmt]').forEach((t) => {
    t.addEventListener('click', () => {
      state.fmt = t.getAttribute('data-fmt');
      renderFmtPreview();
    });
  });

  $('btnCopyFmt').addEventListener('click', () => copyText($('fmtPreview').textContent, '配置内容'));
  $('btnDownloadFmt').addEventListener('click', () => {
    if (!state.deployment) return;
    const sub = state.deployment.subscription;
    if (state.fmt === 'clash') downloadFile('cf-node-clash.yaml', sub.clash_yaml, 'text/yaml');
    else if (state.fmt === 'singbox') downloadFile('cf-node-singbox.json', sub.singbox_json, 'application/json');
    else if (state.fmt === 'base64') downloadFile('cf-node-base64.txt', sub.base64_content, 'text/plain');
  });

  $('btnCheckReady').addEventListener('click', async () => {
    if (!state.deployment) return;
    const box = $('readyMsg');
    box.className = 'msg msg-info';
    box.textContent = `正在检测 https://${state.deployment.subscription.host}/health ...`;
    box.classList.remove('hidden');
    try {
      const res = await apiPost('/api/check-domain', {
        host: state.deployment.subscription.host,
        token: state.token || null,
        account_id: state.deployment.account_id || null,
        project_name: state.deployment.project_name || null,
      });
      if (res.ready) {
        box.className = 'msg msg-ok';
        box.textContent = `节点已连通：HTTP ${res.http_code || 200}${res.latency_ms != null ? `（${res.latency_ms} ms）` : ''}`;
      } else {
        box.className = 'msg msg-err';
        box.textContent = `暂未连通（HTTP ${res.http_code || 0}${res.error ? ` / ${res.error}` : ''}），刚部署或刚绑域名请等 30~90 秒再测。`;
      }
    } catch (err) {
      box.className = 'msg msg-err';
      box.textContent = err.message;
    }
  });

  $('btnTestNodes').addEventListener('click', async () => {
    if (!state.deployment) return;
    const btn = $('btnTestNodes');
    const msg = $('testMsg');
    btn.disabled = true;
    btn.textContent = '测速中...';
    msg.className = 'msg msg-info';
    msg.textContent = '正在本机并发测速（约 3~5 秒）...';
    msg.classList.remove('hidden');
    try {
      const res = await apiPost('/api/test-nodes', {
        host: state.deployment.subscription.host,
        nodes: state.deployment.subscription.nodes,
      });
      const map = new Map(res.results.map((r) => [r.server, r]));
      const sorted = [...state.deployment.subscription.nodes].sort((a, b) => {
        const ra = map.get(a.server);
        const rb = map.get(b.server);
        return (ra && ra.ok ? ra.latency_ms : 999999) - (rb && rb.ok ? rb.latency_ms : 999999);
      });
      state.lastTestedSorted = sorted.filter((n) => {
        const r = map.get(n.server);
        return r && r.ok && n.server !== state.deployment.subscription.host;
      });
      if (state.deployment.project_name && state.lastTestedSorted.length > 0) {
        $('btnSaveFastestKv').classList.remove('hidden');
      }
      renderNodes(sorted, map);
      msg.className = res.reachable > 0 ? 'msg msg-ok' : 'msg msg-err';
      msg.textContent = `测速完成：${res.reachable}/${res.tested} 可达，已按延迟由快到慢排序。`;
    } catch (err) {
      msg.className = 'msg msg-err';
      msg.textContent = err.message;
    } finally {
      btn.disabled = false;
      btn.textContent = '⚡ 本机测速';
    }
  });

  $('btnCopyAllNodes').addEventListener('click', () => {
    if (!state.deployment) return;
    copyText(state.deployment.subscription.nodes.map((n) => n.uri).join('\n'), '全部 VLESS 链接');
  });

  // Save fastest 16 tested endpoints to KV (zero redeploy)
  $('btnSaveFastestKv').addEventListener('click', async () => {
    if (!state.deployment || !state.deployment.project_name || !state.lastTestedSorted.length) return;
    const btn = $('btnSaveFastestKv');
    const msg = $('testMsg');
    btn.disabled = true;
    btn.textContent = '写入 KV 中...';
    try {
      const top16 = state.lastTestedSorted.slice(0, 16).map((n, i) => ({
        host: n.server,
        port: n.port || 443,
        label: `实测最快-${String(i + 1).padStart(2, '0')}`,
        region: n.region || '实测优选',
      }));
      const res = await apiPost('/api/update-kv-config', {
        token: state.token,
        account_id: state.deployment.account_id || state.accountId,
        project_name: state.deployment.project_name,
        kv_namespace_id: state.deployment.kv_namespace_id || null,
        endpoints: top16,
      });
      if (res.subscription) {
        state.deployment.subscription = res.subscription;
        renderFmtPreview();
        renderNodes(res.subscription.nodes, null);
      }
      msg.className = 'msg msg-ok';
      msg.textContent = `已将最快的 ${res.endpoints_count} 个入口热写入 Workers KV（未重新部署 Pages），客户端刷新订阅即可生效！`;
      msg.classList.remove('hidden');
      showToast('已热写入 KV');
    } catch (err) {
      msg.className = 'msg msg-err';
      msg.textContent = err.message;
      msg.classList.remove('hidden');
    } finally {
      btn.disabled = false;
      btn.textContent = '写入最快 16 个到 KV';
    }
  });

  // Custom endpoints editor -> hot write KV
  $('btnToggleCustomEps').addEventListener('click', () => {
    $('customEpsBox').classList.toggle('hidden');
  });
  $('btnApplyCustomEps').addEventListener('click', async () => {
    if (!state.deployment || !state.deployment.subscription) return;
    const txt = $('customEpsInput').value.trim();
    const msg = $('testMsg');
    if (!txt) {
      msg.className = 'msg msg-err';
      msg.textContent = '请先粘贴至少一条自定义优选入口';
      msg.classList.remove('hidden');
      return;
    }
    const btn = $('btnApplyCustomEps');
    btn.disabled = true;
    const hasKv = Boolean(state.deployment.project_name && state.token);
    try {
      let res;
      if (hasKv) {
        res = await apiPost('/api/update-kv-config', {
          token: state.token,
          account_id: state.deployment.account_id || state.accountId,
          project_name: state.deployment.project_name,
          kv_namespace_id: state.deployment.kv_namespace_id || null,
          endpoints_text: txt,
        });
      } else {
        const sub = state.deployment.subscription;
        res = await apiPost('/api/quick-sub', {
          host: sub.host,
          uuid: sub.uuid,
          ws_path: sub.ws_path || '/',
          node_prefix: 'CF节点',
          endpoints_text: txt,
        });
      }
      if (res.subscription) {
        state.deployment.subscription = res.subscription;
        renderFmtPreview();
        renderNodes(res.subscription.nodes, null);
      }
      $('customEpsBox').classList.add('hidden');
      const count = res.endpoints_count || (res.subscription ? Math.max(res.subscription.nodes.length - 1, 0) : 0);
      msg.className = 'msg msg-ok';
      msg.textContent = hasKv
        ? `已将 ${count} 个自定义优选入口热写入 KV，客户端更新订阅后生效。`
        : `已应用 ${count} 个自定义优选入口，下方测速列表与所有导出配置已同步更新。`;
      msg.classList.remove('hidden');
      showToast(hasKv ? '自定义入口已热写入 KV' : '本地自定义入口已刷新');
    } catch (err) {
      msg.className = 'msg msg-err';
      msg.textContent = err.message;
      msg.classList.remove('hidden');
    } finally {
      btn.disabled = false;
    }
  });

  // Step 3: Hot-update ProxyIP / SOCKS5 outbound in KV
  $('outboundForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!state.deployment || !state.deployment.project_name) return;
    const msg = $('outboundMsg');
    msg.classList.add('hidden');
    const btn = $('btnSaveOutboundKv');
    btn.disabled = true;
    btn.textContent = '写入 KV 中...';
    try {
      const res = await apiPost('/api/update-kv-config', {
        token: state.token,
        account_id: state.deployment.account_id || state.accountId,
        project_name: state.deployment.project_name,
        kv_namespace_id: state.deployment.kv_namespace_id || null,
        proxy_ip: $('kvProxyIpInput').value.trim(),
        outbound_proxy: $('kvOutboundProxyInput').value.trim(),
      });
      state.deployment.proxy_ip = res.proxy_ip;
      state.deployment.outbound_proxy = res.outbound_proxy;
      msg.className = 'msg msg-ok';
      msg.textContent = '落地出口已热写入 Workers KV，立即生效（未触发 Pages 重新部署）。';
      msg.classList.remove('hidden');
      showToast('落地配置已热更新');
    } catch (err) {
      msg.className = 'msg msg-err';
      msg.textContent = err.message;
      msg.classList.remove('hidden');
    } finally {
      btn.disabled = false;
      btn.textContent = '热写入 KV 立即生效';
    }
  });

  // Residential ProxyIP Screener Modal (Auto-Hunt + Manual)
  function openScreenerModal() {
    $('screenerMsg').classList.add('hidden');
    $('screenerModal').classList.remove('hidden');
    if (state.onlineMode && !state.screenerData) {
      $('btnAutoHunt').click();
    }
  }
  $('btnOpenScreener').addEventListener('click', openScreenerModal);
  $('btnOpenScreenerFromStep2').addEventListener('click', openScreenerModal);
  $('btnOpenScreenerFromStep3').addEventListener('click', openScreenerModal);
  $('btnCloseScreener').addEventListener('click', () => $('screenerModal').classList.add('hidden'));
  $('screenerModal').addEventListener('click', (e) => {
    if (e.target === $('screenerModal')) $('screenerModal').classList.add('hidden');
  });

  document.querySelectorAll('#regionPills .region-pill').forEach((pill) => {
    pill.addEventListener('click', () => {
      state.screenerRegion = pill.getAttribute('data-region') || 'ALL';
      document.querySelectorAll('#regionPills .region-pill').forEach((p) => {
        p.classList.toggle('active', p === pill);
      });
      if (state.onlineMode && !$('btnAutoHunt').disabled) {
        $('btnAutoHunt').click();
      }
    });
  });

  function renderScreenerResults() {
    const box = $('screenerResults');
    box.innerHTML = '';
    if (!state.screenerData) return;
    const refSrc = state.onlineMode ? 'cf_launcher_web' : 'cf_launcher';
    const onlyRes = $('chkOnlyRes').checked;
    const onlyValid = $('chkOnlyValid').checked;
    const list = state.screenerData.results.filter((r) => {
      if (onlyValid && (r.grade === 'UNREACHABLE' || r.grade === 'NOT_CF_PROXY' || r.cf_proxy_ok === false)) {
        return false;
      }
      if (onlyRes && r.grade !== 'RESIDENTIAL_STRONG' && r.grade !== 'RESIDENTIAL_CANDIDATE') {
        return false;
      }
      return true;
    });
    if (!list.length) {
      box.innerHTML = `<div style="text-align:center;padding:20px;color:var(--muted);font-size:13px;">当前过滤条件下没有匹配结果，可取消勾选「只看家宽候选」查看可用机房兜底或切换地区重试。<div style="margin-top:8px;">想给全网配独享稳定家宽？查看 <a href="https://vpsding.com/vs/isp-vps-vs-proxy/?from=${refSrc}&amp;kw=screener_empty" target="_blank" rel="noopener noreferrer">静态家宽代理 vs 双 ISP VPS 实测对比 ↗</a></div></div>`;
      return;
    }
    const canHotWrite = Boolean(state.deployment && state.deployment.project_name && state.token);
    for (const r of list) {
      const badgeCls =
        r.grade === 'RESIDENTIAL_STRONG' || r.grade === 'RESIDENTIAL_CANDIDATE'
          ? 'grade-res'
          : r.grade === 'MOBILE' || r.grade === 'UNKNOWN' || (r.grade === 'DATACENTER' && r.cf_proxy_ok === true)
            ? 'grade-warn'
            : 'grade-bad';
      const detail = r.reachable
        ? `${r.country_code || '??'}${r.city ? '·' + r.city : ''} · ${r.isp || '未知运营商'}${r.latency_ms != null ? ` · ${r.latency_ms}ms` : ''}`
        : `连接失败（${r.conn_error || '超时'}）`;
      const extraNote = r.cf_proxy_ok === false && r.conn_error ? ` · ${r.conn_error}` : '';
      const coloHtml = r.cf_colo ? `<span class="colo-badge">CF·${escapeHtml(r.cf_colo)}</span>` : '';
      const verifyIp = r.trace_ip || r.ip || '';
      const verifyBtnHtml =
        r.reachable && verifyIp
          ? `<a class="btn btn-verify btn-sm" href="https://vpsding.com/ip/?ip=${encodeURIComponent(verifyIp)}&amp;from=${refSrc}&amp;kw=screener_row" target="_blank" rel="noopener noreferrer" title="用 VPS叮 32源风控库核验该真实出口 IP 的纯净度与黑名单">🛡️ 32源验纯</a>`
          : '';
      const row = document.createElement('div');
      row.className = 'screen-row';
      row.innerHTML = `
        <div class="screen-meta">
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            <strong style="font-family:ui-monospace,SFMono-Regular,Menlo,monospace;color:#f8fafc;">${escapeHtml(r.raw)}</strong>
            <span class="grade-badge ${badgeCls}">${escapeHtml(r.grade_label)}</span>
            ${coloHtml}
          </div>
          <div class="node-sub">${escapeHtml(detail)}${escapeHtml(extraNote)}${r.reverse_dns ? ` · PTR: ${escapeHtml(r.reverse_dns)}` : ''}</div>
        </div>
        <div class="btn-row">
          ${verifyBtnHtml}
          <button class="btn btn-ghost btn-sm" type="button" data-act="copy">复制</button>
          <button class="btn btn-soft btn-sm" type="button" data-act="use">${canHotWrite ? '热写 KV' : '填入部署'}</button>
        </div>
      `;
      row.querySelector('[data-act="copy"]').addEventListener('click', () => copyText(r.raw, ' ProxyIP'));
      row.querySelector('[data-act="use"]').addEventListener('click', async () => {
        if (canHotWrite) {
          try {
            await apiPost('/api/update-kv-config', {
              token: state.token,
              account_id: state.deployment.account_id || state.accountId,
              project_name: state.deployment.project_name,
              kv_namespace_id: state.deployment.kv_namespace_id || null,
              proxy_ip: r.raw,
            });
            state.deployment.proxy_ip = r.raw;
            $('kvProxyIpInput').value = r.raw;
            $('screenerModal').classList.add('hidden');
            showToast(`已将 ${r.raw} 热写入 KV`);
          } catch (err) {
            showToast(`写入失败：${err.message}`);
          }
        } else {
          $('proxyIpInput').value = r.raw;
          $('screenerModal').classList.add('hidden');
          showToast(`已填入部署 ProxyIP：${r.raw}`);
        }
      });
      box.appendChild(row);
    }
  }

  $('chkOnlyRes').addEventListener('change', renderScreenerResults);
  $('chkOnlyValid').addEventListener('change', renderScreenerResults);

  $('btnAutoHunt').addEventListener('click', async () => {
    const msg = $('screenerMsg');
    const btn = $('btnAutoHunt');
    btn.disabled = true;
    btn.textContent = '自动淘家宽中...';
    msg.className = 'msg msg-info';
    msg.textContent = '正在拉取公开 ProxyIP 池 → 批量剔除机房段 → 实测 Cloudflare TLS 反代与家宽成色（约 6~15 秒）...';
    msg.classList.remove('hidden');
    $('screenerResults').innerHTML = '';
    try {
      const res = await apiPost('/api/auto-hunt-proxyips', {
        region: state.screenerRegion,
        custom_feed_url: $('customFeedUrl').value.trim(),
      });
      state.screenerData = res;
      msg.className = res.residential_count > 0 ? 'msg msg-ok' : 'msg msg-info';
      msg.textContent = res.updated_at_cst
        ? `实时家宽池已加载（更新于 ${res.updated_at_cst} · ${res.region_label}）：拉取 ${res.harvested_total} 个候选 → 真 CF 反代可用 ${res.cf_verified_count} 个，其中实测家宽 ${res.residential_count} 个。`
        : `自动淘池完成（${res.elapsed_sec}s · ${res.region_label}）：拉取 ${res.harvested_total} 个候选 → 精测 ${res.total} 个 → 真 CF 反代可用 ${res.cf_verified_count} 个，其中实测家宽 ${res.residential_count} 个。`;
      renderScreenerResults();
    } catch (err) {
      msg.className = 'msg msg-err';
      msg.textContent = err.message;
    } finally {
      btn.disabled = false;
      btn.textContent = '🔍 一键自动淘家宽';
    }
  });

  $('screenerForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const msg = $('screenerMsg');
    const txt = $('screenerInput').value.trim();
    if (!txt) {
      msg.className = 'msg msg-err';
      msg.textContent = '请先粘贴至少一条候选 ProxyIP，或直接点上方「一键自动淘家宽」。';
      msg.classList.remove('hidden');
      return;
    }
    const btn = $('btnRunScreener');
    btn.disabled = true;
    btn.textContent = '并发筛查中...';
    msg.className = 'msg msg-info';
    msg.textContent = '正在执行真 Cloudflare TLS 反代探测 + 双库归属与 PTR 反向解析...';
    msg.classList.remove('hidden');
    try {
      const res = await apiPost('/api/screen-proxyips', {
        candidates_text: txt,
      });
      state.screenerData = res;
      msg.className = res.residential_count > 0 ? 'msg msg-ok' : 'msg msg-info';
      msg.textContent = `手动筛查完成：共 ${res.total} 条，真 CF 反代可用 ${res.cf_verified_count} 条，其中家宽候选 ${res.residential_count} 条。`;
      renderScreenerResults();
    } catch (err) {
      msg.className = 'msg msg-err';
      msg.textContent = err.message;
    } finally {
      btn.disabled = false;
      btn.textContent = '检测我粘贴的列表';
    }
  });

  $('bindForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!state.deployment || !state.deployment.project_name) return;
    const msg = $('bindMsg');
    msg.classList.add('hidden');
    const btn = $('btnBindDomain');
    btn.disabled = true;
    btn.textContent = '绑定中...';
    try {
      const res = await apiPost('/api/bind-domain', {
        token: $('bindTokenInput').value.trim() || state.token,
        account_id: state.deployment.account_id || state.accountId,
        project_name: state.deployment.project_name,
        kv_namespace_id: state.deployment.kv_namespace_id || null,
        domain: $('bindDomainInput').value.trim(),
        uuid: state.deployment.subscription.uuid,
        ws_path: state.deployment.subscription.ws_path,
      });
      if (res.subscription) {
        state.deployment.subscription = res.subscription;
        state.deployment.active_host = res.hostname;
        state.deployment.custom_domain_result = res;
        showResult(state.deployment);
      }
      msg.className = 'msg msg-ok';
      msg.textContent = `已绑定 ${res.hostname}（CNAME → ${res.pages_target}），订阅链接已切换。`;
      msg.classList.remove('hidden');
    } catch (err) {
      msg.className = 'msg msg-err';
      msg.textContent = err.message;
      msg.classList.remove('hidden');
    } finally {
      btn.disabled = false;
      btn.textContent = '立即绑定域名';
    }
  });

  // Quick-sub modal
  $('btnOpenQuickSub').addEventListener('click', () => {
    $('quickErr').classList.add('hidden');
    $('quickModal').classList.remove('hidden');
  });
  $('btnCloseQuick').addEventListener('click', () => $('quickModal').classList.add('hidden'));
  $('quickModal').addEventListener('click', (e) => {
    if (e.target === $('quickModal')) $('quickModal').classList.add('hidden');
  });

  $('quickForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const errEl = $('quickErr');
    errEl.classList.add('hidden');
    const btn = $('btnQuickSubmit');
    btn.disabled = true;
    try {
      const data = await apiPost('/api/quick-sub', {
        host: $('qsHost').value.trim(),
        uuid: $('qsUuid').value.trim(),
        ws_path: $('qsPath').value.trim() || '/',
        node_prefix: $('qsPrefix').value.trim() || 'CF节点',
      });
      $('quickModal').classList.add('hidden');
      showResult({ project_name: '', pages_host: '', admin_password: '', subscription: data.subscription });
      showToast('订阅与二维码已生成');
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove('hidden');
    } finally {
      btn.disabled = false;
    }
  });

  // QR modal
  $('btnCloseQr').addEventListener('click', () => $('qrModal').classList.add('hidden'));
  $('qrModal').addEventListener('click', (e) => {
    if (e.target === $('qrModal')) $('qrModal').classList.add('hidden');
  });
  $('btnCopyQr').addEventListener('click', () => copyText(state.qrText, '节点链接'));

  function initOnlineGate() {
    const modal = $('onlineGateModal');
    if (!modal) return;
    const GATE_UNLOCK_KEY = 'cf_edge_kit_gate_unlocked_v1';
    const GATE_PROG_KEY = 'cf_edge_kit_gate_prog_v1';

    let unlocked = false;
    try {
      unlocked = localStorage.getItem(GATE_UNLOCK_KEY) === '1';
    } catch (_) {}
    if (unlocked) return;

    let followDone = false;
    let shareDone = false;
    try {
      const saved = JSON.parse(sessionStorage.getItem(GATE_PROG_KEY) || '{}');
      followDone = !!saved.follow;
      shareDone = !!saved.share;
    } catch (_) {}

    const card1 = $('gateStep1Card');
    const card2 = $('gateStep2Card');
    const btnFollow = $('btnGateFollow');
    const btnShare = $('btnGateShare');
    const btnEnter = $('btnGateEnter');
    const hint = $('gateHint');

    function saveProg() {
      try {
        sessionStorage.setItem(GATE_PROG_KEY, JSON.stringify({ follow: followDone, share: shareDone }));
      } catch (_) {}
    }

    function renderGateState() {
      if (card1) card1.classList.toggle('done', followDone);
      if (btnFollow) {
        btnFollow.classList.toggle('done', followDone);
        btnFollow.textContent = followDone ? '✓ 已关注 @0xjackkk' : '前往关注 @0xjackkk ↗';
      }
      if (card2) card2.classList.toggle('done', shareDone);
      if (btnShare) {
        btnShare.classList.toggle('done', shareDone);
        btnShare.textContent = shareDone ? '✓ 已分享到 X' : '一键分享到 X ↗';
      }
      const n = (followDone ? 1 : 0) + (shareDone ? 1 : 0);
      if (btnEnter) {
        btnEnter.classList.toggle('ready', n === 2);
        if (n === 2) {
          btnEnter.textContent = '验证通过，立即进入主界面 →';
          if (hint) hint.classList.add('hidden');
        } else if (n === 1) {
          btnEnter.textContent = '已完成 1/2，完成剩余一步即可解锁 →';
        } else {
          btnEnter.textContent = '完成上方两步即可进入主界面（0/2） →';
        }
      }
    }

    if (btnFollow) {
      btnFollow.addEventListener('click', () => {
        followDone = true;
        saveProg();
        renderGateState();
      });
    }
    if (btnShare) {
      btnShare.addEventListener('click', () => {
        shareDone = true;
        saveProg();
        renderGateState();
      });
    }
    if (btnEnter) {
      btnEnter.addEventListener('click', () => {
        if (followDone && shareDone) {
          try {
            localStorage.setItem(GATE_UNLOCK_KEY, '1');
          } catch (_) {}
          modal.classList.add('hidden');
          showToast('感谢支持，已解锁免费线上体验版');
          return;
        }
        if (hint) {
          const missing = [];
          if (!followDone) missing.push('「前往关注 @0xjackkk」');
          if (!shareDone) missing.push('「一键分享到 X」');
          hint.textContent = `请先点击上方${missing.join('和')}，完成后切回点击即可进入。`;
          hint.classList.remove('hidden');
        }
      });
    }

    renderGateState();
    modal.classList.remove('hidden');
  }

  function applyOnlineModeUI() {
    state.onlineMode = true;
    const tag = $('brandTag');
    if (tag) tag.textContent = '边缘无状态转发 · 不存凭据';
    const note = $('step1PrivacyNote');
    if (note) {
      note.innerHTML =
        '默认仅申请最小 3 项账户权限（Pages + KV + 读取账户），经无状态边缘函数直接转发至 Cloudflare 官方接口，绝不落盘、不记日志；更在意隐私也可使用 <a href="https://github.com/0xkaka/cf-node-launcher" target="_blank" rel="noopener noreferrer">GitHub 本机版 ↗</a>。';
    }
    const foot = $('footerMainLine');
    if (foot) {
      foot.innerHTML =
        '一键部署工具 · 无状态边缘转发，不保存授权码 · <a href="https://github.com/0xkaka/cf-node-launcher" target="_blank" rel="noopener noreferrer">开源源码 / 本机版 ↗</a> · 用完可随时在 <a href="https://dash.cloudflare.com/profile/api-tokens" target="_blank" rel="noopener noreferrer">Cloudflare 令牌页</a> 吊销';
    }
    const sDesc = $('screenerDesc');
    if (sDesc) {
      sDesc.textContent =
        '由 GitHub Actions 定时真探针自动实测更新（经 Cloudflare TLS 反代 + 双库复核），零等待秒出结果，不经过你本机 IP 探测；公开池适合日常浏览，登录 Claude / 银行请用独享家宽。';
    }
    const manual = $('screenerManualDrawer');
    if (manual) manual.classList.add('hidden');
    document.querySelectorAll('a[href*="vpsding.com"]').forEach((a) => {
      a.href = a.href.replace('from=cf_launcher', 'from=cf_launcher_web');
    });
    initOnlineGate();
  }

  fetch('/api/health')
    .then((r) => (r.ok ? r.json() : null))
    .then((d) => {
      if (d && d.mode === 'online') applyOnlineModeUI();
    })
    .catch(() => {});

  syncTokenLinks();
})();
