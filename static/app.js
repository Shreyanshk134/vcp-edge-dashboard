// VCP Edge — Local Stock Scanner, Backtest & Forward-Test SPA

const STATE = {
  activeView: 'scanner',
  scannerSub: 'stocks',
  activeScreen: 'all',
  activeSector: 'all',
  currentStocks: [],
  allBootstrap: null,
  modalSymbol: null,
  modalData: null,
  modalChart: null,
  btChart: null,
  selectedAlerts: new Set(),
  pollTimer: null,
};

function fmtInr(v) {
  if (v === null || v === undefined || isNaN(v)) return '—';
  const sign = v < 0 ? '-' : '';
  return sign + '₹' + Math.abs(Number(v)).toLocaleString('en-IN', { maximumFractionDigits: 2 });
}

function fmtPct(v) {
  if (v === null || v === undefined || isNaN(v)) return '—';
  const n = Number(v);
  return `${n >= 0 ? '+' : ''}${n.toFixed(2)}%`;
}

function toast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.display = 'block';
  clearTimeout(window._toastT);
  window._toastT = setTimeout(() => { el.style.display = 'none'; }, 3200);
}

async function api(url, opts = {}) {
  const res = await fetch(url, opts);
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || data.error || 'Request failed');
  return data;
}

function toggleTheme() {
  document.body.classList.toggle('dark');
  localStorage.setItem('vcp_theme', document.body.classList.contains('dark') ? 'dark' : 'light');
}

// ---------------- NAVIGATION ----------------
function switchView(view) {
  STATE.activeView = view;
  document.querySelectorAll('.nav-pill').forEach(b => b.classList.toggle('active', b.dataset.view === view));
  document.querySelectorAll('.view-section').forEach(s => s.classList.toggle('active', s.id === `view-${view}`));
  if (view === 'scanner') loadScannerStocks();
  else if (view === 'forward') loadForwardTests();
  else if (view === 'journal') loadJournal();
  else if (view === 'alerts') loadAlerts();
  else if (view === 'lockins') loadLockins();
  else if (view === 'ipos') loadIpos();
  else if (view === 'esm') loadEsm();
}

function switchScannerSub(sub) {
  STATE.scannerSub = sub;
  document.querySelectorAll('.subtab').forEach(b => b.classList.toggle('active', b.dataset.sub === sub));
  document.getElementById('sub-stocks').style.display = sub === 'stocks' ? 'block' : 'none';
  document.getElementById('sub-sectors').style.display = sub === 'sectors' ? 'block' : 'none';
  document.getElementById('sub-charts').style.display = sub === 'charts' ? 'block' : 'none';
  if (sub === 'sectors') loadSectors();
  if (sub === 'charts') renderChartGrid();
}

// ---------------- BOOTSTRAP ----------------
async function loadBootstrap() {
  try {
    const d = await api('/api/bootstrap');
    STATE.allBootstrap = d;

    const badge = document.getElementById('modeBadge');
    if (d.data_mode === 'live') {
      badge.textContent = 'LIVE NSE';
      badge.className = 'badge b-green';
    } else {
      badge.textContent = 'DEMO SEED (Click Update for Live NSE)';
      badge.className = 'badge b-amber';
    }
    document.getElementById('lastUpdateText').textContent =
      `As of ${d.as_of_date || '—'} · Last sync: ${d.last_update_at || 'Never'}`;
    document.getElementById('btnSched').textContent =
      d.scheduler.enabled ? `⏰ Auto: ${d.scheduler.time} IST` : '⏰ Auto: Off';

    const b = d.breadth;
    document.getElementById('breadthGrid').innerHTML = `
      <div class="breadth-box green">
        <div class="breadth-val">${b.advancing} / ${b.declining}</div>
        <div class="breadth-lbl">Advancing / Declining</div>
      </div>
      <div class="breadth-box blue">
        <div class="breadth-val">${b.pct_above_21ema}%</div>
        <div class="breadth-lbl">Above 21 EMA</div>
      </div>
      <div class="breadth-box blue">
        <div class="breadth-val">${b.pct_above_50sma}%</div>
        <div class="breadth-lbl">Above 50 SMA</div>
      </div>
      <div class="breadth-box amber">
        <div class="breadth-val">${b.new_52w_high}</div>
        <div class="breadth-lbl">At 52-Week High</div>
      </div>
      <div class="breadth-box purple">
        <div class="breadth-val">${b.within_5pct_52w}</div>
        <div class="breadth-lbl">Within 5% of 52W High</div>
      </div>
    `;

    // Pipeline & Stage summary
    document.getElementById('pipeBreakout').textContent = d.vcp_pipeline['Breakout'] || 0;
    document.getElementById('pipeReady').textContent = d.vcp_pipeline['Pivot Ready'] || 0;
    document.getElementById('pipeForming').textContent = d.vcp_pipeline['Forming'] || 0;
    document.getElementById('pipeClimbing').textContent = d.vcp_pipeline['Climbing'] || 0;
    const sc = d.stage_counts;
    document.getElementById('stageSummaryText').textContent =
      `Stages — S1: ${sc['1']} · S2: ${sc['2']} · S3: ${sc['3']} · S4: ${sc['4']}`;

    document.getElementById('cntAll').textContent = b.total;
    const screenKeys = [
      'vcp_all','vcp_pivot_ready','vcp_breakout','tight_base','ipo_base',
      'stage2_trend','emas_stacked','early_uptrend','rs_leaders','ema10_cross_20',
      'near_52w_high','high_52w_vol','multi_year_breakout','volume_expansion','strong_near_pivot','results_drift',
      'kiss_9ema','kiss_21ema','leader_dipped'
    ];
    screenKeys.forEach(k => {
      const el = document.getElementById(`cnt_${k}`);
      if (el) el.textContent = d.screen_counts[k] || 0;
    });

    if (d.update_status && d.update_status.running) {
      startUpdatePolling();
    }
  } catch (e) {
    toast('Bootstrap error: ' + e.message);
  }
}

// ---------------- LIVE DATA UPDATE ----------------
async function triggerLiveUpdate() {
  try {
    const res = await api('/api/update/live', { method: 'POST' });
    if (res.status === 'already_running') {
      toast('Data update already running...');
    } else {
      toast('Downloading live NSE daily data...');
    }
    startUpdatePolling();
  } catch (e) {
    toast('Update error: ' + e.message);
  }
}

function startUpdatePolling() {
  const banner = document.getElementById('updateBanner');
  banner.style.display = 'block';
  clearInterval(STATE.pollTimer);
  STATE.pollTimer = setInterval(async () => {
    try {
      const st = await api('/api/update/status');
      document.getElementById('updateMsg').textContent = st.message || 'Updating...';
      const pct = st.total > 0 ? Math.min(100, Math.round((st.progress / st.total) * 100)) : 20;
      document.getElementById('progressFill').style.width = pct + '%';
      document.getElementById('updateCounter').textContent = st.total > 0 ? `${st.progress} / ${st.total} (${pct}%)` : '';
      if (!st.running) {
        clearInterval(STATE.pollTimer);
        setTimeout(() => { banner.style.display = 'none'; }, 1800);
        await loadBootstrap();
        await loadScannerStocks();
        toast('Data & VCP Scanner updated!');
      }
    } catch (e) {
      clearInterval(STATE.pollTimer);
    }
  }, 1000);
}

