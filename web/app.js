// 쌍바닥 타점 분석기 — 모바일 정적 페이지
// index.json: [코드, 이름, 시장, 단계, 현재가, 등락률, 점수, 신호일]
"use strict";

const $ = (s) => document.querySelector(s);
const STAGE = {
  1: "신호 없음", 2: "쌍바닥 형성 중", 3: "신호 발생", 4: "눌림 매수 구간 진입",
  5: "1레벨 도달", 6: "손절 이탈", 7: "추격 금지 / 관망",
};
const stageColor = (s) => getComputedStyle(document.documentElement).getPropertyValue(`--s${s}`).trim();
const TABS = [
  { stages: [4], label: "눌림 매수 구간" },
  { stages: [3], label: "신호 발생" },
  { stages: [2], label: "쌍바닥 형성 중" },
  { stages: [7], label: "추격 금지" },
  { stages: [5], label: "1레벨 도달" },
];
let INDEX = [];
let tab = -1;
let chart = null;

const won = (x) => (x == null ? "-" : `${Math.round(x).toLocaleString("ko-KR")}원`);
const pct = (x) => (x == null ? "" : `${x > 0 ? "+" : ""}${x.toFixed(2)}%`);
const cls = (x) => (x > 0 ? "up" : x < 0 ? "down" : "");
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function getJSON(url) {
  const r = await fetch(url, { cache: "no-cache" });
  if (!r.ok) throw new Error(`${url}: ${r.status}`);
  return r.json();
}

// ---------- 검색 ----------
function search(q) {
  q = q.trim().toLowerCase();
  if (!q) return [];
  const hits = [];
  for (const row of INDEX) {
    const code = row[0].toLowerCase(), name = row[1].toLowerCase();
    let rank = -1;
    if (code === q || name === q) rank = 0;
    else if (name.startsWith(q) || code.startsWith(q)) rank = 1;
    else if (name.includes(q)) rank = 2;
    if (rank >= 0) hits.push([rank, row]);
    if (hits.length > 400) break;
  }
  hits.sort((a, b) => a[0] - b[0]); // 같은 순위 안에서는 시가총액 순(INDEX 순서) 유지
  return hits.slice(0, 30).map((h) => h[1]);
}

function renderSuggest() {
  const ul = $("#suggest");
  const rows = search($("#q").value);
  if (!rows.length) { ul.hidden = true; ul.innerHTML = ""; return; }
  ul.innerHTML = rows.map((r, i) => `
    <li data-code="${esc(r[0])}" class="${i === 0 ? "active" : ""}">
      <span><b>${esc(r[1])}</b> <span class="muted small">${esc(r[0])} · ${esc(r[2])}</span></span>
      <span class="small" style="color:${stageColor(r[3])}">${STAGE[r[3]]}</span>
    </li>`).join("");
  ul.hidden = false;
}

function go(code) {
  $("#suggest").hidden = true;
  $("#q").value = "";
  $("#q").blur();
  location.hash = code;
}

// ---------- 홈 목록 ----------
function renderHome() {
  if (tab < 0) { // 처음에는 종목이 있는 첫 탭
    tab = Math.max(0, TABS.findIndex((t) => INDEX.some((r) => t.stages.includes(r[3]))));
  }
  $("#tabs").innerHTML = TABS.map((t, i) => {
    const n = INDEX.filter((r) => t.stages.includes(r[3])).length;
    return `<button data-i="${i}" class="${i === tab ? "on" : ""}">${t.label} ${n}</button>`;
  }).join("");
  const rows = INDEX.filter((r) => TABS[tab].stages.includes(r[3]))
    .sort((a, b) => (b[6] ?? -1) - (a[6] ?? -1));
  $("#list").innerHTML = rows.length ? rows.map((r) => `
    <li data-code="${esc(r[0])}">
      <span class="nm">${esc(r[1])}</span>
      <span class="px">${won(r[4])}</span>
      <span class="sub">${esc(r[0])} · ${esc(r[2])}${r[7] ? ` · 신호 ${r[7]}` : ""}${r[6] != null ? ` · ${r[6]}점` : ""}</span>
      <span class="sub px ${cls(r[5])}">${pct(r[5])}</span>
    </li>`).join("") : `<li class="empty muted">해당 종목이 없습니다.</li>`;
}

