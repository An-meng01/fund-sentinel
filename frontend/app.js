(function () {
  'use strict';

  const boot = window.__BOOT__ || { live: false };
  const IS_LIVE = !!boot.live;

  const $ = (s) => document.querySelector(s);
  const $$ = (s) => Array.from(document.querySelectorAll(s));
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  const CAT_COLORS = { bond: '#4b63e0', a_core: '#2c8ac9', a_satellite: '#b85f36', overseas: '#8464d8', gold: '#c99a2e' };
  const RULE_STYLE = {
    valuation_dca: { c: '#2f4bd8', bg: 'rgba(47,75,216,.09)' },
    grid: { c: '#0f8a83', bg: 'rgba(15,138,131,.10)' },
    active_review: { c: '#9c6d16', bg: 'rgba(156,109,22,.10)' },
    take_profit: { c: '#cf3a2b', bg: 'rgba(207,58,43,.09)' },
    rebalance: { c: '#0f8a83', bg: 'rgba(15,138,131,.10)' },
    position_cap: { c: '#6d55c8', bg: 'rgba(109,85,200,.10)' }
  };
  const RULE_SHORT = { valuation_dca: '定投', grid: '网格', active_review: '主动复核', take_profit: '止盈', rebalance: '再平衡', position_cap: '上限' };

  const state = {
    data: null,
    holdingsQuery: '',
    platformFilter: 'all',
    holdingTypeFilter: 'all',
    sort: { key: 'market_value', dir: -1 },
    radarFilter: 'all',
    stratTypeFilter: 'all',
    stratActionFilter: 'all',
    pageScroll: {},
    anaPeriod: '3y',
    anaHover: null,
    anaGeom: null,
    backupBusy: false,
    fundCode: null,
    fundReturn: 'holdings',
    fundReturnScroll: 0,
    fundReturnFromApp: false,
    fundNavReq: 0,
    fundNavLoading: null,
    nav: { code: null, days: 250, series: [], hover: null, geom: null, reqId: 0 },
    taskRunning: false
  };

  const FUND_RETURN_KEY = 'fs.fundReturn';

  /* ============ 顶部多页导航（hash 路由，含基金详情 #/fund/<code>） ============ */
  const PAGE_META = {
    overview: { title: '今日看板', doc: '总览' },
    analysis: { title: '组合分析', doc: '分析' },
    holdings: { title: '持仓明细', doc: '持仓' },
    strategy: { title: '策略与信号', doc: '策略' },
    trade: { title: '交易台账', doc: '交易' },
    dca: { title: '定投计划', doc: '定投' },
    fund: { title: '基金详情', doc: '基金详情' }
  };
  let activePage = 'overview';

  function allowedPage(name) {
    if (!PAGE_META[name]) return 'overview';
    if (!IS_LIVE && (name === 'trade' || name === 'dca')) return 'overview';
    return name;
  }

  function routeFromHash() {
    const raw = String(location.hash || '').replace(/^#\/?/, '').split(/[?&]/)[0];
    const m = /^fund\/(.+)$/.exec(raw);
    if (m) {
      try {
        const code = decodeURIComponent(m[1]).trim();
        if (code) return { page: 'fund', code };
      } catch (e) { /* 非法编码按首页处理 */ }
    }
    return { page: allowedPage(raw), code: null };
  }

  function canonicalHash(route) {
    if (route.page === 'fund' && route.code) return '#/fund/' + encodeURIComponent(route.code);
    return '#/' + allowedPage(route.page);
  }

  function fundReturnPage() {
    const back = state.fundReturn || 'holdings';
    return back === 'fund' ? 'holdings' : back;
  }

  function saveFundReturn(page, scrollY, code) {
    try {
      sessionStorage.setItem(FUND_RETURN_KEY, JSON.stringify({
        page,
        scrollY: Math.max(0, Number(scrollY) || 0),
        code: code || null
      }));
    } catch (e) { /* sessionStorage 不可用时只在本页内保留 */ }
  }

  function loadFundReturn(code) {
    try {
      const raw = sessionStorage.getItem(FUND_RETURN_KEY);
      if (!raw) return null;
      const ctx = JSON.parse(raw);
      if (!ctx || !ctx.page || ctx.page === 'fund' || allowedPage(ctx.page) !== ctx.page) return null;
      if (code && ctx.code && String(ctx.code) !== String(code)) return null;
      return { page: ctx.page, scrollY: Math.max(0, Number(ctx.scrollY) || 0) };
    } catch (e) {
      return null;
    }
  }

  function activatePage(name, opts) {
    const options = opts || {};
    activePage = allowedPage(name);
    document.body.dataset.page = activePage;
    const tabTarget = activePage === 'fund' ? fundReturnPage() : activePage;
    $$('.pagetab').forEach((tab) => {
      const on = tab.dataset.page === tabTarget;
      tab.classList.toggle('active', on);
      if (on) tab.setAttribute('aria-current', 'page'); else tab.removeAttribute('aria-current');
      tab.tabIndex = on ? 0 : -1;
    });
    const meta = PAGE_META[activePage];
    if ($('#pageHeading')) $('#pageHeading').textContent = meta.title;
    if (options.updateTitle !== false) document.title = '基金哨兵 · ' + meta.doc;
    if (activePage === 'overview' && state.data) requestAnimationFrame(drawNav);
    if (activePage === 'analysis' && state.data) requestAnimationFrame(() => { drawAnalysisCurve(); });
    if (options.scroll && window.scrollY > 0) window.scrollTo({ top: 0, behavior: 'auto' });
  }

  function goPage(name) {
    const next = allowedPage(name);
    if (next === activePage) {
      if (window.scrollY > 0) window.scrollTo({ top: 0, behavior: 'auto' });
      if (next === 'overview') drawNav();
      if (next === 'analysis') drawAnalysisCurve();
      return;
    }
    location.hash = '#/' + next;
  }

  function openFund(code) {
    if (!code) return;
    if (activePage !== 'fund') {
      const y = Math.max(0, Number(window.scrollY) || 0);
      state.fundReturn = activePage;
      state.fundReturnScroll = y;
      state.fundReturnFromApp = true;
      state.pageScroll[activePage] = y;
      saveFundReturn(activePage, y, code);
    }
    const target = '#/fund/' + encodeURIComponent(code);
    if (location.hash === target) {
      if (state.data) renderFundDetail(state.data);
      if (window.scrollY > 0) window.scrollTo({ top: 0, behavior: 'auto' });
    } else {
      location.hash = target;
    }
  }

  function handleRouteChange(route, opts) {
    const options = opts || {};
    const next = route.page === 'fund' ? 'fund' : allowedPage(route.page);
    const prev = activePage;
    if (next === 'fund' && !route.code) {
      history.replaceState(null, '', '#/holdings');
      state.fundCode = null;
      activatePage('holdings', opts);
      return;
    }
    if (next === 'fund' && prev !== 'fund' && !options.initial) {
      let y = state.pageScroll[prev];
      if (y == null || !isFinite(Number(y))) y = window.scrollY;
      y = Math.max(0, Number(y) || 0);
      state.fundReturn = prev;
      state.fundReturnScroll = y;
      state.fundReturnFromApp = true;
      state.pageScroll[prev] = y;
      saveFundReturn(prev, y, route.code);
    }
    const restoreY = next !== 'fund' && prev === 'fund' && next === fundReturnPage() && !options.initial
      ? Math.max(0, Number(state.fundReturnScroll) || 0)
      : null;
    state.fundCode = next === 'fund' ? route.code : null;
    activatePage(next, { ...options, scroll: !!options.scroll && restoreY == null });
    if (next === 'fund') {
      if (state.data) renderFundDetail(state.data);
      else showFundLoading(route.code);
    } else if (restoreY != null) {
      const targetPage = next;
      requestAnimationFrame(() => {
        if (activePage !== targetPage) return;
        window.scrollTo({ top: restoreY, behavior: 'auto' });
      });
    }
  }

  function initPageRouting() {
    try { history.scrollRestoration = 'manual'; } catch (e) { /* 忽略旧浏览器 */ }
    const initial = routeFromHash();
    if (initial.page === 'fund') {
      const saved = loadFundReturn(initial.code);
      if (saved) {
        state.fundReturn = saved.page;
        state.fundReturnScroll = saved.scrollY;
        state.fundReturnFromApp = false;
      }
    }
    const canonical = canonicalHash(initial);
    if (location.hash !== canonical) history.replaceState(null, '', canonical);
    handleRouteChange(initial, { initial: true });
    window.addEventListener('hashchange', () => {
      const route = routeFromHash();
      const canonicalNext = canonicalHash(route);
      if (location.hash !== canonicalNext) history.replaceState(null, '', canonicalNext);
      handleRouteChange(route, { scroll: true });
    });
  }

  /* ============ 格式化 ============ */
  const fmtMoney = (v, signed) => {
    if (v == null || isNaN(v)) return '—';
    const s = Math.abs(v).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    if (signed) return (v > 0 ? '+' : v < 0 ? '−' : '') + s;
    return (v < 0 ? '−' : '') + s;
  };
  const fmtPct = (v, signed) => {
    if (v == null || isNaN(v)) return '—';
    const p = (v * 100).toFixed(2);
    if (signed) return (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(parseFloat(p)).toFixed(2) + '%';
    return p + '%';
  };
  const clsUpDown = (v) => (v > 0 ? 'up' : v < 0 ? 'down' : '');
  const FUND_TYPE_LABELS = { bond: '债基', index: '指数基金', active: '主动基金', gold: '黄金/商品' };
  const fundTypeLabel = (obj) => {
    if (!obj) return '';
    const base = obj.fund_type_label || FUND_TYPE_LABELS[obj.fund_type] || '';
    return base + (obj.fund_subtype_label ? ` · ${obj.fund_subtype_label}` : '');
  };
  const pctColor = (p, low, high) => (p < low ? 'var(--down)' : p >= high ? 'var(--up)' : 'var(--gold)');
  const pctChipCls = (p, low, high) => (p < low ? 'low' : p >= high ? 'high' : 'mid');
  const fmtShares = (v) => {
    if (v == null || isNaN(v)) return '—';
    return Number(v).toLocaleString('zh-CN', { minimumFractionDigits: 0, maximumFractionDigits: 4 });
  };
  const todayStr = () => {
    const d = new Date();
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  };

  /* ============ 主题 ============ */
  function applyTheme(t) {
    document.documentElement.setAttribute('data-theme', t);
    try { localStorage.setItem('fs-theme', t); } catch (e) {}
    drawNav();
    if (activePage === 'analysis' && state.data) drawAnalysisCurve();
  }
  function initTheme() {
    let t = 'light';
    try { t = localStorage.getItem('fs-theme') || (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'); } catch (e) {}
    try { const q = new URLSearchParams(location.search).get('theme'); if (q === 'light' || q === 'dark') t = q; } catch (e) {}
    applyTheme(t);
    $('#themeBtn').addEventListener('click', () => {
      const cur = document.documentElement.getAttribute('data-theme');
      applyTheme(cur === 'dark' ? 'light' : 'dark');
    });
  }

  /* ============ 渲染：KPI ============ */
  function renderKpis(d) {
    const t = d.total;
    const ruleCounts = {};
    d.signals.forEach((s) => { ruleCounts[s.rule_id] = (ruleCounts[s.rule_id] || 0) + 1; });
    const sigSub = d.signals.length
      ? Object.keys(ruleCounts).map((k) => `${RULE_SHORT[k] || k} ${ruleCounts[k]}`).join(' · ')
      : '今日无触发信号';
    const lowCount = d.radar.filter((r) => r.pe_pct < d.thresholds.low).length;
    const platSub = (d.platforms || []).map((p) => `${p.label} ${p.count} 只`).join(' · ');
    const pnlCls = clsUpDown(t.pnl);
    const hero = `
      <div class="kpi kpi-hero">
        <div class="kpi-head"><span class="k-label">总市值（元）</span><span class="k-meta">净值日 ${esc(d.dates.nav || '—')}</span></div>
        <div class="hero-num">${fmtMoney(t.value)}<small>元</small></div>
        <div class="hero-pnl">
          <span class="${pnlCls}">${fmtMoney(t.pnl, true)} 元</span>
          <span class="k-chip ${pnlCls}">${fmtPct(t.ret, true)}</span>
          <span class="k-sub">浮动盈亏</span>
        </div>
        <div class="hero-meta">持仓 ${t.count} 只${platSub ? ' · ' + esc(platSub) : ''}</div>
      </div>`;
    const tiles = [
      { label: '持仓成本', value: fmtMoney(t.cost), unit: '元', sub: '移动加权成本 · 含在途' },
      { label: '今日信号', value: String(t.signal_count), unit: '条', sub: sigSub },
      { label: '低估指数', value: String(lowCount), unit: '个', sub: `PE 分位 < ${(d.thresholds.low * 100).toFixed(0)}% · 共 ${d.radar.length} 个指数` }
    ];
    $('#kpis').innerHTML = hero + tiles.map((k) => `
      <div class="kpi">
        <div class="k-label">${esc(k.label)}</div>
        <div class="k-value">${k.value}<small>${esc(k.unit)}</small></div>
        <div class="k-sub">${esc(k.sub)}</div>
      </div>`).join('');
  }

  /* ============ 渲染：资产配置 ============ */
  function renderAllocation(d) {
    const cats = d.categories;
    const total = d.total.value || 1;
    const r = 56, c = 2 * Math.PI * r;
    let off = 0;
    const segs = cats.filter((x) => x.weight > 0).map((x) => {
      const len = Math.max(0.004, x.weight) * c;
      const seg = `<circle cx="70" cy="70" r="${r}" fill="none" stroke="${CAT_COLORS[x.key] || '#888'}" stroke-width="17" stroke-dasharray="${len.toFixed(2)} ${(c - len).toFixed(2)}" stroke-dashoffset="${(-off).toFixed(2)}" transform="rotate(-90 70 70)"></circle>`;
      off += len;
      return seg;
    }).join('');
    $('#donut').innerHTML = `<svg viewBox="0 0 140 140" role="img" aria-label="资产配置环形图">
      <circle cx="70" cy="70" r="${r}" fill="none" stroke="var(--card-2)" stroke-width="17"></circle>${segs}
    </svg>`;
    $('#donutVal').textContent = fmtMoney(d.total.value);

    const maxScale = Math.max(0.01, ...cats.map((x) => Math.max(x.weight, x.target || 0))) * 1.12;
    $('#allocRows').innerHTML = cats.map((x) => {
      const color = CAT_COLORS[x.key] || '#888';
      const wPct = Math.min(100, (x.weight / maxScale) * 100);
      const tPct = x.target != null ? Math.min(100, (x.target / maxScale) * 100) : null;
      const stCls = x.status === '超配' ? 'over' : x.status === '低配' ? 'under' : 'ok';
      const devTxt = x.deviation == null ? '' : fmtPct(x.deviation, true);
      return `<div class="alloc-row">
        <div class="alloc-name"><i style="background:${color}"></i>${esc(x.label)}</div>
        <div class="alloc-bar-wrap" title="当前 ${(x.weight * 100).toFixed(1)}% / 目标 ${x.target != null ? (x.target * 100).toFixed(0) + '%' : '未设'}">
          <div class="alloc-track"><div class="alloc-fill" style="width:${wPct.toFixed(2)}%;background:${color}"></div></div>
          ${tPct != null ? `<div class="alloc-target-mark" style="left:${tPct.toFixed(2)}%"></div>` : ''}
        </div>
        <div class="alloc-vals">
          <span class="w">${(x.weight * 100).toFixed(1)}%</span><span class="t">/ ${x.target != null ? (x.target * 100).toFixed(0) + '%' : '—'}</span>
          <span class="chip ${stCls}">${esc(x.status)}${devTxt ? ' ' + devTxt : ''}</span>
          <span class="amount">${fmtMoney(x.value)} 元</span>
        </div>
      </div>`;
    }).join('');
  }

  /* ============ 渲染：今日信号 ============ */
  function renderSignals(d) {
    const list = d.signals;
    $('#signalSub').textContent = list.length ? `${d.dates.report} · 共 ${list.length} 条规则提示` : `${d.dates.report} · 无触发`;
    if (!list.length) {
      $('#signalList').innerHTML = `<div class="empty"><b>今日没有触发任何规则</b>没有信号也是信息：说明当前价格/估值不在你预设的动作区间，按原计划执行即可。</div>`;
      return;
    }
    $('#signalList').innerHTML = list.map((s) => {
      const st = RULE_STYLE[s.rule_id] || { c: 'var(--accent)', bg: 'var(--accent-soft)' };
      return `<div class="signal" style="--rule-color:${st.c};--rule-soft:${st.bg}">
        <div class="s-bar"></div>
        <div>
          <div class="s-top">
            <span class="badge">${esc(s.rule_name)}</span>
            <span class="s-obj">${esc(s.object)}</span>
            <span class="s-act">${esc(s.action_label)}</span>
          </div>
          <div class="s-msg">${esc(s.message)}</div>
        </div>
      </div>`;
    }).join('');
  }

  /* ============ 渲染：持仓明细 ============ */
  function renderPlatformChips(d) {
    const plats = d.platforms || [];
    if (plats.length <= 1) { $('#platformFilters').innerHTML = ''; return; }
    const all = [`<button class="fbtn ${state.platformFilter === 'all' ? 'on' : ''}" data-platform="all">全部 ${d.positions.length}</button>`];
    plats.forEach((p) => {
      all.push(`<button class="fbtn ${state.platformFilter === p.key ? 'on' : ''}" data-platform="${esc(p.key)}">${esc(p.label)} ${p.count}</button>`);
    });
    $('#platformFilters').innerHTML = all.join('');
  }

  function renderHoldings(d) {
    const q = state.holdingsQuery.trim().toLowerCase();
    const pf = state.platformFilter;
    const tf = state.holdingTypeFilter;
    const rows = d.positions.filter((p) =>
      (pf === 'all' || p.platform === pf)
      && (tf === 'all' || p.fund_type === tf)
      && (!q || p.name.toLowerCase().includes(q) || p.code.includes(q))
    );
    const key = state.sort.key, dir = state.sort.dir;
    rows.sort((a, b) => {
      const av = a[key] == null ? -Infinity : a[key];
      const bv = b[key] == null ? -Infinity : b[key];
      return av === bv ? 0 : (av - bv) * dir;
    });
    $('#holdingsBody').innerHTML = rows.map((p) => {
      const color = CAT_COLORS[p.category] || '#888';
      const w = p.weight != null ? p.weight * 100 : 0;
      const platCls = p.platform === 'tiantian' ? 'tiantian' : '';
      const transit = p.in_transit > 0 ? `<span class="transit">在途 ${fmtMoney(p.in_transit)}</span>` : '';
      return `<tr class="clickable-row" data-fund-code="${esc(p.code)}">
        <td><div class="fund-cell"><a class="fund-link" href="#/fund/${encodeURIComponent(p.code)}" title="查看基金详情"><span class="fname">${esc(p.name)}</span><span class="link-arrow">›</span></a><span class="fcode">${esc(p.code)}<em class="plat-tag ${platCls}">${esc(p.platform_label || '')}</em>${p.index_proxy ? ' · 代理指数' : ''}${transit}</span></div></td>
        <td><span class="cat-tag"><span class="cat-dot" style="background:${color}"></span>${esc(p.label)}</span>${p.fund_type_label ? `<small class="ft-label">${esc(fundTypeLabel(p))}</small>` : ''}</td>
        <td class="nav-cell num">${p.unit != null ? p.unit.toFixed(4) : '—'}<small>${esc(p.nav_date || '—')}</small></td>
        <td class="num ${clsUpDown(p.daily_pct)}">${p.daily_pct != null ? fmtPct(p.daily_pct, true) : '—'}</td>
        <td class="num">${fmtMoney(p.market_value)}</td>
        <td class="num muted">${fmtMoney(p.cost)}</td>
        <td class="num ${clsUpDown(p.pnl)}">${fmtMoney(p.pnl, true)}</td>
        <td class="num ${clsUpDown(p.ret)}">${fmtPct(p.ret, true)}</td>
        <td class="num">${(w).toFixed(2)}%<span class="weight-bar"><i style="width:${Math.min(100, w * 4).toFixed(1)}%"></i></span></td>
      </tr>`;
    }).join('') || `<tr><td colspan="9"><div class="empty">没有匹配的基金</div></td></tr>`;
    const pfLabel = pf !== 'all' ? ((d.platforms.find((p) => p.key === pf) || {}).label || pf) + ' · ' : '';
    const tfLabel = tf !== 'all' ? (FUND_TYPE_LABELS[tf] || tf) + ' · ' : '';
    $('#holdingsCount').textContent = `${pfLabel}${tfLabel}显示 ${rows.length} / ${d.positions.length} 只 · 按${{ market_value: '市值', pnl: '盈亏', ret: '收益率', weight: '占比' }[key]}${dir === -1 ? '降序' : '升序'}`;
    $$('.holdings th.sortable').forEach((th) => {
      const arrow = th.querySelector('.arrow');
      arrow.textContent = th.dataset.sort === key ? (dir === -1 ? '▼' : '▲') : '';
    });
  }

  /* ============ 渲染：估值定投 ============ */
  function renderDca(d) {
    const low = d.thresholds.low, high = d.thresholds.high;
    $('#dcaList').innerHTML = d.dca.map((x) => {
      const has = x.pe_pct != null;
      const color = has ? pctColor(x.pe_pct, low, high) : 'var(--ink-3)';
      const multCls = x.mult >= 1.2 ? 'hi' : (x.mult != null && x.mult < 1 ? 'low' : '');
      return `<div class="dca-row">
        <div class="dca-main">
          <div class="n">${esc(x.index_name)}<code>${esc(x.index)}</code>${x.proxy ? '<span class="chip proxy">代理</span>' : ''}</div>
          <div class="f" title="${esc(x.fund_name)}">${esc(x.fund_name)}</div>
          <div class="pbar"><i style="width:${has ? Math.max(2, Math.min(100, x.pe_pct * 100)).toFixed(1) : 0}%;background:${color}"></i>
            <span class="zone" style="left:${low * 100}%"></span><span class="zone" style="left:${high * 100}%"></span></div>
        </div>
        <div class="pct-txt" style="color:${color}">${has ? (x.pe_pct * 100).toFixed(1) + '%' : '—'}</div>
        <div class="mult ${multCls}" title="${esc(x.label)}">${x.mult != null ? x.mult + 'x' : '—'}</div>
      </div>`;
    }).join('') || `<div class="empty">未配置估值定投绑定</div>`;
  }

  /* ============ 渲染：低位指数雷达 ============ */
  function renderRadar(d) {
    const low = d.thresholds.low, high = d.thresholds.high;
    let list = d.radar.slice();
    if (state.radarFilter === 'tracked') list = list.filter((r) => r.is_tracked);
    const lowTotal = d.radar.filter((r) => r.pe_pct < low).length;
    $('#radarSub').textContent = state.radarFilter === 'tracked'
      ? `持仓相关 ${list.length} 个`
      : `共 ${d.radar.length} 个指数 · 低估 ${lowTotal} 个`;
    const shown = list.slice(0, state.radarFilter === 'tracked' ? list.length : 14);
    if (!shown.length) { $('#radarList').innerHTML = `<div class="empty">没有符合条件的指数</div>`; return; }
    $('#radarList').innerHTML = shown.map((r, i) => {
      const color = pctColor(r.pe_pct, low, high);
      const chip = pctChipCls(r.pe_pct, low, high);
      const tip = `PE ${r.pe ?? '—'} · PB ${r.pb ?? '—'} · PB分位 ${r.pb_pct != null ? (r.pb_pct * 100).toFixed(1) + '%' : '—'} · 股息率 ${r.dividend_yield != null ? (r.dividend_yield * 100).toFixed(2) + '%' : '—'}`;
      return `<div class="radar-row" title="${esc(tip)}">
        <div class="rk">${i + 1}</div>
        <div class="nm"><span>${esc(r.name)}</span>${r.is_tracked ? '<span class="star">★</span>' : ''}<code>${esc(r.index_code)}</code></div>
        <div class="bar"><i style="width:${Math.max(3, Math.min(100, (r.pe_pct / Math.max(0.01, low)) * 100)).toFixed(1)}%;background:${color}"></i></div>
        <div class="pv" style="color:${color}">${(r.pe_pct * 100).toFixed(1)}%</div>
        <div class="et chip ${chip}">${esc(r.eva_label)}</div>
      </div>`;
    }).join('');
    if (list.length > shown.length) {
      $('#radarList').insertAdjacentHTML('beforeend', `<div class="table-foot" style="justify-content:center">还有 ${list.length - shown.length} 个，点击「仅持仓相关」或查看完整报告</div>`);
    }
  }

  /* ============ 今日操作 / 交易台账 ============ */
  const TXN_FIELD_TEXT = {
    buy: {
      amountLabel: '实付金额（元）*', sharesLabel: '确认份额', priceLabel: '确认净值',
      amountPh: '实付金额（含费，必填）', sharesPh: '留空：早于今天按净值自动确认', pricePh: '选填（用于估算份额）'
    },
    confirm: {
      amountLabel: '确认在途金额（元）*', sharesLabel: '到账份额', priceLabel: '确认净值',
      amountPh: '本次确认的在途金额', sharesPh: '与净值至少填一项', pricePh: '与份额至少填一项'
    },
    sell: {
      amountLabel: '到手金额（元）', sharesLabel: '卖出份额 *', priceLabel: '确认净值',
      amountPh: '实际到手金额（可选）', sharesPh: '必填，不超过可用份额', pricePh: '卖出不需要填写'
    },
    dividend: {
      amountLabel: '分红金额（元）*', sharesLabel: '份额', priceLabel: '确认净值',
      amountPh: '现金分红金额（必填）', sharesPh: '现金分红无需填写', pricePh: '现金分红无需填写'
    },
    reinvest: {
      amountLabel: '再投金额（元）', sharesLabel: '再投份额 *', priceLabel: '确认净值',
      amountPh: '可选（与净值配合估算）', sharesPh: '必填，或填金额 + 净值', pricePh: '可选（用于估算份额）'
    }
  };
  const BUSY_SPIN = '<span class="spin" style="width:13px;height:13px;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;display:inline-block;animation:spin .7s linear infinite"></span>';

  function confirmableInTransit(code) {
    const pos = ((state.data && state.data.positions) || []).find((p) => p.code === code);
    const pending = pos && pos.in_transit != null ? Number(pos.in_transit) : 0;
    // 自动确认的昨日买入在持仓里已不计在途，但仍可被「在途确认」按实际到账份额覆盖（后端按原始流水校验）。
    const auto = ((state.data && state.data.transactions) || [])
      .filter((t) => t.code === code && t.kind === 'buy' && t.auto_confirmed)
      .reduce((sum, t) => sum + Number(t.amount || 0), 0);
    return pending + auto;
  }

  function updateTxnHint() {
    if (!IS_LIVE) return;
    const codeEl = $('#txnCode');
    const kindEl = $('#txnKind');
    if (!codeEl || !kindEl) return;
    const kind = kindEl.value;
    const pos = ((state.data && state.data.positions) || []).find((p) => p.code === codeEl.value);
    const avail = pos && pos.shares != null ? Number(pos.shares) : 0;
    const transit = pos && pos.in_transit != null ? Number(pos.in_transit) : 0;
    const confirmable = confirmableInTransit(codeEl.value);
    const copy = TXN_FIELD_TEXT[kind] || TXN_FIELD_TEXT.buy;
    $('#txnAmountLabel').textContent = copy.amountLabel;
    $('#txnSharesLabel').textContent = copy.sharesLabel;
    $('#txnPriceLabel').textContent = copy.priceLabel;
    $('#txnAmount').placeholder = copy.amountPh;
    $('#txnShares').placeholder = copy.sharesPh;
    $('#txnPrice').placeholder = copy.pricePh;
    const sharesEl = $('#txnShares');
    const priceEl = $('#txnPrice');
    sharesEl.disabled = kind === 'dividend';
    priceEl.disabled = kind === 'sell' || kind === 'dividend';
    const feeWrap = $('#txnFeeWrap');
    if (feeWrap) feeWrap.hidden = kind !== 'buy';
    const hint = $('#txnHint');
    if (kind === 'buy') {
      hint.innerHTML = `当前持有 <b>${avail.toFixed(4)}</b> 份${transit > 0 ? `，在途 <b>${fmtMoney(transit)}</b> 元` : ''}。金额 = 实付（含费）；留空份额：今天买入记在途，日期早于今天且当日/下一交易日净值已更新时按净值自动确认；申购费率如 0.15 表示 0.15%，留空为 0，按外扣法计算份额；交易日期按申请日填（15:00 后下单记下一交易日）。`;
    } else if (kind === 'confirm') {
      const autoNote = confirmable > transit + 0.01 ? `（含可覆盖的自动确认买入 <b>${fmtMoney(confirmable - transit)}</b> 元）` : '';
      hint.innerHTML = `可确认在途 <b>${fmtMoney(confirmable)}</b> 元${autoNote}。金额 = 本次确认对应的买入金额；到账份额与确认净值至少填一项。手动确认会覆盖对应买入的自动确认，不会重复计份额。`;
    } else if (kind === 'sell') {
      hint.innerHTML = `当前可用 <b>${avail.toFixed(4)}</b> 份${transit > 0 ? `（另有在途 <b>${fmtMoney(transit)}</b> 元，确认后才可卖）` : ''}。份额必填；金额填实际到手（可选），按移动加权平均成本计算已实现盈亏。`;
    } else if (kind === 'dividend') {
      hint.innerHTML = '现金分红金额必填；份额与净值无需填写。分红会冲减持仓成本（成本可为负）。';
    } else if (kind === 'reinvest') {
      hint.innerHTML = '红利再投份额必填；或填写再投金额 + 确认净值估算份额。红利再投只增加份额，不改变持仓成本。';
    }
  }

  function renderTxnFunds(d) {
    const sel = $('#txnCode');
    if (!sel) return;
    const prev = sel.value;
    const positions = d.positions || [];
    const html = positions.map((p) => `<option value="${esc(p.code)}">${esc(p.name)}（${esc(p.code)}${p.platform_label ? ' · ' + esc(p.platform_label) : ''}）</option>`).join('');
    if (sel.dataset.sig !== html) {
      sel.innerHTML = html;
      sel.dataset.sig = html;
    }
    if (prev && positions.some((p) => p.code === prev)) sel.value = prev;
    else if (positions[0]) sel.value = positions[0].code;
  }

  function renderTransactions(list) {
    const body = $('#txnListBody');
    if (!body) return;
    $('#txnCount').textContent = list.length ? `最近 ${list.length} 笔` : '暂无记录';
    if (!list.length) {
      body.innerHTML = `<tr><td colspan="8"><div class="empty"><b>还没有操作记录</b>记录第一笔真实交易后，这里会自动重算持仓、规则信号、日报与看板。</div></td></tr>`;
      return;
    }
    body.innerHTML = list.map((t) => {
      const platCls = t.platform === 'tiantian' ? 'tiantian' : '';
      const kindCls = ['buy', 'sell', 'confirm', 'dividend', 'reinvest'].includes(t.kind) ? t.kind : '';
      const amt = t.amount > 0 ? fmtMoney(t.amount) : '<span class="muted">—</span>';
      const sh = t.auto_confirmed
        ? `<div class="txn-shares">${fmtShares(t.shares)}<small>按 ${esc(t.confirm_nav_date)} 净值 ${Number(t.confirm_nav).toFixed(4)}</small></div>`
        : (t.shares > 0 ? fmtShares(t.shares) : '<span class="muted">—</span>');
      const pnl = t.realized_pnl == null ? '<span class="muted">—</span>' : `<span class="${clsUpDown(t.realized_pnl)}">${fmtMoney(t.realized_pnl, true)}</span>`;
      const note = t.note ? esc(t.note) : '<span class="muted">—</span>';
      const feeTitle = t.kind === 'buy' && t.fee > 0 ? ` title="已含申购费 ${fmtMoney(t.fee)} 元（费率 ${(Number(t.fee_rate) * 100).toFixed(2)}%）"` : '';
      return `<tr>
        <td class="num">${esc(t.date)}</td>
        <td><div class="fund-cell"><a class="fund-link" href="#/fund/${encodeURIComponent(t.code)}" title="查看基金详情"><span class="fname">${esc(t.name)}</span><span class="link-arrow">›</span></a><span class="fcode">${esc(t.code)}${t.platform_label ? `<em class="plat-tag ${platCls}">${esc(t.platform_label)}</em>` : ''}</span></div></td>
        <td><span class="txn-chip ${kindCls}">${esc(t.kind_label)}</span>${t.pending ? '<span class="txn-chip pending">在途</span>' : (t.auto_confirmed ? `<span class="txn-chip auto" title="日期早于今天，按 ${esc(t.confirm_nav_date)} 净值自动确认">自动确认</span>` : '')}</td>
        <td class="num"${feeTitle}>${amt}</td>
        <td class="num">${sh}</td>
        <td class="num">${pnl}</td>
        <td title="${esc(t.note || '')}"><span class="txn-note">${note}</span></td>
        <td><button class="txn-void" type="button" data-void="${Number(t.id)}"${state.taskRunning ? ' disabled' : ''}>撤销</button></td>
      </tr>`;
    }).join('');
  }

  function renderLedger(d) {
    renderTxnFunds(d);
    updateTxnHint();
    renderTransactions(d.transactions || []);
  }

  function parseOptionalNumber(raw, label) {
    const s = String(raw == null ? '' : raw).trim();
    if (!s) return null;
    if (!/^[+-]?(\d+\.?\d*|\.\d+)$/.test(s)) throw new Error(label + '必须是数字');
    const v = Number(s);
    if (!isFinite(v)) throw new Error(label + '必须是有效数字');
    return v;
  }

  function collectTxnPayload() {
    const code = $('#txnCode').value;
    const kind = $('#txnKind').value;
    const date = $('#txnDate').value;
    if (!code) throw new Error('请选择基金');
    if (!date) throw new Error('请选择交易日期');
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) throw new Error('交易日期格式不正确');
    if (date > todayStr()) throw new Error('交易日期不能晚于今天');
    const pos = ((state.data && state.data.positions) || []).find((p) => p.code === code);
    let amount = parseOptionalNumber($('#txnAmount').value, '金额');
    let shares = parseOptionalNumber($('#txnShares').value, '份额');
    let price = parseOptionalNumber($('#txnPrice').value, '确认净值');
    let feeRatePct = parseOptionalNumber($('#txnFeeRate').value, '申购费率');
    const note = $('#txnNote').value.trim();
    if (amount != null && amount < 0) throw new Error('金额不能为负数');
    if (shares != null && shares < 0) throw new Error('份额不能为负数');
    if (price != null && price <= 0) throw new Error('确认净值必须大于 0');
    if (kind === 'buy') {
      if (amount == null || amount <= 0) throw new Error('加仓/买入请输入大于 0 的实付金额');
      if (shares === 0) shares = null;
      if (feeRatePct == null) feeRatePct = 0;
      if (feeRatePct < 0 || feeRatePct >= 100) throw new Error('申购费率应在 0% ~ 100% 之间');
    } else {
      feeRatePct = 0;
    }
    if (kind === 'confirm') {
      if (amount == null || amount <= 0) throw new Error('在途确认请输入大于 0 的确认金额');
      const pending = confirmableInTransit(code);
      if (amount > pending + 0.01) throw new Error(`确认金额超过可确认余额 ${fmtMoney(pending)} 元`);
      if ((shares == null || shares <= 0) && (price == null || price <= 0)) throw new Error('请填写到账份额，或填写确认净值用于估算份额');
      if (shares != null && shares <= 0) shares = null;
      if (shares != null) price = null;
    } else if (kind === 'sell') {
      if (shares == null || shares <= 0) throw new Error('止盈/卖出请输入大于 0 的卖出份额');
      const avail = pos && pos.shares != null ? Number(pos.shares) : 0;
      if (shares > avail + 1e-6) throw new Error(`卖出份额超过当前可用份额 ${avail.toFixed(4)} 份`);
      if (avail - shares <= 1e-6) shares = Number(avail.toFixed(6));
      if (amount === 0) amount = null;
      price = null;
    } else if (kind === 'dividend') {
      if (amount == null || amount <= 0) throw new Error('现金分红请输入大于 0 的分红金额');
      shares = null;
      price = null;
    } else if (kind === 'reinvest') {
      if ((shares == null || shares <= 0) && (amount == null || amount <= 0)) throw new Error('红利再投请填写再投份额，或填写金额 + 确认净值');
      if (shares != null && shares <= 0) shares = null;
      if (amount === 0) amount = null;
      if (shares == null && (price == null || price <= 0)) throw new Error('用金额估算份额时，请同时填写确认净值');
    } else if (kind !== 'buy') {
      throw new Error('未知操作类型');
    }
    return { code, kind, date, amount, shares, price, fee_rate: Number((feeRatePct / 100).toFixed(6)), note };
  }

  function resetTxnInputs() {
    ['#txnAmount', '#txnShares', '#txnPrice', '#txnFeeRate', '#txnNote'].forEach((s) => { const el = $(s); if (el) el.value = ''; });
    updateTxnHint();
  }

  function setActionBusy(busy, source) {
    state.taskRunning = busy;
    setButtonsDisabled(busy);
    const submit = $('#txnSubmit');
    if (submit) {
      submit.disabled = busy;
      submit.classList.toggle('loading', busy && source === 'txn');
    }
    const dcaSubmit = $('#dcaSubmit');
    if (dcaSubmit) {
      dcaSubmit.disabled = busy;
      dcaSubmit.classList.toggle('loading', busy && source === 'dca');
    }
    $$('#txnListBody button[data-void], #dcaPlanBody button, #strategyList button[data-reset-anchor]').forEach((b) => { b.disabled = busy; });
  }

  async function submitTransaction(ev) {
    if (ev) ev.preventDefault();
    if (state.taskRunning || !IS_LIVE) return;
    let payload;
    try { payload = collectTxnPayload(); } catch (err) { showBanner('err', '✗ ' + esc(err.message || err)); return; }
    setActionBusy(true, 'txn');
    showBanner('info', BUSY_SPIN + '<span>正在保存操作，并刷新持仓、规则信号、日报与看板…</span>');
    try {
      const r = await fetch('/api/transactions', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
      const res = await r.json().catch(() => ({ ok: false, message: '服务器返回异常（HTTP ' + r.status + '）' }));
      if (!res.ok) { showBanner('err', '✗ ' + esc(res.message || '保存失败')); return; }
      resetTxnInputs();
      showBanner('ok', '✓ ' + esc(res.message || '已保存'));
      try { await refreshLive(); } catch (err) { showBanner('err', '操作已保存，但刷新看板失败：' + esc(err.message || err)); }
    } catch (err) {
      showBanner('err', '✗ 请求失败：' + esc(err.message || err));
    } finally {
      setActionBusy(false);
    }
  }

  async function voidTransaction(txn) {
    if (!txn || state.taskRunning || !IS_LIVE) return;
    const desc = `${txn.date} ${txn.name} ${txn.kind_label}${txn.amount > 0 ? ' ' + fmtMoney(txn.amount) + ' 元' : ''}`;
    if (!window.confirm(`确定撤销这笔操作吗？\n${desc}\n撤销后会重新计算持仓、规则信号、日报与看板。`)) return;
    setActionBusy(true, 'void');
    showBanner('info', BUSY_SPIN + '<span>正在撤销操作并刷新分析…</span>');
    try {
      const r = await fetch('/api/transactions/' + encodeURIComponent(txn.id), { method: 'DELETE' });
      const res = await r.json().catch(() => ({ ok: false, message: '服务器返回异常（HTTP ' + r.status + '）' }));
      if (!res.ok) { showBanner('err', '✗ ' + esc(res.message || '撤销失败')); return; }
      showBanner('ok', '✓ ' + esc(res.message || '已撤销'));
      try { await refreshLive(); } catch (err) { showBanner('err', '已撤销，但刷新看板失败：' + esc(err.message || err)); }
    } catch (err) {
      showBanner('err', '✗ 请求失败：' + esc(err.message || err));
    } finally {
      setActionBusy(false);
    }
  }

  /* ============ 定投计划 ============ */
  function updateDcaScheduleField() {
    const freqEl = $('#dcaFrequency');
    const wrap = $('#dcaExtraWrap');
    if (!freqEl || !wrap) return;
    const freq = freqEl.value;
    if (freq === 'daily') { wrap.hidden = true; return; }
    wrap.hidden = false;
    const sel = $('#dcaExtraSelect'), num = $('#dcaExtraNum'), lab = $('#dcaExtraLabel');
    if (freq === 'weekly') {
      lab.textContent = '星期';
      if (!sel.dataset.ready) {
        sel.innerHTML = [['0', '周一'], ['1', '周二'], ['2', '周三'], ['3', '周四'], ['4', '周五']]
          .map(([v, t]) => `<option value="${v}">${t}</option>`).join('');
        sel.dataset.ready = '1';
      }
      sel.hidden = false; num.hidden = true;
    } else {
      lab.textContent = '每月几日（1~28）';
      sel.hidden = true; num.hidden = false;
      if (!num.value) num.value = '1';
    }
  }

  function renderDcaPlans(d) {
    const sel = $('#dcaPlanCode');
    if (sel) {
      const prev = sel.value;
      const html = (d.positions || []).map((p) =>
        `<option value="${esc(p.code)}">${esc(p.name)}（${esc(p.code)}）${p.platform_label ? ' · ' + esc(p.platform_label) : ''}</option>`
      ).join('');
      if (sel.dataset.sig !== html) { sel.innerHTML = html; sel.dataset.sig = html; }
      if (prev && (d.positions || []).some((p) => p.code === prev)) sel.value = prev;
    }
    const plans = d.dca_plans || [];
    const active = plans.filter((p) => p.enabled);
    const dailyTotal = active.filter((p) => p.frequency === 'daily').reduce((s, p) => s + Number(p.amount || 0), 0);
    const totalInvested = active.reduce((s, p) => s + Number(p.invested_amount || 0), 0);
    const summary = $('#dcaPlanSummary');
    if (summary) {
      summary.innerHTML = plans.length
        ? `<span>启用中 <b>${active.length}</b> / 共 ${plans.length} 个计划</span><span>每日计划合计 <b>${fmtMoney(dailyTotal)}</b> 元/交易日</span><span>启用计划累计已执行 <b>${fmtMoney(totalInvested)}</b> 元</span><span class="muted">自动写入的是在途，下一交易日净值入库后自动确认；如需按平台实际份额修正可用「在途确认」</span>`
        : '';
    }
    const cnt = $('#dcaPlanCount');
    if (cnt) cnt.textContent = plans.length ? `${active.length} 个启用 · 共 ${plans.length} 个` : '暂无计划';
    const body = $('#dcaPlanBody');
    if (!body) return;
    if (!plans.length) {
      body.innerHTML = '<tr><td colspan="9"><div class="dca-empty">还没有定投计划。为纳指/标普等限购基金登记每日额度后，系统会在每天的任务中自动把到期定投写入在途，净值出来后按净值自动确认份额。</div></td></tr>';
      return;
    }
    body.innerHTML = plans.map((p) => {
      const stateCls = p.enabled ? 'on' : 'off';
      const stateTxt = p.enabled ? '● 启用' : '○ 暂停';
      const dis = state.taskRunning ? ' disabled' : '';
      return `<tr>
        <td><div class="fund-cell"><a class="fund-link" href="#/fund/${encodeURIComponent(p.code)}" title="查看基金详情"><span class="fname">${esc(p.name)}</span><span class="link-arrow">›</span></a><span class="fcode">${esc(p.code)}${p.platform_label ? ` · ${esc(p.platform_label)}` : ''}</span></div></td>
        <td class="num">${fmtMoney(p.amount)}</td>
        <td>${esc(p.schedule_label)}</td>
        <td class="num">${esc(p.active_from)}${p.end_date ? ' / ' + esc(p.end_date) : ' / 长期'}</td>
        <td><span class="plan-status ${stateCls}">${stateTxt}</span></td>
        <td class="num">${Number(p.exec_count || 0)} 次</td>
        <td class="num">${fmtMoney(p.invested_amount || 0)}</td>
        <td class="num">${p.last_exec_date ? esc(p.last_exec_date) : '<span class="muted">—</span>'}</td>
        <td><div class="plan-actions">
          <button class="txn-void edit" type="button" data-dca-edit="${Number(p.id)}"${dis}>改额</button>
          <button class="txn-void" type="button" data-dca-toggle="${Number(p.id)}"${dis}>${p.enabled ? '暂停' : '启用'}</button>
          <button class="txn-void" type="button" data-dca-disable="${Number(p.id)}"${dis}>删除</button>
        </div></td>
      </tr>`;
    }).join('');
  }

  function collectDcaPayload() {
    const code = $('#dcaPlanCode') ? $('#dcaPlanCode').value : '';
    if (!code) throw new Error('请选择基金');
    const amount = parseOptionalNumber($('#dcaAmount').value, '单次金额');
    if (amount == null || amount <= 0) throw new Error('单次金额必须大于 0');
    const frequency = $('#dcaFrequency').value;
    const payload = { code, amount, frequency, weekdays_only: true, note: $('#dcaNote').value.trim() };
    if (frequency === 'weekly') payload.day_of_week = Number($('#dcaExtraSelect').value);
    if (frequency === 'monthly') {
      const dm = Number($('#dcaExtraNum').value);
      if (!Number.isInteger(dm) || dm < 1 || dm > 28) throw new Error('每月定投日期需为 1~28 的整数');
      payload.day_of_month = dm;
    }
    const start = $('#dcaStartDate').value;
    if (!start) throw new Error('请选择开始日期');
    if (start < todayStr()) throw new Error('开始日期不能早于今天（历史定投请用「今日操作」手工补记）');
    payload.start_date = start;
    const end = $('#dcaEndDate').value;
    if (end) {
      if (end < start) throw new Error('结束日期不能早于开始日期');
      payload.end_date = end;
    }
    return payload;
  }

  async function submitDcaPlan(ev) {
    if (ev) ev.preventDefault();
    if (state.taskRunning || !IS_LIVE) return;
    let payload;
    try { payload = collectDcaPayload(); } catch (err) { showBanner('err', '✗ ' + esc(err.message || err)); return; }
    setActionBusy(true, 'dca');
    showBanner('info', BUSY_SPIN + '<span>正在保存定投计划并刷新报告与看板…</span>');
    try {
      const r = await fetch('/api/dca-plans', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
      const res = await r.json().catch(() => ({ ok: false, message: '服务器返回异常（HTTP ' + r.status + '）' }));
      if (!res.ok) { showBanner('err', '✗ ' + esc(res.message || '保存失败')); return; }
      $('#dcaAmount').value = ''; $('#dcaNote').value = '';
      showBanner('ok', '✓ ' + esc(res.message || '定投计划已保存'));
      try { await refreshLive(); } catch (err) { showBanner('err', '计划已保存，但刷新看板失败：' + esc(err.message || err)); }
    } catch (err) {
      showBanner('err', '✗ 请求失败：' + esc(err.message || err));
    } finally {
      setActionBusy(false);
    }
  }

  async function patchDcaPlan(id, payload, loadingTxt) {
    if (state.taskRunning || !IS_LIVE) return;
    setActionBusy(true, 'dca');
    showBanner('info', BUSY_SPIN + `<span>${esc(loadingTxt || '正在更新定投计划…')}</span>`);
    try {
      const r = await fetch('/api/dca-plans/' + encodeURIComponent(id), { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
      const res = await r.json().catch(() => ({ ok: false, message: '服务器返回异常（HTTP ' + r.status + '）' }));
      if (!res.ok) { showBanner('err', '✗ ' + esc(res.message || '更新失败')); return; }
      showBanner('ok', '✓ ' + esc(res.message || '已更新'));
      try { await refreshLive(); } catch (err) { showBanner('err', '已更新，但刷新看板失败：' + esc(err.message || err)); }
    } catch (err) {
      showBanner('err', '✗ 请求失败：' + esc(err.message || err));
    } finally {
      setActionBusy(false);
    }
  }

  function toggleDcaPlan(plan) {
    patchDcaPlan(plan.id, { enabled: !plan.enabled }, plan.enabled ? '正在暂停定投计划…' : '正在启用定投计划…');
  }

  function editDcaPlanAmount(plan) {
    if (state.taskRunning || !IS_LIVE) return;
    const raw = window.prompt(`修改「${plan.name}」单次定投金额（元）：`, String(plan.amount));
    if (raw == null) return;
    let v;
    try { v = parseOptionalNumber(raw, '单次金额'); } catch (err) { showBanner('err', '✗ ' + esc(err.message || err)); return; }
    if (v == null || v <= 0) { showBanner('err', '✗ 单次金额必须大于 0'); return; }
    patchDcaPlan(plan.id, { amount: v }, '正在修改定投额度…');
  }

  async function disableDcaPlan(plan) {
    if (state.taskRunning || !IS_LIVE) return;
    if (!window.confirm(`确定删除定投计划「${plan.name}」吗？\n删除后不再自动写入，历史流水会保留。`)) return;
    setActionBusy(true, 'dca');
    showBanner('info', BUSY_SPIN + '<span>正在停用定投计划…</span>');
    try {
      const r = await fetch('/api/dca-plans/' + encodeURIComponent(plan.id), { method: 'DELETE' });
      const res = await r.json().catch(() => ({ ok: false, message: '服务器返回异常（HTTP ' + r.status + '）' }));
      if (!res.ok) { showBanner('err', '✗ ' + esc(res.message || '停用失败')); return; }
      showBanner('ok', '✓ ' + esc(res.message || '已停用'));
      try { await refreshLive(); } catch (err) { showBanner('err', '已停用，但刷新看板失败：' + esc(err.message || err)); }
    } catch (err) {
      showBanner('err', '✗ 请求失败：' + esc(err.message || err));
    } finally {
      setActionBusy(false);
    }
  }

  /* ============ 逐只策略建议 ============ */
  const STRAT_ACTION_LABELS = {
    all: '全部', buy: '适合买入', sell: '适合卖出', dca: '可定投',
    hold: '等待/持有', review: '复核/清理', grid: '网格'
  };

  function strategyTypeMatches(s, t) {
    return t === 'all' || s.fund_type === t;
  }

  function strategyActionMatches(s, a) {
    if (a === 'all') return true;
    if (a === 'buy') return s.action_kind === 'buy';
    if (a === 'sell') return s.action_kind === 'sell';
    if (a === 'grid') return (s.levels || []).length > 0;
    if (a === 'dca') return s.role === 'dca_limited' || s.action_kind === 'dca';
    if (a === 'review') return s.action_kind === 'review' || s.action_kind === 'pause';
    if (a === 'hold') return s.action_kind === 'hold';
    return true;
  }

  function syncFilterButtons(selector, dataKey, value) {
    $$(selector + ' .fbtn').forEach((b) => {
      const on = b.dataset[dataKey] === value;
      b.classList.toggle('on', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }

  function strategyRuleRows(s) {
    return [
      ['规则族', s.rule_family],
      ['买入/加仓计划', s.buy_rule],
      ['止盈/减仓计划', s.sell_rule],
      ['退出规则', s.exit_rule],
      ['失效条件', (s.invalidation || []).join('；')],
      ['复核触发', (s.review_triggers || []).join('；')],
      ['证据（截至 ' + (s.as_of || '—') + '）', (s.evidence || []).join('；')],
      ['观察指标', (s.indicators || []).join('；')],
      ['持仓/行业逻辑', s.thesis],
      ['基金画像', s.profile],
    ].filter(([, v]) => v && String(v).trim());
  }

  function strategyPositionAlertHtml(s, longText) {
    const a = s && s.position_alert;
    if (!a || !a.over_cap) return '';
    if (longText) {
      const tail = s.role === 'active'
        ? '上限只是仓位约束；具体买卖按下面的计划条件和触发价执行，不在低位机械砍仓。'
        : '上限只是仓位约束；具体减仓动作以本基金当前策略或网格档位为准。';
      return `<div class="fd-cap-alert"><b>仓位提醒</b>${esc(a.text)}<span>${tail}</span></div>`;
    }
    return `<div class="strat-cap-alert"><b>仓位提醒：</b>${esc(a.text)}</div>`;
  }

  function strategyWhatIfHtml(s) {
    if (s.action_kind === 'dca' && !(s.amount_yuan > 0)) {
      const mult = s.role === 'core_value' && s.valuation && s.valuation.mult != null
        ? `估值倍数 ${s.valuation.mult}x 需在登记定投计划后生效`
        : '当前未登记定投计划，登记金额后才会产生实际扣款';
      return `<div class="strat-whatif dca"><b>提示：</b>${esc(mult)}；当前不会产生在途或自动扣款。</div>`;
    }
    if (!s.what_if || !s.what_if.actionable) return '';
    const wi = s.what_if;
    const parts = [];
    if (s.action_kind === 'sell') {
      parts.push(`执行后占比 <b>${fmtPct(wi.weight_before)} → ${fmtPct(wi.weight_after)}</b>`);
      parts.push(`同基金合并 <b>${fmtPct(wi.group_weight_before)} → ${fmtPct(wi.group_weight_after)}</b>（上限 ${fmtPct(wi.max_weight)}）`);
    } else if (s.action_kind === 'buy' || s.action_kind === 'dca') {
      if (s.action_kind === 'dca') {
        parts.push(`今日定投计入后占比约 <b>${fmtPct(wi.weight_before)} → ${fmtPct(wi.weight_after)}</b>`);
      } else {
        parts.push(`买入后单只占比 <b>${fmtPct(wi.weight_before)} → ${fmtPct(wi.weight_after)}</b>`);
        parts.push(`同基金合并 <b>${fmtPct(wi.group_weight_before)} → ${fmtPct(wi.group_weight_after)}</b>（上限 ${fmtPct(wi.max_weight)}，余量 ${fmtPct(wi.cap_room_after)}）`);
      }
    }
    if (s.strategy_budget_yuan != null && s.budget_basis === 'cost' && s.action_kind !== 'dca') {
      parts.push(`策略预算剩余 <b>${fmtMoney(wi.budget_remaining_before)} → ${fmtMoney(wi.budget_remaining_after)}</b> 元`);
    }
    if (wi.will_exceed_cap) parts.push('<b class="up">将超过同基金合并上限</b>');
    if (!parts.length) return '';
    return `<div class="strat-whatif ${esc(s.action_kind)}"><b>执行后 what-if：</b>${parts.join('；')}</div>`;
  }

  function strategyTriggerHtml(s) {
    if (!(s.triggers || []).length) return '';
    return `<div class="strat-levels">${s.triggers.map((t) => {
      const ref = t.threshold_nav != null ? ` · ${Number(t.threshold_nav).toFixed(4)}` : '';
      const amtTxt = t.amount_yuan > 0 ? ` · ${fmtMoney(t.amount_yuan)}元` : (t.raw_amount_yuan > 0 ? ` · 计划${fmtMoney(t.raw_amount_yuan)}元` : '');
      const extra = (t.budget_limited ? ' · 受剩余预算限制' : '') + (t.budget_blocked ? ' · 预算已满' : '');
      const title = t.plan_text || ((t.side === 'buy' ? '买 ' : '卖 ') + (t.label || '') + ref + amtTxt + (t.status || '') + extra);
      return `<span class="grid-lv ${t.side === 'sell' ? 'sell' : ''} ${t.triggered ? 'hit' : ''}" title="${esc(t.plan_text || '')}">${esc(title)}${t.status ? `<small>${esc(t.status)}${extra}</small>` : ''}</span>`;
    }).join('')}</div>`;
  }

  function triggerEventIsToday(e, s) {
    return e && (e.is_today != null ? !!e.is_today : (s && e.triggered_date === s.nav_date));
  }

  function triggerEventAmountLabel(e) {
    const raw = Number(e && e.raw_amount_yuan || 0);
    if (raw > 0) return `${e.side === 'sell' ? '计划卖出' : '计划买入'} ${fmtMoney(raw)} 元`;
    if (e && e.ratio) return `计划卖出约 ${fmtPct(e.ratio)} 仓位`;
    return '';
  }

  function strategyEventHintHtml(s) {
    const events = (s && s.trigger_events) || [];
    if (!events.length) return '';
    const e = events[0];
    const today = triggerEventIsToday(e, s);
    const total = Number(s.trigger_event_count || events.length);
    return `<div class="trigger-event-hint ${today ? 'current' : 'history'}"><b>触发记录：</b>最近 ${esc(e.triggered_date)}「${esc(e.label || '')}」· ${today ? '当日触发' : '历史触发（已过当时买点，不追）'}${total > 1 ? ` · 共 ${total} 条` : ''}</div>`;
  }

  function fundTriggerHistoryNote(t, s) {
    const e = t && t.last_event;
    if (!e || triggerEventIsToday(e, s)) return '';
    const total = Number(t.event_count || 1);
    return `<div class="fd-trigger-event">历史触发：<b>${esc(e.triggered_date)}</b>（已过当时买点，不追）${total > 1 ? ` · 共记录 ${total} 次` : ''}</div>`;
  }

  function fundTriggerEventsHtml(s) {
    const events = (s && s.trigger_events) || [];
    if (!events.length) return '<div class="fd-rel-empty">暂无触发记录（仅记录配置了自定义条件的触发）。</div>';
    return events.slice(0, 5).map((e) => {
      const today = triggerEventIsToday(e, s);
      const amt = triggerEventAmountLabel(e);
      return `<div class="fd-rel-item"><span class="tag ${e.side === 'sell' ? 'sell' : ''}">${today ? '当日' : '历史'}</span><b>${esc(e.triggered_date)}</b> · ${esc(e.label || '')} · 净值 ${Number(e.nav).toFixed(4)}${amt ? ` · ${amt}` : ''}${today ? '' : ' · 已过当时买点'}</div>`;
    }).join('');
  }

  function gridSellHintHtml(s) {
    const rows = (s.levels || []).filter((l) => l.sell_nav != null);
    if (!rows.length) return '';
    const items = rows.map((l) => `第${l.level}档 ${Number(l.sell_nav).toFixed(4)}/${fmtMoney(l.amount_yuan)}元`).join(' · ');
    return `<div class="grid-sell-hint"><b>卖出时机：</b>每档买入后反弹一格卖出对应档位 → ${items}</div>`;
  }

  function strategyLevelsHtml(s) {
    if (!(s.levels || []).length) return '';
    return `<div class="strat-levels">${s.levels.map((l) =>
      `<span class="grid-lv ${l.status === '已进入' ? 'hit' : ''}">第${l.level}档 ${Number(l.nav).toFixed(4)} · ${fmtMoney(l.amount_yuan)}元${l.amount_pct != null ? `<small>${fmtPct(l.amount_pct)}</small>` : ''}${l.status === '已进入' ? ' ●' : ''}</span>`
    ).join('')}</div>${gridSellHintHtml(s)}`;
  }

  function strategyAnchorHtml(s) {
    if (s.anchor) {
      const a = s.anchor;
      return `<div class="anchor-line"><span>锚点 P0=<b>${Number(a.p0).toFixed(4)}</b>（${esc(a.date || '—')}）· 步长 ${fmtPct(a.step)} · 下次复核 ${esc(a.next_review || '—')}</span>${IS_LIVE ? `<button class="mini-btn" type="button" data-reset-anchor="${esc(s.code)}"${state.taskRunning ? ' disabled' : ''}>重设锚点</button>` : ''}</div>`;
    }
    if (s.detail) return `<div class="anchor-line"><span>${esc(s.detail)}</span></div>`;
    return '';
  }

  function renderStrategies(d) {
    const list = d.strategies || [];
    const sums = (d.strategy_summary && d.strategy_summary.counts) || {};
    const sumEl = $('#stratSummary');
    if (sumEl) {
      sumEl.textContent = `买 ${sums.buy || 0} · 卖 ${sums.sell || 0} · 定投 ${sums.dca || 0} · 复核 ${sums.review || 0} · 暂停 ${sums.pause || 0} · 持有 ${sums.hold || 0}`;
    }
    const box = $('#strategyList');
    if (!box) return;
    const rows = list.filter((s) => strategyTypeMatches(s, state.stratTypeFilter) && strategyActionMatches(s, state.stratActionFilter));
    if (!rows.length) {
      const active = [
        state.stratTypeFilter !== 'all' ? FUND_TYPE_LABELS[state.stratTypeFilter] || state.stratTypeFilter : '',
        state.stratActionFilter !== 'all' ? STRAT_ACTION_LABELS[state.stratActionFilter] || state.stratActionFilter : '',
      ].filter(Boolean).join(' + ');
      box.innerHTML = `<div class="empty"><b>没有符合条件的基金</b>${active ? `${esc(active)} 筛选下暂无策略；` : ''}换一个分类或操作条件查看。</div>`;
      return;
    }
    box.innerHTML = rows.map((s) => {
      const amt = s.amount_yuan > 0
        ? `<div class="strat-amt">${fmtMoney(s.amount_yuan)} 元${s.amount_pct != null ? `<small>占总资产 ${fmtPct(s.amount_pct)}</small>` : ''}</div>`
        : '<div class="strat-amt muted">—</div>';
      const budgetHtml = s.strategy_budget_yuan != null
        ? ` · <span class="strat-budget">预算 ${fmtMoney(s.strategy_budget_yuan)} 元 / 剩余 ${fmtMoney(s.budget_remaining_yuan || 0)} 元</span>`
        : '';
      const ruleRows = strategyRuleRows(s);
      const detailHtml = ruleRows.length
        ? `<details class="strat-details"><summary>查看完整规则与观察指标</summary>${ruleRows.map(([k, v]) => `<div><b>${esc(k)}：</b>${esc(String(v))}</div>`).join('')}</details>`
        : '';
      return `<div class="strat-row kind-${esc(s.action_kind)}">
        <div class="strat-top">
          <div class="strat-fund"><a class="fund-link" href="#/fund/${encodeURIComponent(s.code)}" title="查看基金详情与完整策略"><b>${esc(s.name)}</b><span class="link-arrow">›</span></a><span>${esc(s.code)} · ${esc(s.category_label)} · 仓位 ${fmtPct(s.weight)} / 上限 ${fmtPct(s.max_weight)}${budgetHtml}</span></div>
          <span class="strat-action ${esc(s.action_kind)}">${esc(s.action)}</span>
          ${amt}
        </div>
        <div class="strat-subrow">
          <span class="role-chip role-${esc(s.role)}">${esc(s.role_label)}</span>
          ${s.fund_type ? `<span class="fund-type-chip">${esc(fundTypeLabel(s))}</span>` : ''}
          <span class="strat-name">${esc(s.strategy_name)}</span>
        </div>
        <div class="strat-reason">${esc(s.reason || '')}</div>
        ${strategyPositionAlertHtml(s)}
        ${strategyTriggerHtml(s)}
        ${strategyEventHintHtml(s)}
        ${strategyLevelsHtml(s)}
        ${strategyWhatIfHtml(s)}
        ${strategyAnchorHtml(s)}
        ${detailHtml}
      </div>`;
    }).join('');
  }

  async function resetAnchor(code, name) {
    if (state.taskRunning || !IS_LIVE) return;
    if (!window.confirm(`确定按最新净值重设「${name}」的网格锚点吗？\n保护条件：下跌中（净值低于旧锚点+0.5步长）或关联指数估值≥70%分位时，后端会拒绝；历史锚点会保留。`)) return;
    setActionBusy(true, 'anchor');
    showBanner('info', BUSY_SPIN + '<span>正在复核并重设锚点…</span>');
    try {
      const r = await fetch('/api/strategy/reset-anchor', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code }) });
      const res = await r.json().catch(() => ({ ok: false, message: '服务器返回异常（HTTP ' + r.status + '）' }));
      if (!res.ok) { showBanner('err', '✗ ' + esc(res.message || '重设失败')); return; }
      showBanner('ok', '✓ ' + esc(res.message || '锚点已重设'));
      try { await refreshLive(); } catch (err) { showBanner('err', '锚点已重设，但刷新看板失败：' + esc(err.message || err)); }
    } catch (err) {
      showBanner('err', '✗ 请求失败：' + esc(err.message || err));
    } finally {
      setActionBusy(false);
    }
  }

  /* ============ 基金详情页 ============ */
  function showFundLoading(code) {
    const box = $('#fundDetailContent');
    if (!box) return;
    box.innerHTML = `<div class="fd-stack"><div class="fd-card fd-notfound"><h2>正在加载基金 ${esc(code || '')}…</h2><p>正在读取本地看板数据…</p></div></div>`;
  }

  function fundKpi(label, value, sub, cls) {
    return `<div class="fd-kpi"><div class="l">${esc(label)}</div><div class="v ${cls || ''}">${value}</div><div class="s">${sub || '&nbsp;'}</div></div>`;
  }

  function fundTriggerRowMeta(t) {
    const cur = t.current_nav != null ? Number(t.current_nav).toFixed(4) : '—';
    const ref = t.threshold_nav != null ? Number(t.threshold_nav).toFixed(4) : '—';
    const dist = t.distance_pct != null ? fmtPct(t.distance_pct, true) : '—';
    const refLabel = t.kind === 'ma_above' || t.kind === 'ma_below'
      ? `当前 MA${t.ma}`
      : (t.kind === 'drawdown_below' ? '回撤触发价' : (t.kind === 'rebound_above' ? '反弹触发价' : '目标净值'));
    const extTxt = t.extreme_nav != null && t.lookback != null
      ? ` · 近${t.lookback}日${t.kind === 'drawdown_below' ? '高点' : '低点'} <b>${Number(t.extreme_nav).toFixed(4)}</b>`
      : '';
    return `当前净值 <b>${cur}</b> · ${refLabel} <b>${ref}</b> · 较现价 <b>${dist}</b>${extTxt}`;
  }

  function gridLevelTiming(s, lv) {
    const cur = s.nav != null ? Number(s.nav) : null;
    const buy = lv.nav != null ? Number(lv.nav) : null;
    const sell = lv.sell_nav != null ? Number(lv.sell_nav) : null;
    const open = (s.grid_open_levels || []).map(Number).includes(Number(lv.level));
    const buyDist = buy != null && cur ? buy / cur - 1 : null;
    const sellDist = sell != null && cur ? sell / cur - 1 : null;
    const buyHit = lv.status === '已进入' || (buy != null && cur != null && cur <= buy + 1e-12);
    const sellHit = open && sell != null && cur != null && cur >= sell - 1e-12;
    let status = '等待回落';
    if (sellHit) status = '已到卖出线';
    else if (open) status = '持有中，等待反弹';
    else if (buyHit) status = '已到买入区';
    return { cur, buy, sell, open, buyDist, sellDist, buyHit, sellHit, status };
  }

  function gridTriggerCardsHtml(s) {
    const levels = s.levels || [];
    if (!levels.length) return '';
    return levels.map((lv) => {
      const info = gridLevelTiming(s, lv);
      const amount = Number(lv.amount_yuan || 0);
      const dropTxt = lv.drop_pct != null ? `较锚点回撤 ${fmtPct(lv.drop_pct)}` : '网格买入档';
      const curTxt = info.cur != null ? Number(info.cur).toFixed(4) : '—';
      const buyTxt = info.buy != null ? Number(info.buy).toFixed(4) : '—';
      const sellTxt = info.sell != null ? Number(info.sell).toFixed(4) : '—';
      const metaParts = [`当前净值 <b>${curTxt}</b>`];
      if (info.buyDist != null) metaParts.push(`买入线较现价 <b>${fmtPct(info.buyDist, true)}</b>`);
      if (info.sellDist != null) metaParts.push(`卖出线较现价 <b>${fmtPct(info.sellDist, true)}</b>`);
      const toneCls = info.sellHit ? 'sell-hit' : (info.buyHit ? 'hit' : '');
      return `<div class="fd-trigger grid-trigger ${toneCls}">
        <div class="side grid">网格</div>
        <div class="fd-trigger-main">
          <div class="what">第${lv.level}档 · ${esc(dropTxt)}</div>
          <div class="fd-trigger-plan buy-line"><span class="plan-tag">买入</span>净值回落到 <b>${buyTxt}</b><span class="arrow">→</span>买入约 <b>${fmtMoney(amount)} 元</b></div>
          <div class="fd-trigger-plan sell-line"><span class="plan-tag sell">卖出</span>买入后反弹一格至 <b>${sellTxt}</b><span class="arrow">→</span>卖出约 <b>${fmtMoney(amount)} 元</b></div>
          <div class="meta">${metaParts.join(' · ')} · 状态：<b>${esc(info.status)}</b></div>
        </div>
        <div class="right">${fmtMoney(amount)} 元<div class="st ${info.sellHit ? 'sell' : ''}">${esc(info.status)}</div></div>
      </div>`;
    }).join('');
  }

  function fundTriggerListHtml(s) {
    const hasCustom = (s.triggers || []).length > 0;
    const gridHtml = gridTriggerCardsHtml(s);
    if (!hasCustom && !gridHtml) return '';
    const rows = (s.triggers || []).map((t) => {
      const isSell = t.side === 'sell';
      const ref = t.threshold_nav != null ? Number(t.threshold_nav).toFixed(4) : '—';
      const raw = Number(t.raw_amount_yuan || 0), amt = Number(t.amount_yuan || 0);
      let cond = '';
      if (t.kind === 'ma_above') cond = `连续 ${t.days || 3} 日站上 <b>MA${t.ma}</b>（当前 ${ref}）`;
      else if (t.kind === 'ma_below') cond = `连续 ${t.days || 3} 日收于 <b>MA${t.ma}</b> 下方（当前 ${ref}）`;
      else if (t.kind === 'drawdown_below') cond = `自近 ${t.lookback} 日高点回撤 ≥ <b>${fmtPct(t.pct)}</b>（触发价 ${ref}）`;
      else if (t.kind === 'rebound_above') cond = `自近 ${t.lookback} 日低点反弹 ≥ <b>${fmtPct(t.pct)}</b>（触发价 ${ref}）`;
      else if (t.kind === 'nav_below') cond = `净值回落到 <b>${ref}</b>`;
      else cond = `净值涨到 <b>${ref}</b>`;
      let act = '';
      if (isSell) {
        act = raw > 0 ? `卖出约 <b>${fmtMoney(raw)} 元</b>` : '按计划减仓';
      } else if (t.budget_blocked) {
        act = `计划买入 <b>${fmtMoney(raw)} 元</b><em class="fd-blocked">当前策略预算不足，暂不可执行</em>`;
      } else if (t.budget_limited) {
        act = `买入 <b>${fmtMoney(amt)} 元</b><em class="fd-blocked">受剩余预算限制（原计划 ${fmtMoney(raw)} 元）</em>`;
      } else {
        act = `买入约 <b>${fmtMoney(amt)} 元</b>`;
      }
      const bigAmt = isSell ? raw : (t.budget_blocked ? raw : amt);
      const amtSub = isSell ? '计划卖出' : (t.budget_blocked ? '计划买入 · 暂不可执行' : (t.budget_limited ? '当前可执行' : '计划买入'));
      return `<div class="fd-trigger ${t.triggered ? 'hit' : ''} ${t.budget_blocked ? 'blocked' : ''}">
        <div class="side ${isSell ? 'sell' : ''}">${isSell ? '卖出' : '买入'}</div>
        <div class="fd-trigger-main">
          <div class="what">${esc(t.label || (isSell ? '减仓触发' : '买入触发'))}</div>
          <div class="fd-trigger-plan">${cond}<span class="arrow">→</span>${act}</div>
          <div class="meta">${fundTriggerRowMeta(t)}</div>
          ${fundTriggerHistoryNote(t, s)}
        </div>
        <div class="right">${bigAmt > 0 ? `${fmtMoney(bigAmt)} 元` : '观察'}<div class="st">${esc(t.status || '')}${amtSub ? ` · ${esc(amtSub)}` : ''}</div></div>
      </div>`;
    }).join('');
    const title = '<div class="fd-section-title">什么时候买 / 什么时候卖 <small class="muted">（按当前净值算出的触发价与金额）</small></div>';
    if (hasCustom && gridHtml) {
      return `${title}<div class="fd-subsection-title">策略触发</div><div class="fd-trigger-list">${rows}</div><div class="fd-subsection-title">网格档位 <small class="muted">（每档买入后反弹一格卖对应档位）</small></div><div class="fd-trigger-list">${gridHtml}</div>`;
    }
    if (gridHtml) {
      return `${title}<div class="fd-subsection-title">网格档位 <small class="muted">（跌到买入线买，反弹一格卖对应档位）</small></div><div class="fd-trigger-list">${gridHtml}</div>`;
    }
    return `${title}<div class="fd-trigger-list">${rows}</div>`;
  }

  function renderFundDetail(d) {
    const box = $('#fundDetailContent');
    if (!box) return;
    const code = state.fundCode;
    const pos = (d.positions || []).find((p) => p.code === code);
    const s = (d.strategies || []).find((x) => x.code === code);
    const backPage = fundReturnPage();
    const backMeta = PAGE_META[backPage] || PAGE_META.holdings;
    if (!pos && !s) {
      if ($('#pageHeading')) $('#pageHeading').textContent = '基金详情';
      document.title = '基金哨兵 · 基金详情';
      box.innerHTML = `<div class="fd-card fd-notfound"><h2>没有找到基金 ${esc(code || '')}</h2><p>它可能已不在当前持仓或代码有误。</p><a class="fd-back" href="#/${esc(backPage)}" title="返回并回到原位置">← 返回${esc(backMeta.doc)}</a></div>`;
      return;
    }
    const name = pos ? pos.name : s.name;
    const category = pos ? pos.category : s.category;
    const catLabel = pos ? pos.label : s.category_label;
    const platformLabel = pos ? (pos.platform_label || '') : (s.platform_label || '');
    const color = CAT_COLORS[category] || '#888';
    if ($('#pageHeading')) $('#pageHeading').textContent = name;
    document.title = '基金哨兵 · ' + name;

    const tags = [
      `<span class="cat-tag"><span class="cat-dot" style="background:${color}"></span>${esc(catLabel || '—')}</span>`,
      (pos || s) && fundTypeLabel(pos || s) ? `<span class="fd-tag fd-type-tag">${esc(fundTypeLabel(pos || s))}</span>` : '',
      platformLabel ? `<span class="fd-tag">${esc(platformLabel)}</span>` : '',
      s ? `<span class="role-chip role-${esc(s.role)}">${esc(s.role_label)}</span>` : '',
      pos && pos.tracked_index ? `<span class="fd-tag">跟踪/参考 ${esc(pos.tracked_index)}${pos.index_proxy ? ' · 代理指数' : ''}</span>` : '',
      pos && pos.in_transit > 0 ? `<span class="fd-tag">在途 ${fmtMoney(pos.in_transit)} 元</span>` : '',
    ].filter(Boolean).join('');

    let actionHtml = '';
    if (s) {
      const amtHtml = s.amount_yuan > 0
        ? `<div class="fd-action-amt">${fmtMoney(s.amount_yuan)} 元${s.amount_pct != null ? `<small>占总资产 ${fmtPct(s.amount_pct)}</small>` : ''}</div>`
        : '';
      actionHtml = `<div class="fd-head-action">
        <div class="fd-action-line"><span class="strat-action ${esc(s.action_kind)}">${esc(s.action)}</span></div>
        ${amtHtml}
        <div class="fd-strat-name">${esc(s.strategy_name || '')}</div>
      </div>`;
    }

    const headerHtml = `<div class="fd-card fd-head">
      <div>
        <div class="fd-crumb"><a class="fd-back" href="#/${esc(backPage)}" title="返回并回到原位置">← 返回${esc(backMeta.doc)}</a><span>基金详情</span></div>
        <div class="fd-title-row"><h2>${esc(name)}</h2><span class="fd-code">${esc(code || '')}</span></div>
        <div class="fd-tags">${tags}</div>
      </div>
      ${actionHtml}
    </div>`;

    const navTxt = pos && pos.unit != null ? Number(pos.unit).toFixed(4) : '—';
    const navDate = pos && pos.nav_date ? esc(pos.nav_date) : '—';
    const dailyTxt = pos && pos.daily_pct != null ? fmtPct(pos.daily_pct, true) : '—';
    const weightTxt = pos && pos.weight != null ? fmtPct(pos.weight) : '—';
    const maxWTxt = s && s.max_weight != null ? fmtPct(s.max_weight) : '—';
    const kpisHtml = `<div class="fd-kpis">
      ${fundKpi('最新净值', navTxt, `净值日期 ${navDate}`)}
      ${fundKpi('日涨跌', dailyTxt, pos && pos.daily_pct != null ? '' : '暂无数据', pos ? clsUpDown(pos.daily_pct) : '')}
      ${fundKpi('持仓市值', pos ? fmtMoney(pos.market_value) + ' 元' : '—', pos ? `持仓成本 ${fmtMoney(pos.cost)} 元` : '')}
      ${fundKpi('持仓盈亏', pos ? fmtMoney(pos.pnl, true) + ' 元' : '—', pos && pos.ret != null ? fmtPct(pos.ret, true) : '', pos ? clsUpDown(pos.pnl) : '')}
      ${fundKpi('当前仓位', weightTxt, `策略单只上限 ${maxWTxt}`)}
      ${fundKpi('在途金额', pos ? fmtMoney(pos.in_transit || 0) + ' 元' : '—', pos ? `持有 ${fmtShares(pos.shares)} 份` : '')}
    </div>`;

    const ruleRows = s ? strategyRuleRows(s) : [];
    const rulesHtml = ruleRows.length
      ? `<div class="fd-rule-grid">${ruleRows.map(([k, v]) => `<div class="fd-rule span-2"><b>${esc(k)}</b>${esc(String(v))}</div>`).join('')}</div>`
      : '<div class="fd-rel-empty">该基金尚未配置逐只策略规则文本；可在 config/strategy.yaml 中补充。</div>';

    let valuationHtml = '';
    if (s && s.valuation && s.valuation.index_name) {
      const v = s.valuation;
      const multTxt = v.mult != null ? ` · 定投倍数 ${v.mult}x` : '';
      valuationHtml = `<div class="fd-valuation"><b>关联指数估值：</b>${esc(v.index_name)}（${esc(v.index || '—')}） · PE 分位 ${fmtPct(v.pe_pct)} · PB 分位 ${fmtPct(v.pb_pct)} · 综合分 ${fmtPct(v.composite)} · ${esc(v.label || '')}${multTxt}<br><span class="muted">${s.role === 'dca_limited' ? '限额定投基金：估值仅作参考，不用于加减定投倍数。' : '估值只作参考，不直接替代逐只规则。'}</span></div>`;
    } else if (s && s.role === 'active') {
      valuationHtml = '<div class="fd-valuation"><b>估值口径：</b>主动基金不使用指数 PE/PB 估值，改看持仓逻辑、经理风格与季度复核。</div>';
    } else if (s && s.role === 'bond') {
      valuationHtml = '<div class="fd-valuation"><b>估值口径：</b>债券基金不使用股票指数 PE/PB，关注久期、信用风险与再平衡。</div>';
    } else if (s && s.role === 'gold') {
      valuationHtml = '<div class="fd-valuation"><b>估值口径：</b>黄金不适用 PE/PB，按战略配置比例与慢网格执行。</div>';
    }
    const anchorHtml = s && (s.anchor || s.detail)
      ? `<div class="fd-section-title">${s.anchor ? '网格锚点与复核' : '策略说明'}</div>${strategyAnchorHtml(s)}`
      : '';
    const strategyCard = s ? `<div class="fd-card">
      <h3><span class="dot"></span>单只基金投资规划 <small>${esc(s.strategy_name || '')}</small></h3>
      ${strategyPositionAlertHtml(s, true)}
      <div class="fd-reason"><b>当前判断：${esc(s.action)}</b>${s.amount_yuan > 0 ? ` · ${fmtMoney(s.amount_yuan)} 元（${fmtPct(s.amount_pct)}）` : ''}<br>${esc(s.reason || '')}</div>
      ${strategyWhatIfHtml(s)}
      ${fundTriggerListHtml(s)}
      ${rulesHtml}
      ${valuationHtml}
      ${anchorHtml}
    </div>` : `<div class="fd-card"><h3><span class="dot"></span>投资策略</h3><div class="fd-rel-empty">该基金暂无逐只策略建议，请先检查策略配置。</div></div>`;

    const trackedTxt = pos && pos.tracked_index ? `${pos.tracked_index}${pos.index_proxy ? '（代理指数）' : ''}` : '未配置';
    const perShareCost = pos && pos.shares > 0 && pos.cost != null ? fmtMoney(pos.cost / pos.shares) : '—';
    const infoHtml = `<div class="fd-card">
      <h3><span class="dot"></span>基本信息</h3>
      <div class="fd-info-list">
        <div class="fd-info-row"><span class="k">基金代码</span><span class="v num">${esc(code || '—')}</span></div>
        <div class="fd-info-row"><span class="k">基金名称</span><span class="v">${esc(name)}</span></div>
        <div class="fd-info-row"><span class="k">所属大类</span><span class="v">${esc(catLabel || '—')}<small>${esc(category || '')}</small></span></div>
        <div class="fd-info-row"><span class="k">基金类型</span><span class="v">${esc(fundTypeLabel(pos || s) || '—')}</span></div>
        <div class="fd-info-row"><span class="k">持有平台</span><span class="v">${esc(platformLabel || '—')}</span></div>
        <div class="fd-info-row"><span class="k">跟踪 / 参考指数</span><span class="v">${esc(trackedTxt)}</span></div>
        <div class="fd-info-row"><span class="k">策略角色</span><span class="v">${s ? esc(s.role_label) : '—'}<small>${s ? esc(s.strategy_name || '') : ''}</small></span></div>
        <div class="fd-info-row"><span class="k">净值日期</span><span class="v num">${esc(navDate)}</span></div>
      </div>
    </div>`;

    const budgetHtml = s && s.strategy_budget_yuan != null ? `
        <div class="fd-info-row"><span class="k">策略预算</span><span class="v num">${fmtMoney(s.strategy_budget_yuan)} 元<small>${s.budget_basis === 'cost' ? '按持仓成本口径' : '按最大仓位市值口径'}</small></span></div>
        <div class="fd-info-row"><span class="k">预算已占用 / 剩余</span><span class="v num">${fmtMoney(s.budget_used_yuan || 0)} / ${fmtMoney(s.budget_remaining_yuan || 0)} 元</span></div>` : '';
    const holdHtml = `<div class="fd-card">
      <h3><span class="dot"></span>持仓与预算</h3>
      <div class="fd-info-list">
        <div class="fd-info-row"><span class="k">持有份额</span><span class="v num">${pos ? fmtShares(pos.shares) : '—'}</span></div>
        <div class="fd-info-row"><span class="k">单位持仓成本</span><span class="v num">${perShareCost}</span></div>
        <div class="fd-info-row"><span class="k">持仓成本 / 市值</span><span class="v num">${pos ? fmtMoney(pos.cost) + ' / ' + fmtMoney(pos.market_value) + ' 元' : '—'}</span></div>
        <div class="fd-info-row"><span class="k">单只仓位 / 策略上限</span><span class="v num">${weightTxt} / ${maxWTxt}</span></div>
        ${s && s.group_weight != null ? `<div class="fd-info-row"><span class="k">同基金合并仓位</span><span class="v num">${fmtPct(s.group_weight)}<small>同一基金 A/C 份额合并计算</small></span></div>` : ''}
        ${budgetHtml}
        <div class="fd-info-row"><span class="k">在途金额</span><span class="v num">${pos ? fmtMoney(pos.in_transit || 0) + ' 元' : '—'}</span></div>
      </div>
    </div>`;

    const sparkHtml = `<div class="fd-card">
      <h3><span class="dot"></span>净值走势与均线 <small>近 250 个交易日 · MA20 / MA60 · 天天基金</small></h3>
      <div class="fd-spark-wrap" id="fundSparkWrap"><div class="fd-spark-empty">正在加载净值走势…</div></div>
      <div class="fd-spark-tools"><button class="btn" type="button" data-fd-overview="${esc(code || '')}">在总览查看完整走势</button></div>
    </div>`;

    const plans = (d.dca_plans || []).filter((p) => p.code === code);
    const relatedTxns = (d.transactions || []).filter((t) => t.code === code).slice(0, 5);
    const relatedSignals = (d.signals || []).filter((x) => x.fund_code === code);

    const planItems = plans.length
      ? plans.map((p) => `<div class="fd-rel-item"><span class="tag">${p.enabled ? '启用' : '暂停'}</span><b>${esc(p.schedule_label || '')}</b> · ${fmtMoney(p.amount)} 元/次 · 累计 ${fmtMoney(p.invested_amount || 0)} 元（${Number(p.exec_count || 0)} 次）</div>`).join('')
      : `<div class="fd-rel-empty">暂无定投计划。${s && s.role === 'dca_limited' ? '限额定投基金建议到「定投」页登记每日最大额度。' : ''}${IS_LIVE && s && s.role === 'dca_limited' ? ' <a class="fund-link" href="#/dca">去登记 →</a>' : ''}</div>`;
    const signalItems = relatedSignals.length
      ? relatedSignals.map((x) => `<div class="fd-rel-item"><span class="tag ${x.action === 'sell' ? 'sell' : ''}">${esc(x.action_label || x.rule_name || '')}</span><b>${esc(x.rule_name || '')}</b>：${esc(x.message || '')}</div>`).join('')
      : `<div class="fd-rel-empty">${esc(d.dates.report || '报告日')} 暂无该基金的单独规则信号。</div>`;
    const eventItems = s ? fundTriggerEventsHtml(s) : '<div class="fd-rel-empty">暂无触发记录。</div>';
    const txnItems = relatedTxns.length
      ? relatedTxns.map((t) => `<div class="fd-rel-item"><b>${esc(t.date)}</b> · ${esc(t.kind_label || t.kind)} · ${fmtMoney(t.amount)} 元${t.pending ? ' · 在途' : (t.auto_confirmed ? ' · 自动确认' : '')}</div>`).join('')
      : '<div class="fd-rel-empty">暂无该基金的交易流水。</div>';

    const relatedHtml = `<div class="fd-card">
      <h3><span class="dot"></span>计划、信号与记录</h3>
      <div class="fd-related-block"><h4>定投计划</h4>${planItems}</div>
      <div class="fd-related-block"><h4>当前信号</h4>${signalItems}</div>
      <div class="fd-related-block"><h4>策略触发记录 <small class="muted">（最近 5 条）</small></h4>${eventItems}</div>
      <div class="fd-related-block"><h4>最近交易（最多 5 笔）</h4>${txnItems}</div>
    </div>`;

    box.innerHTML = `<div class="fd-stack">
      ${headerHtml}
      ${kpisHtml}
      <div class="fd-layout">
        <div class="fd-col">${strategyCard}${sparkHtml}</div>
        <div class="fd-col">${infoHtml}${holdHtml}${relatedHtml}</div>
      </div>
    </div>`;
    loadFundSparkline(code, s ? (s.triggers || []) : []);
  }

  function movingAverage(values, window) {
    const out = [];
    let sum = 0;
    for (let i = 0; i < values.length; i++) {
      sum += values[i];
      if (i >= window) sum -= values[i - window];
      out.push(i >= window - 1 ? sum / window : null);
    }
    return out;
  }

  function loadFundSparkline(code, triggers) {
    const reqId = ++state.fundNavReq;
    const draw = (series) => {
      if (reqId !== state.fundNavReq || state.fundCode !== code) return;
      const wrap = $('#fundSparkWrap');
      if (!wrap) return;
      const all = (series || []).filter((p) => p && p.u != null && isFinite(Number(p.u)));
      if (all.length < 2) {
        wrap.innerHTML = '<div class="fd-spark-empty">暂无足够净值数据</div>';
        return;
      }
      // 均线要在完整历史上计算，再截取最近 250 个交易日，避免前 60 天 MA60 整段缺失
      const allVals = all.map((p) => Number(p.u));
      const allMa20 = movingAverage(allVals, 20);
      const allMa60 = movingAverage(allVals, 60);
      const start = Math.max(0, all.length - 250);
      const clean = all.slice(start);
      const vals = allVals.slice(start);
      const ma20 = allMa20.slice(start);
      const ma60 = allMa60.slice(start);
      const first = vals[0], last = vals[vals.length - 1];
      const activeTriggers = (triggers || []).filter((t) => t && t.threshold_nav != null && isFinite(Number(t.threshold_nav)));
      const rawHi = Math.max(...vals), rawLo = Math.min(...vals);
      const rawSpan = rawHi - rawLo || Math.abs(rawHi) * 0.01 || 1;
      const extra = [];
      ma20.concat(ma60).forEach((v) => { if (v != null) extra.push(v); });
      activeTriggers.forEach((t) => {
        const tv = Number(t.threshold_nav);
        // 过远的触发价不拉大坐标轴，但仍会显示在下方图例里
        if (tv >= rawLo - rawSpan * 0.5 && tv <= rawHi + rawSpan * 0.5) extra.push(tv);
      });
      const hi = extra.length ? Math.max(rawHi, ...extra) : rawHi;
      const lo = extra.length ? Math.min(rawLo, ...extra) : rawLo;
      const span = hi - lo || Math.abs(hi) * 0.01 || 1;
      const yMin = lo - span * 0.07, yMax = hi + span * 0.07;
      const W = 640, H = 164, px = 6, py = 10;
      const xAt = (i) => px + (i * (W - 2 * px)) / Math.max(1, clean.length - 1);
      const yAt = (v) => H - py - ((v - yMin) / (yMax - yMin)) * (H - 2 * py);
      const pathFor = (arr) => {
        let d = '', pen = false;
        arr.forEach((v, i) => {
          if (v == null || !isFinite(v)) { pen = false; return; }
          d += `${pen ? 'L' : 'M'}${xAt(i).toFixed(1)},${yAt(v).toFixed(1)} `;
          pen = true;
        });
        return d.trim();
      };
      const points = vals.map((v, i) => [xAt(i), yAt(v)]);
      const line = pathFor(vals);
      const line20 = pathFor(ma20);
      const line60 = pathFor(ma60);
      const lastPt = points[points.length - 1];
      const area = `${line} L${lastPt[0].toFixed(1)},${H} L${points[0][0].toFixed(1)},${H} Z`;
      const ma20Last = [...ma20].reverse().find((v) => v != null);
      const ma60Last = [...ma60].reverse().find((v) => v != null);
      const triggerLines = activeTriggers.map((t) => {
        const tv = Number(t.threshold_nav);
        if (tv < yMin || tv > yMax) return '';
        const y = yAt(tv).toFixed(1);
        return `<line x1="${px}" x2="${W - px}" y1="${y}" y2="${y}" class="fd-trigger-line ${t.side === 'sell' ? 'sell' : 'buy'}" stroke-dasharray="6 4" vector-effect="non-scaling-stroke"></line>`;
      }).join('');
      const ret = first ? last / first - 1 : null;
      const dd = rawHi ? last / rawHi - 1 : null;
      const maLegend = [
        `<span><i style="background:var(--accent)"></i>净值 <b>${last.toFixed(4)}</b></span>`,
        ma20Last != null ? `<span><i style="background:var(--gold)"></i>MA20 <b>${ma20Last.toFixed(4)}</b><em class="${clsUpDown(ma20Last / last - 1)}">现价距MA20 ${fmtPct(ma20Last / last - 1, true)}</em></span>` : '',
        ma60Last != null ? `<span><i style="background:var(--violet)"></i>MA60 <b>${ma60Last.toFixed(4)}</b><em class="${clsUpDown(ma60Last / last - 1)}">现价距MA60 ${fmtPct(ma60Last / last - 1, true)}</em></span>` : '',
      ].filter(Boolean).join('');
      const levelLegend = activeTriggers.length
        ? `<div class="fd-chart-legend fd-level-legend">${activeTriggers.map((t) => {
            const tv = Number(t.threshold_nav).toFixed(4);
            const dist = t.distance_pct != null ? `（较现价 ${fmtPct(t.distance_pct, true)}）` : '';
            const amt = Number(t.raw_amount_yuan || t.amount_yuan || 0);
            return `<span><i class="dash ${t.side === 'sell' ? 'sell' : 'buy'}"></i>${t.side === 'sell' ? '卖出' : '买入'}线 <b>${tv}</b>${dist}${amt > 0 ? ` · ${fmtMoney(amt)} 元` : ''}</span>`;
          }).join('')}</div>`
        : '';
      wrap.innerHTML = `
        <div class="fd-chart-legend">${maLegend}</div>
        <svg class="fd-spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(code)} 近250个交易日净值、MA20、MA60与触发价走势">
          <path d="${area}" fill="var(--accent-soft)"></path>
          ${triggerLines}
          <path d="${line20}" fill="none" stroke="var(--gold)" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"></path>
          <path d="${line60}" fill="none" stroke="var(--violet)" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"></path>
          <path d="${line}" fill="none" stroke="var(--accent)" stroke-width="2.1" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"></path>
          <circle cx="${lastPt[0].toFixed(1)}" cy="${lastPt[1].toFixed(1)}" r="3.2" fill="var(--accent)"></circle>
        </svg>
        ${levelLegend}
        <div class="fd-spark-stats">
          <div class="fd-spark-stat"><div class="l">区间涨跌</div><div class="v ${clsUpDown(ret)}">${fmtPct(ret, true)}</div></div>
          <div class="fd-spark-stat"><div class="l">区间最高</div><div class="v">${rawHi.toFixed(4)}</div></div>
          <div class="fd-spark-stat"><div class="l">区间最低</div><div class="v">${rawLo.toFixed(4)}</div></div>
          <div class="fd-spark-stat"><div class="l">距区间高点</div><div class="v ${clsUpDown(dd)}">${fmtPct(dd, true)}</div></div>
        </div>`;
    };
    if (IS_LIVE) {
      fetch('/api/nav?code=' + encodeURIComponent(code) + '&days=320')
        .then((r) => r.json())
        .then((res) => draw(res && res.ok ? (res.series || []) : []))
        .catch(() => draw([]));
    } else {
      const all = (state.data && state.data.nav_series && state.data.nav_series[code]) || [];
      draw(all);
    }
  }

  function viewFundOnOverview(code) {
    if (!code) return;
    const sel = $('#fundSelect');
    if (sel) sel.value = code;
    state.nav.code = code;
    state.nav.days = 250;
    state.nav.hover = null;
    loadNav(code, 250);
    location.hash = '#/overview';
  }

  /* ============ 净值走势图 ============ */
  function initNavSelect(d) {
    const sel = $('#fundSelect');
    const prev = state.nav.code || sel.value;
    const positions = d.positions || [];
    const html = positions.map((p) => `<option value="${esc(p.code)}">${esc(p.name)}（${esc(p.code)}）</option>`).join('');
    if (sel.dataset.sig !== html) {
      sel.innerHTML = html;
      sel.dataset.sig = html;
    }
    const first = positions.some((p) => p.code === prev) ? prev : (positions[0] ? positions[0].code : null);
    if (first) { sel.value = first; loadNav(first, state.nav.days); }
  }

  function loadNav(code, days) {
    state.nav.code = code;
    state.nav.days = days;
    state.nav.hover = null;
    $$('#rangeBtns button').forEach((b) => b.classList.toggle('on', Number(b.dataset.days) === days));
    if (IS_LIVE) {
      const reqId = ++state.nav.reqId;
      $('#navStats').innerHTML = `<div class="nav-stat"><div class="l">加载中…</div></div>`;
      fetch('/api/nav?code=' + encodeURIComponent(code) + '&days=' + days)
        .then((r) => r.json())
        .then((res) => {
          if (reqId !== state.nav.reqId) return;
          if (res.ok) { state.nav.series = res.series || []; drawNav(); renderNavStats(); }
          else { state.nav.series = []; drawNav(); }
        })
        .catch(() => { if (reqId === state.nav.reqId) { state.nav.series = []; drawNav(); } });
    } else {
      const all = (state.data.nav_series && state.data.nav_series[code]) || [];
      state.nav.series = days >= 4000 ? all : all.slice(-days);
      drawNav();
      renderNavStats();
    }
  }

  function renderNavStats() {
    const s = state.nav.series;
    if (!s.length) { $('#navStats').innerHTML = ''; return; }
    const first = s[0].u, last = s[s.length - 1].u;
    const ret = first ? last / first - 1 : null;
    const hi = Math.max(...s.map((p) => p.u)), lo = Math.min(...s.map((p) => p.u));
    const dd = hi ? last / hi - 1 : null;
    $('#navStats').innerHTML = `
      <div class="nav-stat"><div class="l">最新净值</div><div class="v">${last.toFixed(4)}</div></div>
      <div class="nav-stat"><div class="l">区间涨跌</div><div class="v ${clsUpDown(ret)}">${fmtPct(ret, true)}</div></div>
      <div class="nav-stat"><div class="l">区间最高 / 最低</div><div class="v" style="font-size:12px">${hi.toFixed(4)} / ${lo.toFixed(4)}</div></div>
      <div class="nav-stat"><div class="l">距区间高点</div><div class="v ${clsUpDown(dd)}">${fmtPct(dd, true)}</div></div>`;
  }

  function cssVar(name, fallback) {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fallback;
  }

  function drawNav() {
    const cv = $('#navChart');
    if (!cv) return;
    const box = cv.parentElement;
    const w = Math.max(220, box.clientWidth), h = 250;
    const dpr = window.devicePixelRatio || 1;
    cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
    cv.style.width = w + 'px'; cv.style.height = h + 'px';
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const s = state.nav.series;
    const lineCol = cssVar('--accent', '#2f4bd8');
    const maCol = cssVar('--gold', '#9c6d16');
    const gridCol = cssVar('--line', 'rgba(0,0,0,.08)');
    const txtCol = cssVar('--ink-3', '#7b828d');
    const cardCol = cssVar('--card', '#fff');
    const accentRgb = cssVar('--accent-rgb', '47,75,216');
    const fillTop = `rgba(${accentRgb}, .20)`;
    const fillBot = `rgba(${accentRgb}, 0)`;

    if (!s.length) {
      ctx.fillStyle = txtCol; ctx.font = '13px ' + cssVar('--font', 'sans-serif'); ctx.textAlign = 'center';
      ctx.fillText('暂无净值数据', w / 2, h / 2);
      state.nav.geom = null;
      return;
    }
    const pad = { l: 6, r: 46, t: 14, b: 22 };
    const iw = w - pad.l - pad.r, ih = h - pad.t - pad.b;
    const vals = s.map((p) => p.u);
    let min = Math.min(...vals), max = Math.max(...vals);
    if (max === min) { max += 0.01; min -= 0.01; }
    const span = max - min; min -= span * 0.10; max += span * 0.10;
    const x = (i) => pad.l + (s.length === 1 ? iw / 2 : (iw * i) / (s.length - 1));
    const y = (v) => pad.t + ih * (1 - (v - min) / (max - min));
    state.nav.geom = { pad, iw, ih, x, y, n: s.length };

    // 网格与 y 轴刻度
    ctx.font = '11px ' + cssVar('--num', 'sans-serif');
    ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
    for (let k = 0; k <= 3; k++) {
      const v = min + ((max - min) * k) / 3;
      const yy = y(v);
      ctx.strokeStyle = gridCol; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(pad.l, yy + 0.5); ctx.lineTo(w - pad.r + 4, yy + 0.5); ctx.stroke();
      ctx.fillStyle = txtCol;
      ctx.fillText(v.toFixed(v >= 100 ? 1 : 3), w - pad.r + 8, yy);
    }

    // 面积
    const grad = ctx.createLinearGradient(0, pad.t, 0, pad.t + ih);
    grad.addColorStop(0, fillTop); grad.addColorStop(1, fillBot);
    ctx.beginPath();
    s.forEach((p, i) => (i ? ctx.lineTo(x(i), y(p.u)) : ctx.moveTo(x(i), y(p.u))));
    ctx.lineTo(x(s.length - 1), pad.t + ih); ctx.lineTo(x(0), pad.t + ih); ctx.closePath();
    ctx.fillStyle = grad; ctx.fill();

    // MA20（虚线，先在主线下方绘制）
    if (s.length >= 25) {
      const ma = movingAverage(vals, 20);
      ctx.beginPath();
      let pen = false;
      ma.forEach((mv, i) => {
        if (mv == null) return;
        if (pen) ctx.lineTo(x(i), y(mv)); else { ctx.moveTo(x(i), y(mv)); pen = true; }
      });
      ctx.strokeStyle = maCol; ctx.lineWidth = 1.4; ctx.setLineDash([5, 4]); ctx.lineJoin = 'round'; ctx.stroke(); ctx.setLineDash([]);
    }

    // 折线
    ctx.beginPath();
    s.forEach((p, i) => (i ? ctx.lineTo(x(i), y(p.u)) : ctx.moveTo(x(i), y(p.u))));
    ctx.strokeStyle = lineCol; ctx.lineWidth = 2; ctx.lineJoin = 'round'; ctx.lineCap = 'round'; ctx.stroke();

    // x 轴日期
    ctx.fillStyle = txtCol; ctx.font = '11px ' + cssVar('--num', 'sans-serif'); ctx.textBaseline = 'top';
    ctx.textAlign = 'left'; ctx.fillText(s[0].d, pad.l, h - 14);
    if (s.length > 2) { ctx.textAlign = 'center'; ctx.fillText(s[Math.floor((s.length - 1) / 2)].d, x(Math.floor((s.length - 1) / 2)), h - 14); }
    ctx.textAlign = 'right'; ctx.fillText(s[s.length - 1].d, w - pad.r, h - 14);

    // 最新点
    const li = s.length - 1;
    ctx.beginPath(); ctx.arc(x(li), y(s[li].u), 3.2, 0, Math.PI * 2); ctx.fillStyle = lineCol; ctx.fill();
    ctx.beginPath(); ctx.arc(x(li), y(s[li].u), 6.5, 0, Math.PI * 2); ctx.strokeStyle = lineCol; ctx.globalAlpha = 0.25; ctx.stroke(); ctx.globalAlpha = 1;

    // 悬停十字线
    if (state.nav.hover != null && state.nav.hover >= 0 && state.nav.hover < s.length) {
      const hi = state.nav.hover, hx = x(hi), hy = y(s[hi].u);
      ctx.strokeStyle = gridCol; ctx.setLineDash([3, 3]); ctx.beginPath(); ctx.moveTo(hx, pad.t); ctx.lineTo(hx, pad.t + ih); ctx.stroke(); ctx.setLineDash([]);
      ctx.beginPath(); ctx.arc(hx, hy, 4, 0, Math.PI * 2); ctx.fillStyle = cardCol; ctx.fill();
      ctx.lineWidth = 2; ctx.strokeStyle = lineCol; ctx.stroke();
    }
  }

  function onChartMove(ev) {
    const g = state.nav.geom, s = state.nav.series;
    const tip = $('#navTip');
    if (!g || !s.length) return;
    const rect = ev.currentTarget.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    let idx = Math.round(((mx - g.pad.l) / g.iw) * (g.n - 1));
    idx = Math.max(0, Math.min(g.n - 1, idx));
    state.nav.hover = idx;
    drawNav();
    const p = s[idx];
    const pct = p.p != null ? `<span class="${clsUpDown(p.p)}">${fmtPct(p.p, true)}</span>` : '';
    tip.innerHTML = `${esc(p.d)}<br>净值 <b>${Number(p.u).toFixed(4)}</b> ${pct}`;
    tip.style.display = 'block';
    const cx = g.x(idx), cy = g.y(p.u);
    tip.style.left = Math.max(52, Math.min(rect.width - 52, cx)) + 'px';
    tip.style.top = Math.max(34, cy) + 'px';
  }
  function onChartLeave() {
    state.nav.hover = null;
    $('#navTip').style.display = 'none';
    drawNav();
  }

  /* ============ 数据状态条 ============ */
  function statusCls(v) {
    return v === 'warn' ? 'warn' : v === 'stale' ? 'stale' : '';
  }

  function renderDataStatusBar(d) {
    const box = $('#dataStatusBar');
    if (!box) return;
    const st = d.data_status;
    if (!st || !(st.items || []).length) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    box.innerHTML = st.items.map((it) => (
      `<span class="st-pill ${statusCls(it.status)}" title="${esc(it.detail || '')}"><i class="st-dot"></i>${esc(it.label)} <b>${esc(it.value)}</b></span>`
    )).join('') + '<a class="st-link" href="#/analysis">分析、体检与备份 →</a>';
  }

  /* ============ 分析页：组合体检 ============ */
  function renderHealth(d) {
    const box = $('#healthWrap');
    if (!box) return;
    const h = d.analytics && d.analytics.health;
    if (!h) {
      box.innerHTML = '<div class="ana-empty">暂无体检数据。</div>';
      return;
    }
    const tierColor = { excellent: 'var(--teal)', good: 'var(--accent)', fair: 'var(--gold)', attention: 'var(--up)' }[h.tier] || 'var(--accent)';
    const dims = (h.dimensions || []).map((dim) => {
      const items = (dim.items || []).map((it) => (
        `<div class="hdim-item ${esc(it.level)}"><b>${esc(it.title)}</b>${it.deduction ? ` <span class="pts">−${it.deduction}</span>` : ''}<br>${esc(it.detail)}</div>`
      )).join('');
      return `<div class="hdim ${esc(dim.status)}">
        <div class="hdim-top"><span class="hdim-name">${esc(dim.name)}</span><span class="hdim-score ${esc(dim.status)}">${dim.score}</span></div>
        <div class="hdim-bar"><i style="width:${Number(dim.score) || 0}%"></i></div>
        <div class="hdim-sum">${esc(dim.summary || '')}</div>
        <details><summary>查看评分依据（${(dim.items || []).length} 项）</summary>${items}</details>
      </div>`;
    }).join('');
    box.innerHTML = `<div class="health-head">
        <div class="health-score" style="--hp:${Number(h.overall_score) || 0};--hc:${tierColor}"><div><b>${h.overall_score}</b><small>${esc(h.tier_label)}</small></div></div>
        <div class="health-copy">
          <h4>综合 ${h.overall_score} 分 · ${esc(h.tier_label)}</h4>
          <p>${esc(h.headline || '')}</p>
          <p class="muted" style="margin-top:4px">配置分散 30% · 波动风险 30% · 流动性 20% · 纪律与数据 20%；${esc(h.disclaimer || '')}</p>
        </div>
      </div>
      <div class="health-dims">${dims}</div>`;
  }

  /* ============ 分析页：收益与风险回溯 ============ */
  function renderAnalytics(d) {
    const a = d.analytics;
    const acctBox = $('#anaAccount'), metricBox = $('#anaMetrics'), methodBox = $('#anaMethod');
    if (!a || !acctBox || !metricBox) return;
    const acct = a.account || {};
    const conc = a.concentration || {};
    const xirrTxt = acct.xirr != null ? fmtPct(acct.xirr, true) : '—';
    const xirrSub = acct.xirr != null ? `${esc(acct.xirr_reason || '')}` : esc(acct.xirr_reason || '暂不计算');
    acctBox.innerHTML = `
      <div class="acct-tile"><div class="lab">当前持仓收益率</div><div class="val ${clsUpDown(acct.holding_return)}">${fmtPct(acct.holding_return, true)}</div><div class="sub">市值 ${fmtMoney(acct.total_value)} 元 · 成本 ${fmtMoney(acct.total_cost)} 元 · 浮盈亏 ${fmtMoney(acct.total_pnl, true)} 元</div></div>
      <div class="acct-tile"><div class="lab">已实现盈亏（账本）</div><div class="val ${clsUpDown(acct.realized_pnl)}">${fmtMoney(acct.realized_pnl, true)} 元</div><div class="sub">有效流水 ${acct.txn_count || 0} 笔 · 最近 ${esc(acct.last_txn_date || '—')}</div></div>
      <div class="acct-tile"><div class="lab">账本 XIRR（年化）</div><div class="val ${clsUpDown(acct.xirr)}">${xirrTxt}</div><div class="sub">${xirrSub}</div></div>
      <div class="acct-tile"><div class="lab">风险资产占比</div><div class="val">${a.risk_asset_weight != null ? fmtPct(a.risk_asset_weight) : '—'}</div><div class="sub">其余为债券与在途现金 · 前五集中度 ${fmtPct(conc.top5)} · 有效持仓约 ${conc.effective_n != null ? Number(conc.effective_n).toFixed(1) : '—'} 只</div></div>`;

    const key = state.anaPeriod;
    const p = (a.periods || {})[key] || {};
    const m = (label, val, cls, sub) => `<div class="ana-metric"><div class="lab">${label}</div><div class="val ${cls || ''}">${val}</div><div class="sub">${sub || ''}</div></div>`;
    if (!p.available) {
      metricBox.innerHTML = `<div class="ana-empty" style="grid-column:1/-1">${esc(p.reason || '该窗口历史净值不足')}</div>`;
    } else {
      const mdd = p.max_drawdown;
      const mddSub = p.max_drawdown_peak ? `${esc(String(p.max_drawdown_peak).slice(5))} → ${esc(String(p.max_drawdown_trough).slice(5))}` : '区间峰值→谷值';
      metricBox.innerHTML = [
        m('区间收益', fmtPct(p.cum_return, true), clsUpDown(p.cum_return), `${esc(p.start || '')} ~ ${esc(p.end || '')}`),
        m('年化收益', fmtPct(p.annualized_return, true), clsUpDown(p.annualized_return), `${p.trading_days || 0} 个交易日`),
        m('最大回撤', fmtPct(mdd, true), clsUpDown(mdd), mddSub),
        m('年化波动', fmtPct(p.volatility), '', '日收益标准差×√252'),
        m('夏普比率', p.sharpe != null ? Number(p.sharpe).toFixed(2) : '—', clsUpDown(p.sharpe), '无风险利率约 1.5%'),
        m('卡玛比率', p.calmar != null ? Number(p.calmar).toFixed(2) : '—', clsUpDown(p.calmar), '年化收益 ÷ |最大回撤|'),
      ].join('');
    }
    if (methodBox && a.method) {
      methodBox.textContent = `${a.method.curve} 年化：${a.method.annualized} 截止 ${a.as_of || '—'}。`;
    }
    $$('#anaPeriodTabs button').forEach((b) => b.classList.toggle('on', b.dataset.anaPeriod === key));
    if (activePage === 'analysis') requestAnimationFrame(drawAnalysisCurve);
  }

  function drawAnalysisCurve() {
    const cv = $('#anaChart');
    if (!cv) return;
    const a = state.data && state.data.analytics;
    const p = a && (a.periods || {})[state.anaPeriod];
    const box = cv.parentElement;
    const w = Math.max(220, box.clientWidth || 600);
    const h = Math.max(200, Math.round(parseFloat(getComputedStyle(cv).height) || 270));
    const dpr = window.devicePixelRatio || 1;
    cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
    cv.style.width = w + 'px'; cv.style.height = h + 'px';
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    state.anaGeom = null;
    const s = (p && p.curve) || [];
    const txtCol = cssVar('--ink-3', '#888');
    if (!p || !p.available || !s.length) {
      ctx.fillStyle = txtCol; ctx.font = '13px ' + cssVar('--font', 'sans-serif'); ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText((p && p.reason) || '暂无回溯数据', w / 2, h / 2);
      return;
    }
    const lineCol = cssVar('--accent', '#2f4bd8');
    const gridCol = cssVar('--line', 'rgba(0,0,0,.08)');
    const cardCol = cssVar('--card', '#fff');
    const accentRgb = cssVar('--accent-rgb', '47,75,216');
    const upRgb = cssVar('--up-rgb', '207,58,43');
    const fillTop = `rgba(${accentRgb}, .18)`;
    const fillBot = `rgba(${accentRgb}, 0)`;
    const pad = { l: 10, r: 52, t: 16, b: 24 };
    const iw = w - pad.l - pad.r, ih = h - pad.t - pad.b;
    const vals = s.map((x) => Number(x.v));
    let min = Math.min(...vals), max = Math.max(...vals);
    if (max === min) { max += 0.01; min -= 0.01; }
    const span = max - min;
    min -= span * 0.12; max += span * 0.12;
    const x = (i) => pad.l + (s.length === 1 ? iw / 2 : (iw * i) / (s.length - 1));
    const y = (v) => pad.t + ih * (1 - (v - min) / (max - min));
    state.anaGeom = { pad, iw, ih, n: s.length, x, y };

    ctx.font = '11px ' + cssVar('--num', 'sans-serif');
    ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
    for (let k = 0; k <= 4; k++) {
      const v = min + ((max - min) * k) / 4;
      const yy = y(v);
      ctx.strokeStyle = gridCol; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(pad.l, yy + 0.5); ctx.lineTo(w - pad.r + 4, yy + 0.5); ctx.stroke();
      ctx.fillStyle = txtCol;
      ctx.fillText(((v - 1) * 100).toFixed(1) + '%', w - pad.r + 8, yy);
    }
    // 1.0 基准线
    if (min < 1 && max > 1) {
      ctx.strokeStyle = cssVar('--line-strong', 'rgba(0,0,0,.16)'); ctx.setLineDash([4, 4]);
      ctx.beginPath(); ctx.moveTo(pad.l, y(1) + 0.5); ctx.lineTo(w - pad.r + 4, y(1) + 0.5); ctx.stroke(); ctx.setLineDash([]);
    }
    const grad = ctx.createLinearGradient(0, pad.t, 0, pad.t + ih);
    grad.addColorStop(0, fillTop); grad.addColorStop(1, fillBot);
    ctx.beginPath();
    s.forEach((pt, i) => (i ? ctx.lineTo(x(i), y(pt.v)) : ctx.moveTo(x(i), y(pt.v))));
    ctx.lineTo(x(s.length - 1), pad.t + ih); ctx.lineTo(x(0), pad.t + ih); ctx.closePath();
    ctx.fillStyle = grad; ctx.fill();
    // 回撤阴影：运行峰值与净值曲线之间
    const peaks = [];
    let runMax = -Infinity;
    vals.forEach((v) => { runMax = Math.max(runMax, v); peaks.push(runMax); });
    ctx.beginPath();
    peaks.forEach((v, i) => (i ? ctx.lineTo(x(i), y(v)) : ctx.moveTo(x(i), y(v))));
    for (let i = s.length - 1; i >= 0; i--) ctx.lineTo(x(i), y(vals[i]));
    ctx.closePath();
    ctx.fillStyle = `rgba(${upRgb}, .11)`;
    ctx.fill();
    ctx.beginPath();
    s.forEach((pt, i) => (i ? ctx.lineTo(x(i), y(pt.v)) : ctx.moveTo(x(i), y(pt.v))));
    ctx.strokeStyle = lineCol; ctx.lineWidth = 2; ctx.lineJoin = 'round'; ctx.lineCap = 'round'; ctx.stroke();

    ctx.fillStyle = txtCol; ctx.textBaseline = 'top';
    ctx.textAlign = 'left'; ctx.fillText(String(s[0].d), pad.l, h - 16);
    if (s.length > 2) {
      const mid = Math.floor((s.length - 1) / 2);
      ctx.textAlign = 'center'; ctx.fillText(String(s[mid].d), x(mid), h - 16);
    }
    ctx.textAlign = 'right'; ctx.fillText(String(s[s.length - 1].d), w - pad.r, h - 16);
    const li = s.length - 1;
    ctx.beginPath(); ctx.arc(x(li), y(s[li].v), 3.2, 0, Math.PI * 2); ctx.fillStyle = lineCol; ctx.fill();

    if (state.anaHover != null && state.anaHover >= 0 && state.anaHover < s.length) {
      const hi = state.anaHover, hx = x(hi), hy = y(s[hi].v);
      ctx.strokeStyle = gridCol; ctx.setLineDash([3, 3]);
      ctx.beginPath(); ctx.moveTo(hx, pad.t); ctx.lineTo(hx, pad.t + ih); ctx.stroke(); ctx.setLineDash([]);
      ctx.beginPath(); ctx.arc(hx, hy, 4, 0, Math.PI * 2); ctx.fillStyle = cardCol; ctx.fill();
      ctx.lineWidth = 2; ctx.strokeStyle = lineCol; ctx.stroke();
    }
  }

  function onAnaMove(ev) {
    const g = state.anaGeom;
    const tip = $('#anaTip');
    const a = state.data && state.data.analytics;
    const p = a && (a.periods || {})[state.anaPeriod];
    if (!g || !p || !p.available) return;
    const s = p.curve || [];
    const rect = ev.currentTarget.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    let idx = Math.round(((mx - g.pad.l) / g.iw) * (g.n - 1));
    idx = Math.max(0, Math.min(g.n - 1, idx));
    state.anaHover = idx;
    drawAnalysisCurve();
    const pt = s[idx];
    const ret = (Number(pt.v) - 1);
    tip.innerHTML = `${esc(pt.d)}<br>区间收益 <b class="${clsUpDown(ret)}">${fmtPct(ret, true)}</b> · 基准 1 → <b>${Number(pt.v).toFixed(4)}</b>`;
    tip.style.display = 'block';
    tip.style.left = Math.max(86, Math.min(rect.width - 86, g.x(idx))) + 'px';
    tip.style.top = Math.max(16, g.y(pt.v) - 10) + 'px';
  }

  function onAnaLeave() {
    state.anaHover = null;
    const tip = $('#anaTip');
    if (tip) tip.style.display = 'none';
    drawAnalysisCurve();
  }

  /* ============ 分析页：集中度与配置观察 ============ */
  function renderConcentration(d) {
    const box = $('#concWrap'), obsBox = $('#obsList');
    if (!box) return;
    const a = d.analytics || {};
    const c = a.concentration;
    if (!c) {
      box.innerHTML = '<div class="ana-empty">暂无集中度数据。</div>';
      return;
    }
    const topRows = (c.top || []).slice(0, 5).map((t) => {
      const maxW = Math.max(0.01, (c.top[0] || {}).weight || 0.01);
      return `<div class="conc-row"><span class="nm" title="${esc(t.name)}">${esc(t.name)}<code>${esc(t.code)}</code></span><span class="wt">${fmtPct(t.weight)}</span><div class="conc-bar"><i style="width:${Math.max(2, (t.weight / maxW) * 100)}%"></i></div></div>`;
    }).join('');
    const famRows = (c.families || []).slice(0, 5).map((f) => (
      `<div class="conc-row"><span class="nm">${esc(f.name)}${f.size > 1 ? '<small class="muted"> · 合并' + f.size + '只</small>' : ''}</span><span class="wt">${fmtPct(f.weight)}</span></div>`
    )).join('');
    const catRows = (c.categories || []).map((cat) => {
      const targetTxt = cat.target != null ? fmtPct(cat.target) : '—';
      const devTxt = cat.deviation != null ? `（${cat.deviation > 0 ? '+' : ''}${(cat.deviation * 100).toFixed(1)}pct）` : '';
      const status = cat.status === '超配' ? 'up' : cat.status === '低配' ? 'down' : 'muted';
      return `<div class="conc-row"><span class="nm">${esc(cat.label)} <small class="${status}">${esc(cat.status)}${devTxt}</small></span><span class="wt">${fmtPct(cat.weight)} <small class="muted">/ ${targetTxt}</small></span><div class="conc-bar"><i style="width:${Math.min(100, Math.max(2, cat.weight * 100))}%"></i></div></div>`;
    }).join('');
    const dupTxt = (c.families_duplicated || []).length
      ? `<div class="conc-sub">同基金多份额合并：${c.families_duplicated.map((f) => `${esc(f.name)}（${f.codes.map((x) => esc(x.code)).join(' + ')}）合计 ${fmtPct(f.weight)}`).join('；')}</div>`
      : '';
    box.innerHTML = `
      <div class="conc-box">
        <h4>单只与前五大</h4>
        <div class="conc-big">${fmtPct(c.top1)}</div>
        <div class="conc-sub">单只最高占比 · 前五合计 ${fmtPct(c.top5)} · HHI ${Number(c.hhi || 0).toFixed(4)}（有效持仓约 ${Number(c.effective_n || 0).toFixed(1)} 只）</div>
        <div class="conc-rows">${topRows || '<span class="muted">暂无持仓</span>'}</div>
        <div class="conc-sub" style="margin-top:6px">${c.tiny_count ? `${c.tiny_count} 只基金占比低于 1.5%，合计 ${fmtPct(c.tiny_weight)}（碎片化观察，不影响单只策略）` : '没有低于 1.5% 的碎片化持仓'}</div>
      </div>
      <div class="conc-box">
        <h4>同基金合并与平台</h4>
        <div class="conc-rows">${famRows || '<span class="muted">暂无持仓</span>'}</div>
        ${dupTxt}
        <div class="conc-rows" style="margin-top:8px">${(c.platforms || []).map((p) => `<div class="conc-row"><span class="nm">${esc(p.label)}</span><span class="wt">${fmtPct(p.weight)}</span></div>`).join('')}</div>
      </div>
      <div class="conc-box">
        <h4>大类 vs 目标</h4>
        <div class="conc-rows">${catRows || '<span class="muted">暂无分类</span>'}</div>
      </div>`;
    const h = a.health || {};
    const obs = h.observations || [];
    if (obsBox) {
      obsBox.innerHTML = obs.length
        ? obs.map((o) => `<div class="obs-item"><span class="tag">观察</span><span><b>${esc(o.title)}：</b>${esc(o.detail)}</span></div>`).join('')
        : '<div class="obs-item ok"><span class="tag">均衡</span><span>各大类配置均在再平衡带宽内。</span></div>';
    }
  }

  /* ============ 分析页：数据状态与备份 ============ */
  function renderDataCard(d) {
    const grid = $('#dataStatusDetail'), issueBox = $('#dataIssues');
    if (!grid) return;
    const st = d.data_status;
    if (!st) {
      grid.innerHTML = '<div class="ana-empty" style="grid-column:1/-1">暂无数据状态。</div>';
      return;
    }
    grid.innerHTML = (st.items || []).map((it) => (
      `<div class="data-card ${statusCls(it.status)}"><div class="lab">${esc(it.label)}</div><div class="val">${esc(it.value)}</div><div class="sub">${esc(it.detail || '')}</div></div>`
    )).join('');
    if (issueBox) {
      const issues = st.issues || [];
      issueBox.innerHTML = issues.length
        ? issues.map((i) => `<div class="issue-item ${esc(i.level)}"><span class="lv">${i.level === 'error' ? '错误' : i.level === 'warn' ? '注意' : '提示'}</span><span><b>${esc(i.title)}：</b>${esc(i.detail)}</span></div>`).join('')
        : '<div class="issue-item ok"><span class="lv">正常</span><span><b>数据更新正常：</b>净值、估值、任务记录与策略覆盖均无明显异常。</span></div>';
    }
    const btn = $('#backupBtn');
    if (btn) {
      btn.hidden = !IS_LIVE;
      btn.disabled = state.backupBusy;
      btn.textContent = state.backupBusy ? '正在打包备份…' : '下载备份';
    }
  }

  function downloadBackup() {
    if (!IS_LIVE || state.backupBusy) return;
    state.backupBusy = true;
    renderDataCard(state.data || {});
    showBanner('info', BUSY_SPIN + '<span>正在创建备份（数据库一致性快照 + 本地配置），请稍候…</span>');
    fetch('/api/backup').then(async (r) => {
      if (!r.ok) {
        let msg = 'HTTP ' + r.status;
        try { const j = await r.json(); if (j && j.message) msg = j.message; } catch (e) {}
        throw new Error(msg);
      }
      const cd = r.headers.get('Content-Disposition') || '';
      const m = /filename="?([^";]+)"?/i.exec(cd);
      const name = m ? m[1] : 'fund-sentinel-backup.zip';
      const blob = await r.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = name;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 3000);
      showBanner('ok', `✓ 备份已下载：${esc(name)}（${(blob.size / 1024).toFixed(1)} KB）；包含个人持仓与策略配置，请勿公开分享`);
      setTimeout(() => refreshLive().catch(() => {}), 600);
    }).catch((err) => {
      showBanner('err', '✗ 备份失败：' + esc(err.message || err));
    }).finally(() => {
      state.backupBusy = false;
      if (state.data) renderDataCard(state.data);
    });
  }

  /* ============ 顶部导航徽标 ============ */
  function renderTabBadges(d) {
    const hb = $('#badgeHoldings');
    if (hb) {
      const n = (d.positions || []).length;
      hb.textContent = String(n);
      hb.title = `${n} 只基金持仓`;
    }
    const sb = $('#badgeStrategy');
    if (sb) {
      const list = d.strategies || [];
      const n = list.length;
      const act = list.filter((s) => ['buy', 'sell', 'dca'].includes(s.action_kind)).length;
      sb.hidden = n === 0;
      sb.textContent = String(n);
      sb.title = `${n} 只基金均有逐只策略建议（其中 ${act} 只有买卖/定投动作）`;
    }
    const tb = $('#badgeTrade');
    if (tb) {
      const n = (d.transactions || []).filter((t) => t.pending).length;
      tb.hidden = n === 0;
      tb.textContent = String(n);
      tb.title = `${n} 笔买入在途`;
    }
    const db = $('#badgeDca');
    if (db) {
      const n = (d.dca_plans || []).filter((p) => p.enabled).length;
      db.hidden = n === 0;
      db.textContent = String(n);
      db.title = `${n} 个启用中的定投计划`;
    }
  }

  /* ============ 总渲染 ============ */
  function renderAll(d) {
    state.data = d;
    document.body.classList.toggle('live', IS_LIVE);
    renderTabBadges(d);
    renderDataStatusBar(d);
    $('#navDate').textContent = d.dates.nav || '—';
    $('#evaDate').textContent = d.dates.eva || '—';
    const platTxt = (d.platforms || []).map((p) => `${p.label} ${fmtMoney(p.value)} 元`).join(' / ');
    $('#heroSub').textContent = `数据生成于 ${d.generated_at} · 共 ${d.positions.length} 只基金${platTxt ? ' · ' + platTxt : ''} · 报告日期 ${d.dates.report || '—'}`;
    $('#footMeta').textContent = `数据来源：天天基金（净值）· 蛋卷基金（指数估值）· 生成时间 ${d.generated_at}`;
    if (d.disclaimer) $('#footDisclaimer').textContent = d.disclaimer;
    renderKpis(d);
    renderAllocation(d);
    renderSignals(d);
    renderPlatformChips(d);
    renderHoldings(d);
    renderDca(d);
    renderStrategies(d);
    renderHealth(d);
    renderAnalytics(d);
    renderConcentration(d);
    renderDataCard(d);
    renderRadar(d);
    if (IS_LIVE) { renderLedger(d); renderDcaPlans(d); }
    if (activePage === 'fund' && state.fundCode) renderFundDetail(d);
    initNavSelect(d);
    if (activePage === 'analysis') requestAnimationFrame(drawAnalysisCurve);
    if (activePage === 'overview') requestAnimationFrame(drawNav);
  }

  function refreshLive() {
    return fetch('/api/overview').then((r) => {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    }).then((res) => {
      if (!res.ok) throw new Error(res.message || '加载失败');
      renderAll(res.data);
      return res.data;
    });
  }

  /* ============ 任务按钮 ============ */
  const TASK_TEXT = {
    daily: '一键更新：抓净值 → 执行定投 → 跑规则 → 生成报告（约 30 秒）',
    dca: '执行到期定投计划并写入在途（约 1 秒）',
    update: '抓取最新净值与指数估值（约 30 秒）',
    check: '运行规则引擎（约 1 秒）',
    report: '重新生成 Markdown 报告与快照（约 1 秒）'
  };
  function showBanner(kind, html) {
    const b = $('#taskBanner');
    b.hidden = false;
    b.className = 'task-banner ' + kind;
    b.innerHTML = html;
  }
  function setButtonsDisabled(disabled) {
    $$('#actions button').forEach((btn) => { btn.disabled = disabled; });
  }
  function runTask(task) {
    if (state.taskRunning || !IS_LIVE) return;
    setActionBusy(true, 'task');
    const activeBtn = $(`#actions button[data-task="${task}"]`);
    if (activeBtn) activeBtn.classList.add('loading');
    showBanner('info', BUSY_SPIN + `<span>${esc(TASK_TEXT[task] || task)}，请稍候…</span>`);
    fetch('/api/run', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ task }) })
      .then((r) => r.json())
      .then((res) => {
        if (res.ok) {
          showBanner('ok', `✓ ${esc(res.message || '完成')}`);
          refreshLive().catch((err) => showBanner('err', `任务已完成，但刷新看板失败：${esc(err.message || err)}`));
        } else {
          showBanner('err', `✗ ${esc(res.message || '任务失败')}`);
        }
      })
      .catch((err) => showBanner('err', `✗ 请求失败：${esc(err.message || err)}`))
      .finally(() => {
        setActionBusy(false, 'task');
        if (activeBtn) activeBtn.classList.remove('loading');
      });
  }

  /* ============ 事件绑定 ============ */
  function bindEvents() {
    // 进入基金详情前记录当前页面的滚动位置；返回时恢复，而不是回到顶部
    let scrollRaf = 0;
    window.addEventListener('scroll', () => {
      if (activePage === 'fund' || scrollRaf) return;
      scrollRaf = requestAnimationFrame(() => {
        scrollRaf = 0;
        if (activePage !== 'fund') state.pageScroll[activePage] = window.scrollY;
      });
    }, { passive: true });
    document.addEventListener('click', (e) => {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const fundLink = e.target.closest('a[href^="#/fund/"]');
      if (fundLink && activePage !== 'fund') state.pageScroll[activePage] = window.scrollY;
    }, true);
    $$('#actions button').forEach((btn) => btn.addEventListener('click', () => runTask(btn.dataset.task)));
    $$('.pagetab').forEach((tab) => tab.addEventListener('click', () => {
      if (tab.dataset.page === activePage) {
        if (window.scrollY > 0) window.scrollTo({ top: 0, behavior: 'auto' });
        if (activePage === 'overview') drawNav();
        if (activePage === 'analysis') drawAnalysisCurve();
      }
    }));
    const pageTabs = $('#pageTabs');
    if (pageTabs) pageTabs.addEventListener('keydown', (e) => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
      const tabs = $$('.pagetab').filter((t) => !t.hidden && t.offsetParent !== null);
      if (!tabs.length) return;
      e.preventDefault();
      const idx = tabs.indexOf(document.activeElement);
      let nextIdx;
      if (e.key === 'Home') nextIdx = 0;
      else if (e.key === 'End') nextIdx = tabs.length - 1;
      else {
        const step = e.key === 'ArrowRight' ? 1 : -1;
        nextIdx = (Math.max(0, idx) + step + tabs.length) % tabs.length;
      }
      tabs[nextIdx].focus();
      goPage(tabs[nextIdx].dataset.page);
    });
    const txnForm = $('#txnForm');
    if (txnForm) txnForm.addEventListener('submit', submitTransaction);
    const txnKind = $('#txnKind');
    if (txnKind) txnKind.addEventListener('change', updateTxnHint);
    const txnCode = $('#txnCode');
    if (txnCode) txnCode.addEventListener('change', updateTxnHint);
    const txnBody = $('#txnListBody');
    if (txnBody) txnBody.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-void]');
      if (!btn || state.taskRunning) return;
      const txn = ((state.data && state.data.transactions) || []).find((t) => Number(t.id) === Number(btn.dataset.void));
      if (txn) voidTransaction(txn);
    });
    const dcaForm = $('#dcaForm');
    if (dcaForm) dcaForm.addEventListener('submit', submitDcaPlan);
    const dcaFreq = $('#dcaFrequency');
    if (dcaFreq) dcaFreq.addEventListener('change', updateDcaScheduleField);
    const dcaBody = $('#dcaPlanBody');
    if (dcaBody) dcaBody.addEventListener('click', (e) => {
      const btn = e.target.closest('button');
      if (!btn || state.taskRunning) return;
      const plans = (state.data && state.data.dca_plans) || [];
      if (btn.dataset.dcaEdit) {
        const plan = plans.find((p) => Number(p.id) === Number(btn.dataset.dcaEdit));
        if (plan) editDcaPlanAmount(plan);
      } else if (btn.dataset.dcaToggle) {
        const plan = plans.find((p) => Number(p.id) === Number(btn.dataset.dcaToggle));
        if (plan) toggleDcaPlan(plan);
      } else if (btn.dataset.dcaDisable) {
        const plan = plans.find((p) => Number(p.id) === Number(btn.dataset.dcaDisable));
        if (plan) disableDcaPlan(plan);
      }
    });
    const stratTypeFilters = $('#stratTypeFilters');
    if (stratTypeFilters) stratTypeFilters.addEventListener('click', (e) => {
      const b = e.target.closest('button[data-stype]');
      if (!b) return;
      state.stratTypeFilter = b.dataset.stype;
      syncFilterButtons('#stratTypeFilters', 'stype', state.stratTypeFilter);
      if (state.data) renderStrategies(state.data);
    });
    const stratActionFilters = $('#stratActionFilters');
    if (stratActionFilters) stratActionFilters.addEventListener('click', (e) => {
      const b = e.target.closest('button[data-saction]');
      if (!b) return;
      state.stratActionFilter = b.dataset.saction;
      syncFilterButtons('#stratActionFilters', 'saction', state.stratActionFilter);
      if (state.data) renderStrategies(state.data);
    });
    const holdingTypeFilters = $('#holdingTypeFilters');
    if (holdingTypeFilters) holdingTypeFilters.addEventListener('click', (e) => {
      const b = e.target.closest('button[data-htype]');
      if (!b) return;
      state.holdingTypeFilter = b.dataset.htype;
      syncFilterButtons('#holdingTypeFilters', 'htype', state.holdingTypeFilter);
      if (state.data) renderHoldings(state.data);
    });
    const stratList = $('#strategyList');
    if (stratList) stratList.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-reset-anchor]');
      if (!btn || state.taskRunning) return;
      const s = ((state.data && state.data.strategies) || []).find((x) => x.code === btn.dataset.resetAnchor);
      if (s) resetAnchor(s.code, s.name);
    });
    const holdingsBody = $('#holdingsBody');
    if (holdingsBody) holdingsBody.addEventListener('click', (e) => {
      if (e.target.closest('a, button, input, select')) return;
      const row = e.target.closest('tr[data-fund-code]');
      if (row) openFund(row.dataset.fundCode);
    });
    const fundDetailPage = $('#fundDetailPage');
    if (fundDetailPage) fundDetailPage.addEventListener('click', (e) => {
      const backLink = e.target.closest('a.fd-back');
      if (backLink) {
        // 从应用内进入详情时优先用历史回退，保留原列表筛选与滚动位置
        if (state.fundReturnFromApp && history.length > 1) {
          e.preventDefault();
          history.back();
        }
        return;
      }
      const overviewBtn = e.target.closest('button[data-fd-overview]');
      if (overviewBtn) { viewFundOnOverview(overviewBtn.dataset.fdOverview); return; }
      const anchorBtn = e.target.closest('button[data-reset-anchor]');
      if (!anchorBtn || state.taskRunning) return;
      const s = ((state.data && state.data.strategies) || []).find((x) => x.code === anchorBtn.dataset.resetAnchor);
      if (s) resetAnchor(s.code, s.name);
    });
    $('#holdingSearch').addEventListener('input', (e) => { state.holdingsQuery = e.target.value; if (state.data) renderHoldings(state.data); });
    $('#platformFilters').addEventListener('click', (e) => {
      const b = e.target.closest('button[data-platform]');
      if (!b) return;
      state.platformFilter = b.dataset.platform;
      if (state.data) { renderPlatformChips(state.data); renderHoldings(state.data); }
    });
    $$('.holdings th.sortable').forEach((th) => th.addEventListener('click', () => {
      const k = th.dataset.sort;
      if (state.sort.key === k) state.sort.dir *= -1; else state.sort = { key: k, dir: -1 };
      if (state.data) renderHoldings(state.data);
    }));
    $$('#radarFilters .fbtn').forEach((b) => b.addEventListener('click', () => {
      state.radarFilter = b.dataset.filter;
      $$('#radarFilters .fbtn').forEach((x) => x.classList.toggle('on', x === b));
      if (state.data) renderRadar(state.data);
    }));
    $('#fundSelect').addEventListener('change', (e) => loadNav(e.target.value, state.nav.days));
    $$('#rangeBtns button').forEach((b) => b.addEventListener('click', () => loadNav(state.nav.code, Number(b.dataset.days))));
    const cv = $('#navChart');
    cv.addEventListener('mousemove', onChartMove);
    cv.addEventListener('mouseleave', onChartLeave);
    const anaTabs = $('#anaPeriodTabs');
    if (anaTabs) anaTabs.addEventListener('click', (e) => {
      const b = e.target.closest('button[data-ana-period]');
      if (!b) return;
      state.anaPeriod = b.dataset.anaPeriod;
      state.anaHover = null;
      const tip = $('#anaTip'); if (tip) tip.style.display = 'none';
      if (state.data) renderAnalytics(state.data);
    });
    const anaCv = $('#anaChart');
    if (anaCv) {
      anaCv.addEventListener('mousemove', onAnaMove);
      anaCv.addEventListener('mouseleave', onAnaLeave);
    }
    const backupBtn = $('#backupBtn');
    if (backupBtn) backupBtn.addEventListener('click', downloadBackup);
    let rz;
    window.addEventListener('resize', () => {
      clearTimeout(rz);
      rz = setTimeout(() => {
        if (activePage === 'overview') drawNav();
        if (activePage === 'analysis') drawAnalysisCurve();
      }, 120);
    });
  }

  /* ============ 启动 ============ */
  function start() {
    initTheme();
    const dateEl = $('#txnDate');
    if (dateEl) { dateEl.max = todayStr(); dateEl.value = todayStr(); }
    const dcaStart = $('#dcaStartDate');
    if (dcaStart) { dcaStart.min = todayStr(); dcaStart.value = todayStr(); }
    const dcaEnd = $('#dcaEndDate');
    if (dcaEnd) dcaEnd.min = todayStr();
    updateDcaScheduleField();
    initPageRouting();
    bindEvents();
    if (IS_LIVE) {
      document.body.classList.add('live');
      refreshLive().catch((err) => showBanner('err', `页面加载失败：${esc(err.message || err)}`));
    } else {
      renderAll(boot);
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