// ---------------- SCANNER ----------------
function selectScreen(screenKey) {
  STATE.activeScreen = screenKey;
  STATE.activeSector = 'all';
  document.querySelectorAll('.screen-chip').forEach(c => c.classList.toggle('active', c.dataset.screen === screenKey));
  document.getElementById('btnAllStocks').classList.toggle('btn-primary', screenKey === 'all');
  loadScannerStocks();
}

function quickFilterVCP(vStage) {
  STATE.activeScreen = 'vcp_all';
  document.getElementById('fltVcpStage').value = vStage;
  document.querySelectorAll('.screen-chip').forEach(c => c.classList.toggle('active', c.dataset.screen === 'vcp_all'));
  loadScannerStocks();
}

function resetFilters() {
  STATE.activeScreen = 'all';
  STATE.activeSector = 'all';
  document.getElementById('fltStage').value = 'all';
  document.getElementById('fltVcpStage').value = 'all';
  document.getElementById('fltTurnover').value = '0';
  document.getElementById('fltMinRs').value = '0';
  document.getElementById('fltQuery').value = '';
  document.querySelectorAll('.screen-chip').forEach(c => c.classList.remove('active'));
  loadScannerStocks();
}

async function loadScannerStocks() {
  const qs = new URLSearchParams({
    screen: STATE.activeScreen,
    sector: STATE.activeSector,
    stage: document.getElementById('fltStage').value,
    vcp_stage: document.getElementById('fltVcpStage').value,
    min_turnover: document.getElementById('fltTurnover').value,
    min_rs: document.getElementById('fltMinRs').value || 0,
    sort_by: document.getElementById('fltSort').value,
    q: document.getElementById('fltQuery').value,
  });
  const data = await api('/api/scanner/stocks?' + qs.toString());
  STATE.currentStocks = data.stocks;
  document.getElementById('stockResultMeta').textContent =
    `Showing ${data.count} stocks` + (STATE.activeSector !== 'all' ? ` in ${STATE.activeSector}` : '');

  const tbody = document.getElementById('stocksTbody');
  if (!data.stocks.length) {
    tbody.innerHTML = '<tr><td colspan="10" style="text-align:center; padding:24px; color:var(--text-muted);">No stocks match these filters. Try resetting filters or selecting another screen.</td></tr>';
  } else {
    tbody.innerHTML = data.stocks.map(s => {
      const stageBadge = s.stage === 2 ? 'b-green' : (s.stage === 4 ? 'b-red' : (s.stage === 3 ? 'b-amber' : 'b-blue'));
      const vcpBadge = s.vcp_stage === 'Breakout' ? 'b-green'
        : (s.vcp_stage === 'Pivot Ready' ? 'b-amber'
        : (s.vcp_stage === 'Climbing' ? 'b-purple'
        : (s.vcp_stage === 'Forming' ? 'b-blue' : 'b-gray')));
      const depthsStr = (s.vcp_depths && s.vcp_depths.length) ? s.vcp_depths.map(d => `-${d}%`).join(' → ') : '—';
      const pivotStr = s.vcp_pivot ? `₹${s.vcp_pivot} <span class="${s.vcp_pct_to_pivot >= 0 ? 'pos' : ''}">(${fmtPct(s.vcp_pct_to_pivot)})</span>` : '—';
      return `
        <tr>
          <td class="clickable" onclick="openStockModal('${s.symbol}')">
            <strong style="color:var(--primary);">${s.symbol}</strong>
            <div style="font-size:11.5px; color:var(--text-muted);">${s.name} · ${s.sector}</div>
          </td>
          <td><strong>₹${Number(s.close).toLocaleString('en-IN')}</strong></td>
          <td class="${s.change_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(s.change_pct)}</td>
          <td><span class="badge ${s.rs_rating >= 80 ? 'b-green' : (s.rs_rating >= 60 ? 'b-blue' : 'b-gray')}">${s.rs_rating}</span></td>
          <td><span class="badge ${stageBadge}">S${s.stage} (${s.stage2_checks}/7)</span></td>
          <td>
            ${s.vcp_detected
              ? `<span class="badge ${vcpBadge}">${s.vcp_stage} · ${s.vcp_score}</span>
                 <div style="font-size:11px; color:var(--text-muted); margin-top:2px;">${depthsStr} (${s.vcp_base_days}d)</div>`
              : '<span style="color:var(--text-muted);">—</span>'}
          </td>
          <td style="font-size:12px;">${pivotStr}</td>
          <td style="font-size:12px;">${s.vcp_atr_ratio ?? '—'} · ${s.vcp_vol_dryup ?? '—'}</td>
          <td><span class="${s.vol_ratio >= 1.5 ? 'pos' : ''}">${s.vol_ratio}×</span></td>
          <td style="white-space:nowrap;">
            <button class="btn btn-sm" onclick="openStockModal('${s.symbol}')">📊 Chart</button>
            <button class="btn btn-sm" onclick="toggleWatchlist('${s.symbol}')">${s.in_watchlist ? '★' : '☆'}</button>
          </td>
        </tr>
      `;
    }).join('');
  }

  if (STATE.scannerSub === 'charts') renderChartGrid();
}

async function loadSectors() {
  const data = await api('/api/scanner/sectors');
  const tbody = document.getElementById('sectorsTbody');
  tbody.innerHTML = data.sectors.map(s => `
    <tr>
      <td class="clickable" onclick="filterBySector('${s.name.replace(/'/g, "\'")}')"><strong style="color:var(--primary);">${s.name}</strong></td>
      <td>${s.stocks}</td>
      <td><span class="badge ${s.strength >= 75 ? 'b-green' : (s.strength >= 55 ? 'b-blue' : 'b-gray')}">${s.strength}</span></td>
      <td><strong>${s.median_rs}</strong></td>
      <td>${s.pct_above_50sma}%</td>
      <td><span class="badge b-amber">${s.vcp_count}</span></td>
      <td class="${s.ret_1w >= 0 ? 'pos' : 'neg'}">${fmtPct(s.ret_1w)}</td>
      <td class="${s.ret_1m >= 0 ? 'pos' : 'neg'}">${fmtPct(s.ret_1m)}</td>
      <td class="${s.ret_3m >= 0 ? 'pos' : 'neg'}">${fmtPct(s.ret_3m)}</td>
      <td style="font-size:12px;">
        ${s.leaders.map(l => `<span class="badge b-gray clickable" style="margin:1px;" onclick="openStockModal('${l.symbol}')">${l.symbol} ${l.rs_rating}</span>`).join('')}
      </td>
    </tr>
  `).join('');
}

function filterBySector(sectorName) {
  STATE.activeSector = sectorName;
  switchScannerSub('stocks');
  loadScannerStocks();
}