// ---------- 종목 상세 ----------
function planRows(d) {
  const rows = [];
  if (d.entry1) rows.push(["1차 매수 (돌파)", won(d.entry1), "신호일 종가 부근, 비중 50% 이내"]);
  if (d.zone) rows.push(["2차 매수 (눌림)", `${won(d.zone[0])} ~ ${won(d.zone[1])}`,
    `${d.support_source}${d.support_touches >= 2 ? ` ${d.support_touches}번 막힌 자리` : ""} → 지지`]);
  if (d.stop) rows.push(["손절 (확실)", won(d.stop), "신호일 시가 아래로 마감하면 정리"]);
  if (d.ref_stop) rows.push(["참고 손절", won(d.ref_stop), "쌍바닥 두 번째 저점"]);
  d.targets.forEach((t, i) => {
    const up = d.price ? ((t / d.price - 1) * 100).toFixed(1) : null;
    rows.push([`${i + 1}레벨${i === 0 ? " (절반 익절)" : ""}`, won(t), up != null ? `현재가 대비 +${up}%` : ""]);
  });
  if (d.rr != null) rows.push(["손익비", `1 : ${d.rr.toFixed(1)}`, "2차 매수 구간 중간 기준, 1레벨까지"]);
  return rows;
}

function renderDetail(d) {
  const color = stageColor(d.stage);
  const bars = Array.from({ length: 7 }, (_, i) =>
    `<span style="${i + 1 === d.stage ? `background:${color}` : ""}"></span>`).join("");
  const rows = planRows(d);
  const hist = (d.history || []).slice().reverse();
  $("#detail").innerHTML = `
    <button class="back" onclick="location.hash=''">← 목록</button>
    <div class="card">
      <div class="title">
        <div><h1>${esc(d.name)}</h1><div class="muted small">${esc(d.code)} · ${esc(d.market)} · ${d.date} 기준</div></div>
        <div style="text-align:right"><div class="price">${won(d.price)}</div><div class="${cls(d.chg)}">${pct(d.chg)}</div></div>
      </div>
      <div class="stagebar">${bars}</div>
      <span class="badge" style="background:${color}">${d.stage}/7 ${esc(d.stage_name)}</span>
      ${d.score != null ? `<span class="muted small"> 신뢰도 ${d.score}점</span>` : ""}
      <p class="lead">${esc(d.reasons[0] || "")}</p>
    </div>
    ${d.warnings.map((w) => `<div class="warn">⚠ ${esc(w)}</div>`).join("")}
    ${rows.length ? `<div class="card"><h2>타점</h2><table class="plan">${rows.map((r) =>
      `<tr><td>${r[0]}<span class="note">${esc(r[2])}</span></td><td>${r[1]}</td></tr>`).join("")}</table></div>` : ""}
    ${d.missing.length ? `<div class="card"><h2>부족한 조건</h2><ul class="reasons">${d.missing.map((m) => `<li>${esc(m)}</li>`).join("")}</ul></div>` : ""}
    <div class="card">
      <div class="chips"><button data-r="120" class="on">6개월</button><button data-r="250">1년</button><button data-r="0">전체</button></div>
      <div id="chart"></div>
      <div class="legend" id="legend"></div>
    </div>
    <div class="card"><h2>근거</h2><ul class="reasons">${d.reasons.slice(1).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
      ${d.hourly_note ? `<p class="muted small">${esc(d.hourly_note)}</p>` : ""}</div>
    ${hist.length ? `<div class="card"><details><summary>과거 신호 ${hist.length}건</summary><table class="plan">${hist.map((h) =>
      `<tr><td>${h.date}<span class="note">거래량 ${h.volume_ratio}배 · ${h.score}점</span></td><td>시가 ${won(h.open)}</td></tr>`).join("")}</table></details></div>` : ""}
    <p class="muted small">숲의 레벨이 차트 범위 밖이면 차트에는 안 보이고 타점 표에만 나옵니다.</p>`;
  drawChart(d, 120);
  $("#detail").querySelectorAll(".chips button").forEach((b) => b.addEventListener("click", () => {
    $("#detail").querySelectorAll(".chips button").forEach((x) => x.classList.toggle("on", x === b));
    setRange(d, +b.dataset.r);
  }));
}