async function renderChartGrid() {
  const box = document.getElementById('chartGridContainer');
  const subset = STATE.currentStocks.slice(0, 12);
  if (!subset.length) {
    box.innerHTML = '<div style="color:var(--text-muted); padding:20px;">No stocks in current filter.</div>';
    return;
  }
  box.innerHTML = subset.map(s => `
    <div class="mini-chart-card">
      <div class="mini-chart-hdr">
        <div>
          <strong class="clickable" style="color:var(--primary);" onclick="openStockModal('${s.symbol}')">${s.symbol}</strong>
          <span class="${s.change_pct >= 0 ? 'pos' : 'neg'}" style="font-size:12px; margin-left:6px;">${fmtPct(s.change_pct)}</span>
          <span class="badge b-blue" style="margin-left:4px;">RS ${s.rs_rating}</span>
          ${s.vcp_detected ? `<span class="badge b-amber" style="margin-left:4px;">${s.vcp_stage}</span>` : ''}
        </div>
        <button class="btn btn-sm" onclick="openStockModal('${s.symbol}')">Full Chart & Checklist</button>
      </div>
      <div id="mini_chart_${s.symbol}" class="mini-chart-box"></div>
    </div>
  `).join('');

  for (const s of subset) {
    try {
      const detail = await api(`/api/stock/${encodeURIComponent(s.symbol)}?bars=110`);
      const el = document.getElementById(`mini_chart_${s.symbol}`);
      if (el && window.LightweightCharts) {
        drawLightweightChart(el, detail, true);
      }
    } catch (e) {}
  }
}

function copySymbols() {
  const text = STATE.currentStocks.map(s => `NSE:${s.symbol}`).join(',');
  navigator.clipboard.writeText(text);
  toast(`Copied ${STATE.currentStocks.length} TradingView symbols!`);
}

// ---------------- STOCK DETAIL MODAL & CHART ----------------
function drawLightweightChart(container, detail, compact = false) {
  container.innerHTML = '';
  const isDark = document.body.classList.contains('dark');
  const chart = LightweightCharts.createChart(container, {
    width: container.clientWidth,
    height: container.clientHeight || (compact ? 220 : 370),
    layout: {
      background: { color: isDark ? '#141c19' : '#ffffff' },
      textColor: isDark ? '#93a39b' : '#4b5563',
    },
    grid: {
      vertLines: { color: isDark ? '#1f2d28' : '#f1f5f9' },
      horzLines: { color: isDark ? '#1f2d28' : '#f1f5f9' },
    },
    rightPriceScale: { borderColor: isDark ? '#26352f' : '#e2e8e4' },
    timeScale: { borderColor: isDark ? '#26352f' : '#e2e8e4' },
  });

  const candles = detail.candles || [];
  const cs = chart.addCandlestickSeries({
    upColor: '#0d9458', downColor: '#dc2626',
    borderUpColor: '#0d9458', borderDownColor: '#dc2626',
    wickUpColor: '#0d9458', wickDownColor: '#dc2626',
  });
  cs.setData(candles.map(c => ({ time: c.date, open: c.open, high: c.high, low: c.low, close: c.close })));

  // Volume histogram
  const vs = chart.addHistogramSeries({
    priceFormat: { type: 'volume' },
    priceScaleId: '',
  });
  vs.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
  vs.setData(candles.map(c => ({
    time: c.date,
    value: c.volume,
    color: c.close >= c.open ? 'rgba(13,148,88,0.28)' : 'rgba(220,38,38,0.28)',
  })));

  const addLine = (key, color, width = 1.5) => {
    const pts = candles.filter(c => c[key] !== null).map(c => ({ time: c.date, value: c[key] }));
    if (pts.length) {
      const ls = chart.addLineSeries({ color, lineWidth: width, priceLineVisible: false, lastValueVisible: false });
      ls.setData(pts);
    }
  };
  if (!compact) addLine('ema9', '#f59e0b', 1.2);
  addLine('ema21', '#3b82f6', 1.5);
  addLine('sma50', '#10b981', 1.6);
  if (!compact) addLine('sma200', '#ef4444', 1.6);

  // VCP Pivot Price Line
  if (detail.scan && detail.scan.vcp_pivot) {
    cs.createPriceLine({
      price: Number(detail.scan.vcp_pivot),
      color: '#8b5cf6',
      lineWidth: 2,
      lineStyle: LightweightCharts.LineStyle.Dashed,
      axisLabelVisible: true,
      title: 'VCP Pivot',
    });
  }

  chart.timeScale().fitContent();
  return chart;
}

async function openStockModal(symbol) {
  try {
    const d = await api(`/api/stock/${encodeURIComponent(symbol)}?bars=240`);
    STATE.modalSymbol = d.symbol;
    STATE.modalData = d;
    const sc = d.scan || {};

    document.getElementById('mTitle').innerHTML =
      `${d.symbol} <span style="font-weight:500; font-size:15px; color:var(--text-muted);">${d.meta.name}</span>`;
    document.getElementById('mSub').innerHTML =
      `${d.meta.sector} · ${d.meta.industry} · Close: <strong>₹${sc.close}</strong> (<span class="${sc.change_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(sc.change_pct)}</span>) · RS <strong>${sc.rs_rating}</strong> · ${sc.stage_label || ''}`;
    document.getElementById('mBtnWatchlist').textContent = d.in_watchlist ? '★ In Watchlist' : '☆ Watchlist';
    document.getElementById('mLinkTV').href = `https://www.tradingview.com/chart/?symbol=NSE:${encodeURIComponent(d.symbol)}`;
    document.getElementById('mLinkScreener').href = `https://www.screener.in/company/${encodeURIComponent(d.symbol)}/`;

    // VCP Readout
    const depths = (sc.vcp_depths || []).map((v, i) => `T${i+1}: -${v}%`).join(' → ') || 'None detected';
    document.getElementById('mVcpReadout').innerHTML = `
      <div class="checklist-item"><span>Market Stage</span><strong>${sc.stage_label || '—'}</strong></div>
      <div class="checklist-item"><span>VCP Status</span><strong>${sc.vcp_stage || 'None'} ${sc.vcp_score ? `(Score ${sc.vcp_score}/100)` : ''}</strong></div>
      <div class="checklist-item"><span>Contractions</span><strong>${depths}</strong></div>
      <div class="checklist-item"><span>Base Pivot</span><strong>${sc.vcp_pivot ? `₹${sc.vcp_pivot} (${fmtPct(sc.vcp_pct_to_pivot)})` : '—'}</strong></div>
      <div class="checklist-item"><span>ATR5 / ATR50 Ratio</span><strong>${sc.vcp_atr_ratio ?? '—'} (&lt;0.80 = calm)</strong></div>
      <div class="checklist-item"><span>Volume Dry-Up (5D/50D)</span><strong>${sc.vcp_vol_dryup ?? '—'} (&lt;0.70 = dry)</strong></div>
      <div class="checklist-item"><span>Median Daily Turnover</span><strong>₹${sc.turnover_cr ?? 0} Cr</strong></div>
    `;

    // 7-Check Stage 2 Checklist
    const det = sc.stage2_details || {};
    const labels = [
      ['price_above_150_200', 'Price > 150 SMA & 200 SMA'],
      ['sma150_above_200', '150 SMA > 200 SMA'],
      ['sma200_rising', '200 SMA rising (≥ 20 days)'],
      ['sma50_above_150_200', '50 SMA > 150 SMA & 200 SMA'],
      ['price_above_50', 'Price > 50 SMA'],
      ['above_52w_low_25pct', 'Price ≥ 25% above 52W Low'],
      ['within_52w_high_25pct', 'Price within 25% of 52W High'],
      ['rs_above_70', 'RS Rating ≥ 70'],
    ];
    document.getElementById('mChecklist').innerHTML = labels.map(([k, txt]) => `
      <div class="checklist-item">
        <span>${txt}</span>
        <span>${det[k] ? '✅' : '❌'}</span>
      </div>
    `).join('');

    // Peers
    document.getElementById('mPeers').innerHTML = (d.peers || []).length
      ? d.peers.map(p => `
        <div class="checklist-item clickable" onclick="openStockModal('${p.symbol}')">
          <span><strong>${p.symbol}</strong> <span style="color:var(--text-muted);">${p.vcp_stage !== 'None' ? '· ' + p.vcp_stage : ''}</span></span>
          <span>RS ${p.rs_rating} · <span class="${p.change_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(p.change_pct)}</span></span>
        </div>
      `).join('')
      : '<div style="color:var(--text-muted);">No peers in database.</div>';

    // Risk Calculator defaults
    const entryVal = sc.vcp_pivot && sc.vcp_pivot > sc.close ? sc.vcp_pivot : sc.close;
    document.getElementById('rcEntry').value = Number(entryVal).toFixed(2);
    document.getElementById('rcStop').value = (Number(entryVal) * 0.93).toFixed(2);
    calcRisk();

    document.getElementById('stockModal').classList.add('open');
    setTimeout(() => {
      if (window.LightweightCharts) {
        STATE.modalChart = drawLightweightChart(document.getElementById('modalChart'), d, false);
      }
    }, 60);
  } catch (e) {
    toast('Failed to open stock: ' + e.message);
  }
}

function closeStockModal() {
  document.getElementById('stockModal').classList.remove('open');
}

function calcRisk() {
  const cap = Number(document.getElementById('rcCap').value) || 0;
  const riskPct = Number(document.getElementById('rcRisk').value) || 1;
  const entry = Number(document.getElementById('rcEntry').value) || 0;
  const stop = Number(document.getElementById('rcStop').value) || 0;
  const rps = entry - stop;
  if (rps <= 0 || entry <= 0) {
    document.getElementById('rcOutput').textContent = 'Stop price must be below entry price.';
    return;
  }
  const riskAmt = cap * (riskPct / 100);
  const qty = Math.floor(riskAmt / rps);
  const posVal = qty * entry;
  const posPct = cap > 0 ? (posVal / cap) * 100 : 0;
  const t2r = entry + 2 * rps;
  const t3r = entry + 3 * rps;
  document.getElementById('rcOutput').innerHTML =
    `Buy <strong>${qty} shares</strong> (${fmtInr(posVal)} = ${posPct.toFixed(1)}% of cap) · Risk: ${fmtInr(riskAmt)} (${((rps/entry)*100).toFixed(1)}% stop) · 2R: ₹${t2r.toFixed(1)} · 3R: ₹${t3r.toFixed(1)}`;
}

async function toggleModalWatchlist() {
  if (!STATE.modalSymbol) return;
  const r = await toggleWatchlist(STATE.modalSymbol);
  document.getElementById('mBtnWatchlist').textContent = r.status === 'added' ? '★ In Watchlist' : '☆ Watchlist';
}

async function enrollModalForwardTest() {
  if (!STATE.modalSymbol) return;
  const entry = Number(document.getElementById('rcEntry').value) || undefined;
  const stop = Number(document.getElementById('rcStop').value) || undefined;
  const res = await api('/api/forward-tests/enroll', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      symbol: STATE.modalSymbol,
      strategy: 'Manual VCP Forward Test',
      entry_price: entry,
      stop_loss: stop,
      trailing_ma: 'EMA21',
      capital: 100000,
    }),
  });
  toast(res.status === 'exists' ? `${STATE.modalSymbol} is already in active Forward Test!` : `Started Forward Test for ${STATE.modalSymbol}!`);
}