function drawChart(d, range) {
  const el = $("#chart");
  if (chart) { chart.remove(); chart = null; }
  if (!window.LightweightCharts) { el.innerHTML = `<p class="muted">차트 라이브러리를 불러오지 못했습니다.</p>`; return; }
  const dark = matchMedia("(prefers-color-scheme: dark)").matches;
  const txt = dark ? "#9ca3af" : "#6b7280", grid = dark ? "#1f2733" : "#f0f1f3";
  chart = LightweightCharts.createChart(el, {
    width: el.clientWidth, height: el.clientHeight,
    layout: { background: { color: "transparent" }, textColor: txt, fontSize: 11 },
    grid: { vertLines: { color: grid }, horzLines: { color: grid } },
    rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.08, bottom: 0.25 } },
    timeScale: { borderVisible: false },
    localization: { priceFormatter: (p) => Math.round(p).toLocaleString("ko-KR"), dateFormat: "yyyy-MM-dd" },
    handleScale: { axisPressedMouseMove: { time: true, price: false } },
  });
  const candles = chart.addCandlestickSeries({
    upColor: "#e11d48", downColor: "#2563eb", borderVisible: false,
    wickUpColor: "#e11d48", wickDownColor: "#2563eb",
  });
  candles.setData(d.bars.map((b) => ({ time: b[0], open: b[1], high: b[2], low: b[3], close: b[4] })));
  const vol = chart.addHistogramSeries({ priceScaleId: "vol", priceFormat: { type: "volume" }, lastValueVisible: false, priceLineVisible: false });
  chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.8, bottom: 0 } });
  const sigDate = d.signal && d.signal.date;
  const acc = new Set(d.accumulation || []);
  vol.setData(d.bars.map((b) => ({
    time: b[0], value: b[5],
    color: b[0] === sigDate || acc.has(b[0]) ? "#f59e0b" : (b[4] >= b[1] ? "rgba(225,29,72,.35)" : "rgba(37,99,235,.35)"),
  })));
  // MA20
  const ma = chart.addLineSeries({ color: "#a855f7", lineWidth: 1, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false });
  const ma20 = [];
  for (let i = 19; i < d.bars.length; i++) {
    let s = 0; for (let j = i - 19; j <= i; j++) s += d.bars[j][4];
    ma20.push({ time: d.bars[i][0], value: s / 20 });
  }
  ma.setData(ma20);

  // 가격선: 매수 구간, 손절, 목표
  const L = LightweightCharts.LineStyle;
  const lines = [];
  const add = (price, color, title, style = L.Dashed, width = 1) => {
    if (price == null) return;
    candles.createPriceLine({ price, color, lineWidth: width, lineStyle: style, axisLabelVisible: true, title });
    lines.push([color, title, price]);
  };
  if (d.zone) { add(d.zone[1], "#059669", "매수↑", L.Solid); add(d.zone[0], "#059669", "매수↓", L.Solid); }
  add(d.entry1, "#7c3aed", "1차");
  add(d.stop, "#dc2626", "손절", L.Solid, 2);
  add(d.ref_stop, "#f87171", "참고손절");
  d.targets.forEach((t, i) => add(t, "#ea580c", `${i + 1}레벨`));
  $("#legend").innerHTML = lines.map(([c, t, p]) => `<span><i style="border-color:${c}"></i>${t} ${won(p)}</span>`).join("");

  // 표시: 쌍바닥 두 저점, 신호일, 기준봉 갱신일
  const mk = [];
  if (d.bottom) {
    mk.push({ time: d.bottom.d1, position: "belowBar", color: "#d97706", shape: "arrowUp", text: "왼쪽" });
    mk.push({ time: d.bottom.d2, position: "belowBar", color: "#d97706", shape: "arrowUp", text: "오른쪽" });
  }
  (d.accumulation || []).filter((t) => t !== sigDate).forEach((t) => mk.push({ time: t, position: "aboveBar", color: "#f59e0b", shape: "circle", text: "갱신" }));
  if (sigDate) mk.push({ time: sigDate, position: "aboveBar", color: "#7c3aed", shape: "arrowDown", text: "신호" });
  const dates = new Set(d.bars.map((b) => b[0]));
  candles.setMarkers(mk.filter((m) => dates.has(m.time)).sort((a, b) => (a.time < b.time ? -1 : 1)));

  setRange(d, range);
  new ResizeObserver(() => chart && chart.applyOptions({ width: el.clientWidth })).observe(el);
}