// ---------------- VCP BACKTESTER ----------------
async function runBacktest() {
  const btn = document.getElementById('btnRunBt');
  btn.disabled = true;
  btn.textContent = '⏳ Simulating...';
  try {
    const payload = {
      screen: document.getElementById('btScreen').value,
      start_date: document.getElementById('btStart').value,
      end_date: document.getElementById('btEnd').value,
      entry_mode: document.getElementById('btEntryMode').value,
      stop_pct: Number(document.getElementById('btStopPct').value),
      stop_ref: document.getElementById('btStopRef').value,
      trailing_ma: document.getElementById('btTrailMa').value,
      exit_timing: document.getElementById('btExitTiming').value,
      cost_pct: Number(document.getElementById('btCostPct').value),
      initial_capital: Number(document.getElementById('btCapital').value),
      max_positions: Number(document.getElementById('btMaxPos').value),
      sizing_mode: document.getElementById('btSizing').value,
      risk_per_trade_pct: Number(document.getElementById('btRiskPct').value),
      max_pos_cap_pct: Number(document.getElementById('btCapPct').value),
      min_rs: Number(document.getElementById('btMinRs').value),
      min_vol_mult: Number(document.getElementById('btMinVol').value),
    };
    const res = await api('/api/backtest/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (res.error) { toast(res.error); return; }

    const s = res.summary;
    document.getElementById('btPeriodBadge').textContent = `${res.period.start} → ${res.period.end} (${res.period.trading_days}d)`;
    document.getElementById('btKpiGrid').innerHTML = `
      <div class="breadth-box ${s.total_return_pct >= 0 ? 'green' : ''}">
        <div class="breadth-val ${s.total_return_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(s.total_return_pct)}</div>
        <div class="breadth-lbl">Total Return (${fmtInr(s.final_equity)})</div>
      </div>
      <div class="breadth-box blue">
        <div class="breadth-val">${fmtPct(s.cagr_pct)}</div>
        <div class="breadth-lbl">CAGR</div>
      </div>
      <div class="breadth-box">
        <div class="breadth-val neg">${s.max_drawdown_pct}%</div>
        <div class="breadth-lbl">Max Drawdown</div>
      </div>
      <div class="breadth-box amber">
        <div class="breadth-val">${s.win_rate_pct}%</div>
        <div class="breadth-lbl">Win Rate (${s.total_trades} trades)</div>
      </div>
      <div class="breadth-box purple">
        <div class="breadth-val">${s.profit_factor} · ${s.expectancy_r}R</div>
        <div class="breadth-lbl">Profit Factor · Expectancy</div>
      </div>
      <div class="breadth-box">
        <div class="breadth-val">${s.avg_hold_days}d</div>
        <div class="breadth-lbl">Avg Win ${fmtPct(s.avg_win_pct)} / Loss ${fmtPct(s.avg_loss_pct)}</div>
      </div>
    `;

    // Equity Curve Chart
    const el = document.getElementById('btEquityChart');
    el.innerHTML = '';
    if (window.LightweightCharts && res.equity_curve.length) {
      const isDark = document.body.classList.contains('dark');
      const ch = LightweightCharts.createChart(el, {
        width: el.clientWidth, height: 290,
        layout: { background: { color: isDark ? '#141c19' : '#ffffff' }, textColor: isDark ? '#93a39b' : '#4b5563' },
        grid: { vertLines: { color: isDark ? '#1f2d28' : '#f1f5f9' }, horzLines: { color: isDark ? '#1f2d28' : '#f1f5f9' } },
      });
      const eqSeries = ch.addAreaSeries({
        lineColor: '#0f5c41', topColor: 'rgba(15,92,65,0.28)', bottomColor: 'rgba(15,92,65,0.02)', lineWidth: 2,
      });
      eqSeries.setData(res.equity_curve.map(p => ({ time: p.date, value: p.equity })));
      const bmSeries = ch.addLineSeries({ color: '#94a3b8', lineWidth: 1.5, lineStyle: LightweightCharts.LineStyle.Dashed });
      bmSeries.setData(res.equity_curve.map(p => ({ time: p.date, value: p.benchmark })));
      ch.timeScale().fitContent();
    }

    document.getElementById('btTradeCount').textContent = res.trades.length;
    document.getElementById('btTradesTbody').innerHTML = res.trades.map(t => `
      <tr class="clickable" onclick="openStockModal('${t.symbol}')">
        <td><strong style="color:var(--primary);">${t.symbol}</strong></td>
        <td>${t.rs_at_entry}</td>
        <td>${t.entry_date}</td>
        <td>₹${t.entry_price}</td>
        <td>${t.exit_date}</td>
        <td>₹${t.exit_price}</td>
        <td>${t.qty}</td>
        <td class="${t.pnl_inr >= 0 ? 'pos' : 'neg'}">${fmtInr(t.pnl_inr)}</td>
        <td class="${t.pnl_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(t.pnl_pct)}</td>
        <td><strong>${t.r_multiple}R</strong></td>
        <td>${t.hold_days}</td>
        <td><span class="badge b-gray">${t.exit_reason}</span></td>
      </tr>
    `).join('') || '<tr><td colspan="12" style="text-align:center; padding:20px;">No trades triggered under these rules. Try lowering Min RS or Min Vol.</td></tr>';
  } catch (e) {
    toast('Backtest failed: ' + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = '▶ Run VCP Backtest';
  }
}

// ---------------- FORWARD TESTER ----------------
async function loadForwardTests() {
  const d = await api('/api/forward-tests');
  const s = d.summary;
  document.getElementById('ftAutoEnroll').checked = d.config.auto_enroll;
  document.getElementById('ftCap').value = d.config.capital_per_trade;
  document.getElementById('ftStop').value = d.config.stop_pct;
  document.getElementById('ftTrailMa').value = d.config.trailing_ma;

  document.getElementById('ftKpiGrid').innerHTML = `
    <div class="breadth-box green"><div class="breadth-val">${s.open_count} / ${s.closed_count}</div><div class="breadth-lbl">Open / Closed Paper Trades</div></div>
    <div class="breadth-box blue"><div class="breadth-val ${s.total_pnl_inr >= 0 ? 'pos' : 'neg'}">${fmtInr(s.total_pnl_inr)}</div><div class="breadth-lbl">Total Forward P&L</div></div>
    <div class="breadth-box amber"><div class="breadth-val">${s.win_rate_pct}%</div><div class="breadth-lbl">Closed Win Rate</div></div>
    <div class="breadth-box purple"><div class="breadth-val">${s.avg_r}R</div><div class="breadth-lbl">Average R-Multiple</div></div>
  `;

  document.getElementById('ftTbody').innerHTML = d.trades.map(t => `
    <tr>
      <td class="clickable" onclick="openStockModal('${t.symbol}')"><strong style="color:var(--primary);">${t.symbol}</strong></td>
      <td style="font-size:12px;">${t.strategy}</td>
      <td><span class="badge ${t.status === 'OPEN' ? 'b-green' : 'b-gray'}">${t.status}${t.exit_reason ? ' · ' + t.exit_reason : ''}</span></td>
      <td>${t.entry_date}</td>
      <td>₹${t.entry_price}</td>
      <td>₹${t.exit_price || t.current_price}</td>
      <td>₹${t.stop_loss}</td>
      <td>${t.trailing_ma}</td>
      <td class="${t.pnl_inr >= 0 ? 'pos' : 'neg'}">${fmtInr(t.pnl_inr)} (${fmtPct(t.pnl_pct)})</td>
      <td><strong>${t.r_multiple}R</strong></td>
      <td style="font-size:12px;"><span class="pos">+${t.mfe_pct}%</span> / <span class="neg">${t.mae_pct}%</span></td>
      <td>${t.days_held}d</td>
      <td style="white-space:nowrap;">
        ${t.status === 'OPEN' ? `<button class="btn btn-sm" onclick="closeForwardTrade(${t.id})">Close</button>` : ''}
        <button class="btn btn-sm btn-danger" onclick="deleteForwardTrade(${t.id})">✕</button>
      </td>
    </tr>
  `).join('') || '<tr><td colspan="13" style="text-align:center; padding:24px; color:var(--text-muted);">No forward tests yet. Click "Sync MTM & Auto-Enroll" or open any stock chart and click "Start Forward Test".</td></tr>';
}

async function saveForwardConfig() {
  await api('/api/forward-tests/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      auto_enroll: document.getElementById('ftAutoEnroll').checked,
      capital_per_trade: Number(document.getElementById('ftCap').value),
      stop_pct: Number(document.getElementById('ftStop').value),
      trailing_ma: document.getElementById('ftTrailMa').value,
    }),
  });
  toast('Forward-test rules saved!');
}

async function syncForwardNow() {
  const res = await api('/api/forward-tests/sync', { method: 'POST' });
  toast(`Synced: ${res.updated} updated, ${res.closed} closed, ${res.auto_enrolled} newly enrolled`);
  loadForwardTests();
}

async function closeForwardTrade(id) {
  await api(`/api/forward-tests/close/${id}`, { method: 'POST' });
  loadForwardTests();
}

async function deleteForwardTrade(id) {
  await api(`/api/forward-tests/${id}`, { method: 'DELETE' });
  loadForwardTests();
}

// ---------------- TRADE JOURNAL ----------------
async function loadJournal() {
  const d = await api('/api/journal');
  const s = d.summary;
  document.getElementById('journalKpiGrid').innerHTML = `
    <div class="breadth-box ${s.total_pnl_inr >= 0 ? 'green' : ''}"><div class="breadth-val ${s.total_pnl_inr >= 0 ? 'pos' : 'neg'}">${fmtInr(s.total_pnl_inr)}</div><div class="breadth-lbl">Realized P&L</div></div>
    <div class="breadth-box blue"><div class="breadth-val">${s.win_rate_pct}%</div><div class="breadth-lbl">Win Rate (${s.closed_trades} closed)</div></div>
    <div class="breadth-box amber"><div class="breadth-val">${s.profit_factor}</div><div class="breadth-lbl">Profit Factor</div></div>
    <div class="breadth-box purple"><div class="breadth-val">${fmtInr(s.avg_win_inr)} / ${fmtInr(s.avg_loss_inr)}</div><div class="breadth-lbl">Avg Win / Avg Loss</div></div>
  `;

  document.getElementById('journalTbody').innerHTML = d.trades.map(t => `
    <tr>
      <td><strong>${t.symbol}</strong></td>
      <td>${t.side}</td>
      <td>${t.entry_date}<br><small>₹${t.entry_price}</small></td>
      <td>${t.exit_date || '—'}<br><small>${t.exit_price ? '₹' + t.exit_price : 'OPEN'}</small></td>
      <td>${t.qty}</td>
      <td class="${t.pnl_inr >= 0 ? 'pos' : 'neg'}">${fmtInr(t.pnl_inr)}</td>
      <td class="${t.pnl_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(t.pnl_pct)}</td>
      <td><span class="badge b-blue">${t.setup}</span></td>
      <td>${t.emotion}</td>
      <td>${t.mistake}</td>
      <td><span class="badge ${t.status === 'OPEN' ? 'b-green' : 'b-gray'}">${t.status}</span></td>
      <td><button class="btn btn-sm btn-danger" onclick="delJournal(${t.id})">✕</button></td>
    </tr>
  `).join('') || '<tr><td colspan="12" style="text-align:center; padding:24px; color:var(--text-muted);">No trades logged yet. Upload your broker CSV or add manually.</td></tr>';
}

async function uploadTradebookCsv(input) {
  if (!input.files.length) return;
  const fd = new FormData();
  fd.append('file', input.files[0]);
  const res = await api('/api/journal/upload-csv', { method: 'POST', body: fd });
  if (res.status === 'ok') {
    toast(`Imported ${res.imported_count} trades from CSV!`);
    loadJournal();
  } else {
    toast(res.error || 'CSV import failed');
  }
  input.value = '';
}

async function delJournal(id) {
  await api(`/api/journal/${id}`, { method: 'DELETE' });
  loadJournal();
}

function openAddJournalModal() {
  openFormModal('Add Trade to Journal', `
    <div class="bt-row-2">
      <div class="bt-form-group"><label>Symbol</label><input id="jSym" placeholder="HAL" /></div>
      <div class="bt-form-group"><label>Side</label><select id="jSide"><option>LONG</option><option>SHORT</option></select></div>
    </div>
    <div class="bt-row-2">
      <div class="bt-form-group"><label>Entry Date</label><input id="jEDate" type="date" value="${new Date().toISOString().slice(0,10)}" /></div>
      <div class="bt-form-group"><label>Exit Date (optional)</label><input id="jXDate" type="date" /></div>
    </div>
    <div class="bt-row-2">
      <div class="bt-form-group"><label>Entry Price ₹</label><input id="jEPx" type="number" step="0.05" /></div>
      <div class="bt-form-group"><label>Exit Price ₹ (blank=OPEN)</label><input id="jXPx" type="number" step="0.05" /></div>
    </div>
    <div class="bt-row-2">
      <div class="bt-form-group"><label>Quantity</label><input id="jQty" type="number" value="50" /></div>
      <div class="bt-form-group"><label>Setup</label><select id="jSetup"><option>VCP</option><option>Stage 2 Breakout</option><option>9/21 EMA Pullback</option><option>Multi-Year BO</option><option>EP / PEAD</option></select></div>
    </div>
    <div class="bt-row-2">
      <div class="bt-form-group"><label>Emotion</label><select id="jEmo"><option>Calm</option><option>Confident</option><option>FOMO</option><option>Anxious</option></select></div>
      <div class="bt-form-group"><label>Mistake</label><select id="jMis"><option>None</option><option>Chased Extended</option><option>Early Exit</option><option>Moved Stop</option><option>Oversized</option></select></div>
    </div>
    <div class="bt-form-group"><label>Notes</label><input id="jNotes" placeholder="Why did you take this trade?" /></div>
    <button class="btn btn-primary" style="width:100%; justify-content:center;" onclick="submitJournal()">Save Trade</button>
  `);
}

async function submitJournal() {
  const xpx = document.getElementById('jXPx').value;
  await api('/api/journal/add', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      symbol: document.getElementById('jSym').value,
      side: document.getElementById('jSide').value,
      entry_date: document.getElementById('jEDate').value,
      exit_date: document.getElementById('jXDate').value || null,
      entry_price: Number(document.getElementById('jEPx').value),
      exit_price: xpx ? Number(xpx) : null,
      qty: Number(document.getElementById('jQty').value),
      setup: document.getElementById('jSetup').value,
      emotion: document.getElementById('jEmo').value,
      mistake: document.getElementById('jMis').value,
      notes: document.getElementById('jNotes').value,
    }),
  });
  closeFormModal();
  toast('Trade logged!');
  loadJournal();
}

// ---------------- ALERTS & WATCHLIST ----------------
async function loadAlerts() {
  const d = await api('/api/alerts/config');
  STATE.selectedAlerts = new Set(d.selected_alerts);
  document.getElementById('alBotToken').value = d.telegram_bot_token;
  document.getElementById('alChatId').value = d.telegram_chat_id;
  document.getElementById('alFyersId').value = d.fyers_client_id;
  document.getElementById('alFyersTok').value = d.fyers_access_token;
  document.getElementById('alPaused').checked = d.alerts_paused;
  document.getElementById('selectedAlertCnt').textContent = STATE.selectedAlerts.size;

  document.getElementById('alertsGrid').innerHTML = d.definitions.map(a => `
    <div class="alert-card ${STATE.selectedAlerts.has(a.id) ? 'selected' : ''}" onclick="toggleAlertType('${a.id}', this)">
      <div class="alert-card-title">${a.icon} ${a.name}</div>
      <div class="alert-card-desc">${a.desc}</div>
    </div>
  `).join('');

  document.getElementById('wlCount').textContent = d.watchlist.length;
  document.getElementById('wlTbody').innerHTML = d.watchlist.map(w => `
    <tr>
      <td class="clickable" onclick="openStockModal('${w.symbol}')"><strong style="color:var(--primary);">${w.symbol}</strong></td>
      <td>${w.name || '—'}</td>
      <td>${w.close ? '₹' + w.close : '—'}</td>
      <td class="${(w.change_pct || 0) >= 0 ? 'pos' : 'neg'}">${w.change_pct !== null ? fmtPct(w.change_pct) : '—'}</td>
      <td>${w.rs_rating || '—'}</td>
      <td>${w.vcp_stage || '—'}</td>
      <td><button class="btn btn-sm btn-danger" onclick="toggleWatchlist('${w.symbol}').then(loadAlerts)">Remove</button></td>
    </tr>
  `).join('') || '<tr><td colspan="7" style="text-align:center; padding:18px; color:var(--text-muted);">Watchlist is empty. Star any stock in the scanner or add a symbol above.</td></tr>';

  document.getElementById('alertLogsTbody').innerHTML = d.logs.map(l => `
    <tr>
      <td style="white-space:nowrap; font-size:12px;">${l.timestamp}</td>
      <td><strong>${l.symbol}</strong></td>
      <td><span class="badge b-blue">${l.alert_type}</span></td>
      <td>${l.message}</td>
      <td>${l.sent_telegram ? '✅ Sent' : 'Local Only'}</td>
    </tr>
  `).join('') || '<tr><td colspan="5" style="text-align:center; padding:16px; color:var(--text-muted);">No alerts triggered yet.</td></tr>';
}