function setRange(d, n) {
  if (!chart) return;
  const len = d.bars.length;
  if (!n || n >= len) chart.timeScale().fitContent();
  else chart.timeScale().setVisibleLogicalRange({ from: len - n, to: len + 2 });
}

// ---------- 라우팅 ----------
async function route() {
  const code = decodeURIComponent(location.hash.slice(1));
  if (!code) {
    $("#detail").hidden = true; $("#home").hidden = false;
    if (chart) { chart.remove(); chart = null; }
    renderHome();
    return;
  }
  $("#home").hidden = true; $("#detail").hidden = false;
  $("#detail").innerHTML = `<p class="muted empty">불러오는 중…</p>`;
  try {
    const d = await getJSON(`s/${encodeURIComponent(code)}.json`);
    renderDetail(d);
    document.title = `${d.name} · 쌍바닥 타점 분석기`;
    scrollTo(0, 0);
  } catch {
    $("#detail").innerHTML = `<button class="back" onclick="location.hash=''">← 목록</button>
      <p class="empty muted">'${esc(code)}' 분석 결과가 없습니다. 상장 120거래일 미만이거나 시세를 받지 못한 종목일 수 있습니다.</p>`;
  }
}

async function init() {
  try {
    const [idx, meta] = await Promise.all([getJSON("index.json"), getJSON("meta.json")]);
    INDEX = idx;
    $("#basedate").textContent = `${meta.base_date} 기준 · ${meta.ok.toLocaleString()}종목`;
  } catch (e) {
    $("#list").innerHTML = `<li class="empty muted">데이터를 불러오지 못했습니다. 잠시 후 다시 시도하세요.</li>`;
    return;
  }
  const q = $("#q");
  q.addEventListener("input", renderSuggest);
  q.addEventListener("focus", renderSuggest);
  q.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      const first = $("#suggest li.active") || $("#suggest li");
      if (first) go(first.dataset.code);
      else if (/^[0-9A-Za-z]{6}$/.test(q.value.trim())) go(q.value.trim().toUpperCase());
    } else if (e.key === "Escape") $("#suggest").hidden = true;
  });
  $("#suggest").addEventListener("click", (e) => { const li = e.target.closest("li"); if (li) go(li.dataset.code); });
  document.addEventListener("click", (e) => { if (!e.target.closest(".searchbar")) $("#suggest").hidden = true; });
  $("#tabs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { tab = +b.dataset.i; renderHome(); } });
  $("#list").addEventListener("click", (e) => { const li = e.target.closest("li[data-code]"); if (li) location.hash = li.dataset.code; });
  addEventListener("hashchange", route);
  route();
}

init();