function toggleAlertType(id, el) {
  if (STATE.selectedAlerts.has(id)) {
    STATE.selectedAlerts.delete(id);
    el.classList.remove('selected');
  } else {
    STATE.selectedAlerts.add(id);
    el.classList.add('selected');
  }
  document.getElementById('selectedAlertCnt').textContent = STATE.selectedAlerts.size;
}

async function saveAlertsConfig() {
  await api('/api/alerts/save', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      selected_alerts: Array.from(STATE.selectedAlerts),
      telegram_bot_token: document.getElementById('alBotToken').value,
      telegram_chat_id: document.getElementById('alChatId').value,
      fyers_client_id: document.getElementById('alFyersId').value,
      fyers_access_token: document.getElementById('alFyersTok').value,
      alerts_paused: document.getElementById('alPaused').checked,
    }),
  });
  toast('Alert settings & Telegram config saved!');
}

async function testTelegram() {
  await saveAlertsConfig();
  const res = await api('/api/alerts/test-telegram', { method: 'POST' });
  toast(res.ok ? 'Telegram test message sent!' : ('Telegram error: ' + (res.error || 'Check Bot Token & Chat ID')));
}

async function checkAlertsNow() {
  const res = await api('/api/alerts/check-now', { method: 'POST' });
  toast(`Checked ${res.checked || 0} stocks · ${(res.triggered || []).length} alerts triggered.`);
  loadAlerts();
}

async function toggleWatchlist(symbol) {
  const r = await api('/api/watchlist/toggle', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ symbol }),
  });
  toast(r.status === 'added' ? `Added ${symbol} to Watchlist` : `Removed ${symbol} from Watchlist`);
  if (STATE.activeView === 'scanner') loadScannerStocks();
  return r;
}

async function addWatchlistFromInput() {
  const inp = document.getElementById('wlAddInput');
  const sym = inp.value.trim().toUpperCase();
  if (!sym) return;
  await toggleWatchlist(sym);
  inp.value = '';
  loadAlerts();
}

// ---------------- LOCK-INS, IPOS, ESM ----------------
async function loadLockins() {
  const d = await api('/api/lockins');
  document.getElementById('lockinsTbody').innerHTML = d.lockins.map(l => `
    <tr>
      <td><strong>${l.company}</strong> <small style="color:var(--text-muted);">${l.symbol || ''}</small></td>
      <td><span class="badge b-gray">${l.board}</span></td>
      <td><strong>${l.unlock_date}</strong></td>
      <td>${l.lockin_type}</td>
      <td>${l.pct_company}%</td>
      <td>₹${l.value_cr} Cr</td>
      <td>${l.days_of_volume}d</td>
      <td class="${l.vs_issue_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(l.vs_issue_pct)}</td>
      <td><button class="btn btn-sm btn-danger" onclick="api('/api/lockins/${l.id}',{method:'DELETE'}).then(loadLockins)">✕</button></td>
    </tr>
  `).join('');
}

async function loadIpos() {
  const d = await api('/api/ipos');
  document.getElementById('iposTbody').innerHTML = d.ipos.map(i => `
    <tr>
      <td><strong>${i.company}</strong></td>
      <td><span class="badge b-gray">${i.board}</span></td>
      <td><span class="badge ${i.status === 'Open' ? 'b-green' : 'b-blue'}">${i.status}</span></td>
      <td style="font-size:12px;">${i.open_date || '—'} → ${i.close_date || '—'}</td>
      <td>${i.price_band || 'TBA'}</td>
      <td>₹${i.issue_size_cr} Cr</td>
      <td>${i.subscription_x}×</td>
      <td>${i.drhp_date || '—'}</td>
      <td style="font-size:12px; color:var(--text-muted);">${i.notes || ''}</td>
      <td><button class="btn btn-sm btn-danger" onclick="api('/api/ipos/${i.id}',{method:'DELETE'}).then(loadIpos)">✕</button></td>
    </tr>
  `).join('');
}

async function loadEsm() {
  const d = await api('/api/esm');
  document.getElementById('esmTbody').innerHTML = d.esm.map(e => `
    <tr>
      <td><strong>${e.symbol}</strong></td>
      <td>${e.company}</td>
      <td>${e.exchange}</td>
      <td><span class="badge ${e.esm_stage === 'Stage II' ? 'b-red' : 'b-amber'}">${e.esm_stage}</span></td>
      <td><span class="badge b-green">${e.radar_call}</span></td>
      <td>${e.entry_date || '—'}</td>
      <td>${e.expected_review_date || '—'}</td>
      <td style="font-size:12px; color:var(--text-muted);">${e.notes || ''}</td>
      <td><button class="btn btn-sm btn-danger" onclick="api('/api/esm/${e.symbol}',{method:'DELETE'}).then(loadEsm)">✕</button></td>
    </tr>
  `).join('');
}

// ---------------- MODALS (ADD STOCK, SCHEDULER, IPO, LOCKIN, ESM) ----------------
function openFormModal(title, html) {
  document.getElementById('fmTitle').textContent = title;
  document.getElementById('fmBody').innerHTML = html;
  document.getElementById('formModal').classList.add('open');
}
function closeFormModal() { document.getElementById('formModal').classList.remove('open'); }

function openSchedulerModal() {
  const sch = STATE.allBootstrap?.scheduler || { enabled: true, time: '16:05' };
  openFormModal('Daily Auto-Update Scheduler (IST)', `
    <p class="card-sub">Automatically downloads latest NSE daily candles, recalculates VCP & Stages, and syncs Forward Tests Mon–Fri.</p>
    <div class="bt-form-group">
      <label style="display:flex; gap:8px; align-items:center;"><input type="checkbox" id="schEn" ${sch.enabled ? 'checked' : ''} style="width:auto;" /> Enable Weekday Auto-Update</label>
    </div>
    <div class="bt-form-group"><label>Update Time (IST, 24h)</label><input id="schTime" type="time" value="${sch.time}" /></div>
    <button class="btn btn-primary" style="width:100%; justify-content:center;" onclick="saveScheduler()">Save Auto-Update Schedule</button>
  `);
}

async function saveScheduler() {
  await api('/api/settings/scheduler', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      enabled: document.getElementById('schEn').checked,
      time: document.getElementById('schTime').value,
    }),
  });
  closeFormModal();
  toast('Auto-update schedule saved!');
  loadBootstrap();
}

function openAddStockModal() {
  openFormModal('Add Custom NSE Stock', `
    <div class="bt-form-group"><label>NSE Symbol (without .NS)</label><input id="asSym" placeholder="e.g. ZENTEC or CDSL" /></div>
    <div class="bt-form-group"><label>Company Name</label><input id="asName" placeholder="Zen Technologies Ltd" /></div>
    <div class="bt-form-group"><label>Sector</label><input id="asSec" value="Aerospace & Defense" /></div>
    <button class="btn btn-primary" style="width:100%; justify-content:center;" onclick="submitAddStock()">Add & Fetch History</button>
  `);
}

async function submitAddStock() {
  const sym = document.getElementById('asSym').value.trim();
  if (!sym) return;
  closeFormModal();
  toast(`Adding ${sym} and fetching NSE history...`);
  try {
    await api('/api/stocks/add', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        symbol: sym,
        name: document.getElementById('asName').value.trim(),
        sector: document.getElementById('asSec').value.trim(),
      }),
    });
    await loadBootstrap();
    await loadScannerStocks();
    toast(`Added ${sym}!`);
  } catch (e) { toast('Error: ' + e.message); }
}

async function syncFullNSE() {
  toast('Fetching NSE official EQUITY_L.csv (400 symbols)...');
  try {
    const r = await api('/api/universe/sync-nse?max_stocks=400', { method: 'POST' });
    toast(`Synced ${r.synced} NSE equities! Click "Update Data Now" to download their prices.`);
  } catch (e) { toast(e.message); }
}

function openAddLockinModal() {
  openFormModal('Add IPO Lock-in Expiry', `
    <div class="bt-form-group"><label>Company</label><input id="liCo" /></div>
    <div class="bt-row-2">
      <div class="bt-form-group"><label>Symbol</label><input id="liSym" /></div>
      <div class="bt-form-group"><label>Unlock Date</label><input id="liDate" type="date" /></div>
    </div>
    <div class="bt-row-2">
      <div class="bt-form-group"><label>Type</label><select id="liType"><option>Anchor - 30 days</option><option>Anchor - 90 days</option><option>Pre-IPO - 6 Months</option><option>Pre-IPO - 1 Year</option></select></div>
      <div class="bt-form-group"><label>Value (₹ Cr)</label><input id="liVal" type="number" value="100" /></div>
    </div>
    <button class="btn btn-primary" style="width:100%; justify-content:center;" onclick="submitLockin()">Save</button>
  `);
}
async function submitLockin() {
  await api('/api/lockins', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      company: document.getElementById('liCo').value,
      symbol: document.getElementById('liSym').value,
      unlock_date: document.getElementById('liDate').value,
      lockin_type: document.getElementById('liType').value,
      value_cr: Number(document.getElementById('liVal').value),
    }),
  });
  closeFormModal(); loadLockins();
}

function openAddIpoModal() {
  openFormModal('Add Upcoming IPO / DRHP', `
    <div class="bt-form-group"><label>Company</label><input id="ipCo" /></div>
    <div class="bt-row-2">
      <div class="bt-form-group"><label>Board</label><select id="ipBoard"><option>Mainboard</option><option>SME</option></select></div>
      <div class="bt-form-group"><label>Status</label><select id="ipStatus"><option>Open</option><option>Upcoming</option><option>DRHP Filed</option></select></div>
    </div>
    <div class="bt-row-2">
      <div class="bt-form-group"><label>Price Band</label><input id="ipBand" placeholder="₹400 - ₹420" /></div>
      <div class="bt-form-group"><label>Issue Size (₹ Cr)</label><input id="ipSize" type="number" value="500" /></div>
    </div>
    <button class="btn btn-primary" style="width:100%; justify-content:center;" onclick="submitIpo()">Save</button>
  `);
}
async function submitIpo() {
  await api('/api/ipos', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      company: document.getElementById('ipCo').value,
      board: document.getElementById('ipBoard').value,
      status: document.getElementById('ipStatus').value,
      price_band: document.getElementById('ipBand').value,
      issue_size_cr: Number(document.getElementById('ipSize').value),
    }),
  });
  closeFormModal(); loadIpos();
}

function openAddEsmModal() {
  openFormModal('Add ESM Surveillance Stock', `
    <div class="bt-row-2">
      <div class="bt-form-group"><label>Symbol</label><input id="esSym" /></div>
      <div class="bt-form-group"><label>Company</label><input id="esCo" /></div>
    </div>
    <div class="bt-row-2">
      <div class="bt-form-group"><label>ESM Stage</label><select id="esStage"><option>Stage I</option><option>Stage II</option></select></div>
      <div class="bt-form-group"><label>Radar Call</label><select id="esCall"><option>Exit candidate</option><option>Stage II → I</option><option>Stage I → II</option><option>Active ESM</option></select></div>
    </div>
    <button class="btn btn-primary" style="width:100%; justify-content:center;" onclick="submitEsm()">Save</button>
  `);
}
async function submitEsm() {
  await api('/api/esm', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      symbol: document.getElementById('esSym').value,
      company: document.getElementById('esCo').value,
      esm_stage: document.getElementById('esStage').value,
      radar_call: document.getElementById('esCall').value,
    }),
  });
  closeFormModal(); loadEsm();
}

// ---------------- GLOBAL SEARCH ----------------
function setupGlobalSearch() {
  const inp = document.getElementById('globalSearchInput');
  const dd = document.getElementById('searchDropdown');
  inp.addEventListener('input', () => {
    const q = inp.value.trim().toLowerCase();
    if (!q) { dd.style.display = 'none'; return; }
    const hits = STATE.currentStocks.filter(s =>
      s.symbol.toLowerCase().includes(q) || (s.name || '').toLowerCase().includes(q)
    ).slice(0, 8);
    if (!hits.length) { dd.style.display = 'none'; return; }
    dd.innerHTML = hits.map(h => `
      <div class="search-item" onclick="document.getElementById('searchDropdown').style.display='none'; openStockModal('${h.symbol}')">
        <div><strong>${h.symbol}</strong> <span style="color:var(--text-muted);">${h.name}</span></div>
        <div>RS ${h.rs_rating} · ${h.vcp_stage !== 'None' ? h.vcp_stage : 'S' + h.stage}</div>
      </div>
    `).join('');
    dd.style.display = 'block';
  });
  document.addEventListener('click', e => {
    if (!e.target.closest('.global-search')) dd.style.display = 'none';
  });
}

// ---------------- INIT ----------------
window.addEventListener('DOMContentLoaded', async () => {
  if (localStorage.getItem('vcp_theme') === 'dark') document.body.classList.add('dark');
  setupGlobalSearch();
  await loadBootstrap();
  await loadScannerStocks();
});
