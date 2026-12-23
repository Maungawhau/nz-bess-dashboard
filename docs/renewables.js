// NZ renewables page - reads docs/data/ren/*.json written nightly by pipeline/renewables.py.
// Colour rules: --f-* identify fuels (validated stack order), --s1..--s7 identify farms within one tab
// (fixed by capacity rank, never by what is selected), NI/SI use slots 1 and 2. One y-scale per panel.
const $ = (s) => document.querySelector(s);
const css = (v) => getComputedStyle($(".viz-root")).getPropertyValue(v).trim();
const D = { months: {}, days: {}, mkt: {} };
const S = { tab: "overview", from: null, to: null, view: "asset", region: "NZ", sel: {}, basis: "hh", mix: "mwh",
            prof: {}, day: {}, dayKey: {} };
const STACK = ["hydro", "geothermal", "wind", "solar", "gas", "cogen", "battery", "coal", "other"];   // validated adjacency
const FL = { hydro: "Hydro", geothermal: "Geothermal", wind: "Wind", solar: "Solar", gas: "Gas", battery: "Batteries", cogen: "Cogeneration",
             coal: "Coal", other: "Diesel & other", thermal: "Flexible thermal", intermittent: "Wind + solar" };
const THERMAL_ON = 0.25;     // below this share of half-hours running, flexible thermal is "out of the stack"
const CURTAIL_HEAVY = 0.10;  // wind+solar curtailment share that marks a month on the hydro response chart
const RENEW = ["hydro", "geothermal", "wind", "solar"];
const FOCUS = ["wind", "solar", "geothermal"];
const group = (f) => (STACK.includes(f) ? f : "other");

// ---------- formatting ----------
const fmtN = (v, d = 0) => (v == null || !isFinite(v) ? "–" : v.toLocaleString("en-NZ", { maximumFractionDigits: d, minimumFractionDigits: d }));
const fmt$ = (v) => { if (v == null || !isFinite(v)) return "–"; const a = Math.abs(v), s = v < 0 ? "−" : "";
  return s + (a >= 1e6 ? `$${(a / 1e6).toFixed(1)}m` : a >= 1e4 ? `$${(a / 1e3).toFixed(0)}k` : `$${fmtN(a)}`); };
const fmtP = (v) => (v == null || !isFinite(v) ? "–" : `$${fmtN(v)}/MWh`);
const fmtE = (v) => (v == null || !isFinite(v) ? "–" : Math.abs(v) >= 1000 ? `${fmtN(v / 1000, Math.abs(v) >= 1e5 ? 0 : 1)} GWh` : `${fmtN(v)} MWh`);
const pct = (v, d = 0) => (v == null || !isFinite(v) ? "–" : `${fmtN(v * 100, d)}%`);
// Capture rate is a ratio: when the time-weighted price is near zero it swings wildly, so flag it
const LOW_TWAP = 20;
const lowP = (m) => isFinite(m.twap) && m.twap < LOW_TWAP;
const gapP = (m) => (isFinite(m.gwap) && isFinite(m.twap) ? `${m.gwap - m.twap < 0 ? "−" : "+"}$${fmtN(Math.abs(m.gwap - m.twap), 1)}/MWh` : "–");
const capCell = (m, d = 0) => (lowP(m) ? `<span class="flag" title="Average price only $${fmtN(m.twap, 1)}/MWh: the ratio isn't meaningful. GWAP − TWAP = ${gapP(m)}">${pct(m.capture, d)}*</span>` : pct(m.capture, d));
const LOW_NOTE = `* Average price below $${LOW_TWAP}/MWh: capture rate divides two near-zero prices and can exceed 100% (e.g. when a curtailed farm only runs in the few higher-priced hours). Read the GWAP − TWAP gap in dollars instead.`;
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const prettyDate = (d) => `${+d.slice(8)} ${MON[+d.slice(5, 7) - 1]} ${d.slice(0, 4)}`;
const monthLabel = (m) => `${MON[+m.slice(5, 7) - 1]} ${m.slice(2, 4)}`;
const addDays = (d, n) => { const x = new Date(d + "T00:00:00Z"); x.setUTCDate(x.getUTCDate() + n); return x.toISOString().slice(0, 10); };
const tpTime = (tp) => { const m = (tp - 1) * 30; return `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`; };
const tint = (hex, a) => { const h = hex.replace("#", ""); const n = parseInt(h, 16); return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`; };
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

// ---------- plotly base ----------
function layout(extra = {}) {
  const t = css("--text-secondary"), g = css("--grid");
  const ax = { gridcolor: g, linecolor: g, tickcolor: g, zeroline: false, automargin: true };
  const base = { margin: { l: 64, r: 16, t: 8, b: 40 }, paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
    font: { family: "system-ui, sans-serif", size: 12, color: t }, xaxis: { ...ax }, yaxis: { ...ax, zerolinecolor: css("--text-muted") },
    legend: { orientation: "h", y: -0.18, x: 0, traceorder: "normal" }, bargap: 0.2, barcornerradius: 3, hovermode: "closest",
    hoverlabel: { bgcolor: css("--surface-1"), bordercolor: css("--border"), font: { color: css("--text-primary") } } };
  for (const [k, v] of Object.entries(extra)) base[k] = typeof v === "object" && !Array.isArray(v) && base[k] ? { ...base[k], ...v } : v;
  return base;
}
const cfg = { displayModeBar: false, responsive: true };
const plot = (id, traces, lay) => Plotly.react(id, traces, layout(lay), cfg);

// ---------- data ----------
const getJSON = async (u) => { const r = await fetch(u, { cache: "no-cache" }); if (!r.ok) throw new Error(`${u}: ${r.status}`); return r.json(); };
const monthFile = (m) => (D.months[m] ||= getJSON(`data/ren/month/${m}.json`).catch(() => null));
const dayFile = (d) => (D.days[d] ||= getJSON(`data/ren/day/${d}.json`).catch(() => null));
const mktFile = (m) => (D.mkt[m] ||= getJSON(`data/market/${m}.json`).catch(() => null));
const monthsInRange = () => D.meta.months.filter((m) => m >= S.from.slice(0, 7) && m <= S.to.slice(0, 7));
const inRange = (r) => r.date >= S.from && r.date <= S.to;
const st = (id) => D.st[id] || { id, name: id, fuel: "other", island: "NI" };

function stationsOf(f) {      // biggest first: this order fixes each farm's colour
  return D.meta.stations.filter((s) => s.fuel === f).sort((a, b) => (b.mw || 0) - (a.mw || 0) || a.name.localeCompare(b.name));
}
function colorOf(id) {
  const s = st(id); const i = stationsOf(s.fuel).findIndex((x) => x.id === id);
  return i >= 0 && i < 7 ? css(`--s${i + 1}`) : css("--s-other");
}
const islColor = (i) => css(i === "SI" ? "--s2" : "--s1");
const fuelColor = (f) => css(`--f-${group(f)}`);

// Series = a farm or an aggregate. test(row) picks its station-day rows.
function seriesFor(f) {
  if (S.view === "asset") {
    const ss = stationsOf(f).filter((s) => S.sel[f].has(s.id));
    return ss.map((s) => ({ key: s.id, label: s.name, color: colorOf(s.id), test: (r) => r.st === s.id, prof: s.id }));
  }
  if (S.view === "island") {
    return ["NI", "SI"].map((i) => ({ key: `${f}:${i}`, label: `${FL[f]} · ${i}`, color: islColor(i), prof: `@${f}:${i}`,
      test: (r) => st(r.st).fuel === f && st(r.st).island === i }));
  }
  return [{ key: `${f}:NZ`, label: `${FL[f]} · NZ`, color: fuelColor(f), prof: `@${f}:NZ`, test: (r) => st(r.st).fuel === f }];
}

// Bucket farms beyond the first seven colours into one grey "Other farms" series (for stacks)
function bucketed(series) {
  if (S.view !== "asset") return series;
  const keep = series.filter((s) => s.color !== css("--s-other"));
  const rest = series.filter((s) => s.color === css("--s-other"));
  if (!rest.length) return keep;
  const ids = new Set(rest.map((s) => s.key));
  return [...keep, { key: "_other", label: `Other farms (${rest.length})`, color: css("--s-other"), test: (r) => ids.has(r.st), ids }];
}

// ---------- metrics (sums of station-days; aggregates never average farms) ----------
function metrics(rows) {
  let mwh = 0, rev = 0, capH = 0, mwhC = 0, tw = 0, twc = 0, pot = 0, cur = 0;
  for (const r of rows) {
    mwh += r.mwh; rev += r.rev;
    if (r.cap) { capH += r.cap * 24; mwhC += r.mwh; if (r.n) { tw += (r.cap * r.psum) / r.n; twc += r.cap; } }
    if (r.pot != null) { pot += r.pot; cur += r.cur || 0; }
  }
  const gwap = mwh > 0 ? rev / mwh : NaN, twap = twc ? tw / twc : NaN;
  return { mwh, rev, cf: capH ? mwhC / capH : NaN, gwap, twap, capture: gwap / twap, pot, cur, curPct: pot > 0 ? cur / pot : NaN };
}
function capOn(rows, date) { let c = 0; for (const r of rows) if (r.date === date && r.cap) c += r.cap; return c; }
function byDate(rows) { const m = new Map(); for (const r of rows) { if (!m.has(r.date)) m.set(r.date, []); m.get(r.date).push(r); } return m; }
function datesInRange() { const out = []; for (let d = S.from; d <= S.to; d = addDays(d, 1)) out.push(d); return out; }
function pearson(x, y) {
  const n = x.length; if (n < 3) return NaN; let sx = 0, sy = 0; for (let i = 0; i < n; i++) { sx += x[i]; sy += y[i]; }
  const mx = sx / n, my = sy / n; let a = 0, b = 0, c = 0;
  for (let i = 0; i < n; i++) { const dx = x[i] - mx, dy = y[i] - my; a += dx * dy; b += dx * dx; c += dy * dy; }
  return b > 0 && c > 0 ? a / Math.sqrt(b * c) : NaN;
}
function ols(x, y) { const n = x.length; let sx = 0, sy = 0, sxx = 0, sxy = 0;
  for (let i = 0; i < n; i++) { sx += x[i]; sy += y[i]; sxx += x[i] * x[i]; sxy += x[i] * y[i]; }
  const b = (n * sxy - sx * sy) / (n * sxx - sx * sx); return { b, a: (sy - b * sx) / n }; }

// Half-hourly covariance from monthly statistics (combined exactly across months)
async function combined() {
  const ms = (await Promise.all(monthsInRange().map(monthFile))).filter(Boolean);
  const keys = D.meta.corr_series, k = keys.length, M = new Float64Array(k), C = new Float64Array(k * k);
  let N = 0;
  for (const mo of ms) { N += mo.corr.n; mo.corr.mean.forEach((v, i) => (M[i] += mo.corr.n * v)); }
  if (!N) return null;
  for (let i = 0; i < k; i++) M[i] /= N;
  for (const mo of ms) {
    const n = mo.corr.n, mean = mo.corr.mean, cu = mo.corr.C; let idx = 0;
    for (let i = 0; i < k; i++) for (let j = i; j < k; j++) {
      const v = cu[idx++] + n * (mean[i] - M[i]) * (mean[j] - M[j]);
      C[i * k + j] += v; if (i !== j) C[j * k + i] += v;
    }
  }
  const ix = Object.fromEntries(keys.map((x, i) => [x, i]));
  const cov = (a, b) => (a in ix && b in ix ? C[ix[a] * k + ix[b]] : NaN);
  return { N, has: (a) => a in ix, r: (a, b) => cov(a, b) / Math.sqrt(cov(a, a) * cov(b, b)), slope: (y, x) => cov(x, y) / cov(x, x) };
}

// ---------- page chrome ----------
function tiles(list) {
  return `<div class="tiles">${list.map(([k, v, d]) => `<div class="tile"><div class="k">${k}</div><div class="v">${v}</div><div class="d">${d || "&nbsp;"}</div></div>`).join("")}</div>`;
}
const card = (id, title, sub, body, ctrls = "") =>
  `<section class="card" id="${id}"><div class="card-head"><div><h2>${title}</h2>${sub ? `<div class="muted">${sub}</div>` : ""}</div><div class="ctrls">${ctrls}</div></div>${body}</section>`;
const seg = (id, opts, cur) => `<span class="seg" id="${id}">${opts.map(([v, l]) => `<button data-v="${v}" aria-pressed="${v === cur}">${l}</button>`).join("")}</span>`;
function onSeg(id, fn) {
  const el = document.getElementById(id); if (!el) return;
  el.addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return;
    el.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", x === b)); fn(b.dataset.v); });
}
function table(cols, rows, opts = {}) {
  return `<div class="tablewrap"><table><thead><tr>${cols.map((c, i) => `<th class="${i === 0 || c.l ? "l" : ""}">${c.h}</th>`).join("")}</tr></thead><tbody>${
    rows.map((r) => `<tr${opts.click ? ` class="click" data-k="${esc(r._k)}"` : ""}>${cols.map((c, i) => `<td class="${i === 0 || c.l ? "l" : ""}">${c.f(r)}</td>`).join("")}</tr>`).join("") ||
    `<tr><td class="l muted" colspan="${cols.length}">Nothing in this period.</td></tr>`}</tbody></table></div>`;
}

// ---------- render ----------
async function render() {
  const t = S.tab;
  $("#viewWrap").hidden = !FOCUS.includes(t);
  $("#regionWrap").hidden = !(t === "overview" || t === "hydro");
  $("#filters").style.display = t === "notes" ? "none" : "";
  renderChips();
  D.R = D.rows.filter(inRange);
  if (t === "overview") return overview();
  if (FOCUS.includes(t)) return techTab(t);
  if (t === "hydro") return hydroTab();
  return notes();
}

function renderChips() {
  const t = S.tab, w = $("#chipWrap");
  if (!FOCUS.includes(t) || S.view !== "asset") { w.hidden = true; return; }
  w.hidden = false;
  const ss = stationsOf(t);
  w.innerHTML = `<button class="chip" data-a="all">All</button><button class="chip" data-a="none">None</button>` + ss.map((s) =>
    `<label class="chip"><input type="checkbox" data-id="${s.id}" ${S.sel[t].has(s.id) ? "checked" : ""}><i class="sw" style="background:${colorOf(s.id)}"></i>${esc(s.name)}</label>`).join("");
  w.onclick = (e) => { const a = e.target.closest("button")?.dataset.a; if (!a) return;
    S.sel[t] = new Set(a === "all" ? ss.map((s) => s.id) : []); render(); };
  w.onchange = (e) => { const id = e.target.dataset.id; if (!id) return; e.target.checked ? S.sel[t].add(id) : S.sel[t].delete(id); render(); };
}

// ===================== Overview =====================
function overview() {
  const reg = S.region, R = D.R.filter((r) => reg === "NZ" || st(r.st).island === reg);
  const byF = {}; for (const r of R) (byF[group(st(r.st).fuel)] ||= []).push(r);
  const tot = R.reduce((a, r) => a + r.mwh, 0), share = (f) => (byF[f] || []).reduce((a, r) => a + r.mwh, 0) / tot;
  const ws = [...(byF.wind || []), ...(byF.solar || [])];
  const capEnd = capOn(ws, lastDate(ws)), capStart = capOn(ws, firstDate(ws));
  $("#main").innerHTML = tiles([
    ["Dispatched generation", fmtE(tot), `${reg === "NZ" ? "New Zealand" : reg === "NI" ? "North Island" : "South Island"}, ${prettyDate(S.from)} – ${prettyDate(S.to)}`],
    ["Renewable share", pct(RENEW.reduce((a, f) => a + (share(f) || 0), 0), 1), "hydro + geothermal + wind + solar"],
    ["Hydro", pct(share("hydro"), 1), "share of dispatched generation"],
    ["Geothermal", pct(share("geothermal"), 1), "share"],
    ["Wind", pct(share("wind"), 1), "share"],
    ["Solar", pct(share("solar"), 1), "share"],
    ["Wind + solar installed", `${fmtN(capEnd)} MW`, capEnd - capStart > 0.5 ? `+${fmtN(capEnd - capStart)} MW in the period` : "no change in the period"],
  ]) +
    card("c-mix", "Generation by type", "Dispatched generation per day, stacked by fuel. Weekly bars when the period is longer than six months.",
      `<div class="chart tall" id="g-mix"></div>`, seg("mixMode", [["mwh", "MWh"], ["share", "Share"]], S.mix)) +
    card("c-ws", "Wind vs solar", "Daily output (top) and capacity factor (bottom). Do they fill each other's gaps?",
      `<div class="chart tall" id="g-ws"></div><div class="note" id="ws-note"></div>`) +
    card("c-tech", "By technology", "Installed MW at the end of the period; capture rate = GWAP ÷ TWAP at each station's node.", `<div id="t-tech"></div>`) +
    card("c-q", "Data quality", "Coverage of the history, new farms picked up automatically, and the monthly cross-check against metered data.", `<div id="q"></div>`);
  onSeg("mixMode", (v) => { S.mix = v; mixChart(R); });
  mixChart(R); wsChart(R, byF); techTable(R, byF, tot); quality();
}
const lastDate = (rows) => rows.reduce((a, r) => (r.date > a ? r.date : a), "");
const firstDate = (rows) => rows.reduce((a, r) => (r.date < a ? r.date : a), "9999");

function mixChart(R) {
  const days = datesInRange(), weekly = days.length > 183;
  const key = (d) => { if (!weekly) return d; const x = new Date(d + "T00:00:00Z"); x.setUTCDate(x.getUTCDate() - ((x.getUTCDay() + 6) % 7)); return x.toISOString().slice(0, 10); };
  const xs = [...new Set(days.map(key))], ix = Object.fromEntries(xs.map((x, i) => [x, i]));
  const val = Object.fromEntries(STACK.map((f) => [f, new Array(xs.length).fill(0)]));
  for (const r of R) val[group(st(r.st).fuel)][ix[key(r.date)]] += r.mwh;
  const tot = xs.map((_, i) => STACK.reduce((a, f) => a + val[f][i], 0));
  const traces = STACK.filter((f) => val[f].some((v) => v > 0)).map((f) => ({
    type: "bar", name: FL[f], x: xs, y: S.mix === "share" ? val[f].map((v, i) => (tot[i] ? v / tot[i] : 0)) : val[f],
    marker: { color: fuelColor(f), line: { color: css("--surface-1"), width: 1 } },
    customdata: val[f].map((v, i) => [v, tot[i] ? v / tot[i] : 0]),
    hovertemplate: `<b>${FL[f]}</b> %{x}<br>%{customdata[0]:,.0f} MWh · %{customdata[1]:.1%}<extra></extra>` }));
  plot("g-mix", traces, { barmode: "stack", bargap: weekly ? 0.15 : 0.08, barcornerradius: 0,
    yaxis: S.mix === "share" ? { tickformat: ".0%", range: [0, 1] } : { title: { text: weekly ? "MWh per week" : "MWh per day" } } });
}

function wsChart(R, byF) {
  const days = datesInRange(), ix = Object.fromEntries(days.map((d, i) => [d, i]));
  const agg = (f) => { const e = new Array(days.length).fill(0), c = new Array(days.length).fill(0);
    for (const r of byF[f] || []) { const i = ix[r.date]; e[i] += r.mwh; if (r.cap) c[i] += r.cap * 24; }
    return { e, cf: e.map((v, i) => (c[i] ? v / c[i] : null)) }; };
  const w = agg("wind"), s = agg("solar");
  const line = (f, y, ax, show) => ({ type: "scatter", mode: "lines", name: FL[f], x: days, y, yaxis: ax, showlegend: show, legendgroup: f,
    line: { color: fuelColor(f), width: 2 }, hovertemplate: ax === "y" ? `<b>${FL[f]}</b> %{x}<br>%{y:,.0f} MWh<extra></extra>` : `<b>${FL[f]}</b> %{x}<br>CF %{y:.0%}<extra></extra>` });
  plot("g-ws", [line("wind", w.e, "y", true), line("solar", s.e, "y", true), line("wind", w.cf, "y2", false), line("solar", s.cf, "y2", false)],
    { yaxis: { domain: [0.42, 1], title: { text: "MWh per day" } }, yaxis2: { domain: [0, 0.32], tickformat: ".0%", title: { text: "Capacity factor" }, rangemode: "tozero" },
      xaxis: { anchor: "y2" }, hovermode: "x unified" });
  const r = pearson(w.e, s.e);
  $("#ws-note").textContent = isFinite(r) ? `Correlation of daily wind and solar output in this period: ${r.toFixed(2)} ` +
    (r < -0.2 ? "(they tend to offset each other)." : r > 0.2 ? "(they tend to move together)." : "(little relationship).") : "";
}

function techTable(R, byF, tot) {
  const rows = STACK.filter((f) => byF[f]?.length).map((f) => { const m = metrics(byF[f]);
    return { _k: f, f, mw: capOn(byF[f], lastDate(byF[f])), share: m.mwh / tot, ...m }; });
  $("#t-tech").innerHTML = table([
    { h: "Technology", f: (r) => `<i class="sw" style="background:${fuelColor(r.f)}"></i> ${FL[r.f]}` },
    { h: "Installed", f: (r) => `${fmtN(r.mw)} MW` }, { h: "Output", f: (r) => fmtE(r.mwh) }, { h: "Share", f: (r) => pct(r.share, 1) },
    { h: "Capacity factor", f: (r) => pct(r.cf) }, { h: "GWAP", f: (r) => fmtP(r.gwap) }, { h: "TWAP", f: (r) => fmtP(r.twap) },
    { h: "Capture rate", f: (r) => capCell(r) }, { h: "GWAP − TWAP", f: (r) => gapP(r) }, { h: "Spot revenue", f: (r) => fmt$(r.rev) },
  ], rows) + (rows.some(lowP) ? `<div class="note">${LOW_NOTE}</div>` : "");
}

function quality() {
  const q = D.meta.quality, g = q.genmd || {};
  const gm = Object.entries(g).sort().slice(-6).map(([m, e]) => `<li>${monthLabel(m)}: ` + ["wind", "solar", "geothermal", "hydro"].map((f) =>
    e[f]?.ratio ? `${FL[f]} ${pct(e[f].ratio, 1)}` : null).filter(Boolean).join(" · ") + `</li>`).join("");
  $("#q").innerHTML = `<div class="qgrid">
    <div><h3>Coverage</h3><ul><li>${q.days} trading days, ${prettyDate(q.first)} – ${prettyDate(q.last)}</li>
      <li>${q.missing.length ? `Missing: ${q.missing.slice(0, 8).map(prettyDate).join(", ")}${q.missing.length > 8 ? "…" : ""}` : "No missing days"}</li></ul></div>
    <div><h3>New farms detected</h3><ul>${q.new_stations.map((s) => `<li>${esc(s.name)} (${FL[group(s.fuel)]}${s.mw ? `, ${fmtN(s.mw)} MW` : ""}) – first output ${prettyDate(s.first_seen)}</li>`).join("") || "<li>None in this history</li>"}</ul></div>
    <div><h3>Dispatched ÷ metered (Generation_MD)</h3><ul>${gm || "<li>Metered data for these months isn't published yet (about 5 weeks after month end).</li>"}</ul></div>
    <div><h3>HVDC estimate vs metered (northward GWh)</h3><ul>${Object.entries(q.hvdc || {}).sort().slice(-6).map(([m, e]) =>
      `<li>${monthLabel(m)}: ${fmtN(e.north_est, 0)} vs ${fmtN(e.north_metered, 0)} GWh${e.north_metered ? ` (${e.north_est >= e.north_metered ? "+" : ""}${pct(e.north_est / e.north_metered - 1, 1)})` : ""}; south ${fmtN(e.south_est, 1)} vs ${fmtN(e.south_metered, 1)}</li>`).join("") || "<li>Metered HVDC data not published yet (about 3 weeks after month end).</li>"}</ul></div>
    <div><h3>Units not in EMI's plant list</h3><ul>${q.unmapped.map((w) => `<li>${esc(w.split(" is not")[0].replace("Unit ", ""))}</li>`).join("") || "<li>None</li>"}</ul></div>
  </div>`;
}

// ===================== Wind / Solar / Geothermal =====================
async function techTab(f) {
  const series = seriesFor(f), all = D.R.filter((r) => st(r.st).fuel === f);
  const rows = series.length ? D.R.filter((r) => series.some((s) => s.test(r))) : [];
  const m = metrics(rows), endD = lastDate(rows), startD = firstDate(rows);
  const capEnd = capOn(rows, endD), capStart = capOn(rows, startD);
  const lost = f === "geothermal" ? geoLows(series).reduce((a, x) => a + x.lost_mwh, 0) : 0;
  const isVar = f !== "geothermal";
  $("#main").innerHTML = (series.length ? "" : `<p class="muted">No farms selected - tick some above.</p>`) + tiles([
    ["Installed capacity", `${fmtN(capEnd)} MW`, capEnd - capStart > 0.5 ? `+${fmtN(capEnd - capStart)} MW added in the period` : "no change in the period"],
    ["Output", fmtE(m.mwh), `${prettyDate(S.from)} – ${prettyDate(S.to)}`],
    ["Capacity factor", pct(m.cf, 1), "output ÷ (installed MW × hours)"],
    ["GWAP", fmtP(m.gwap), "generation-weighted price"],
    ["TWAP", fmtP(m.twap), "time-weighted price at the same nodes"],
    ["Capture rate", capCell(m, 1), lowP(m) ? `prices near zero - ratio unreliable; GWAP − TWAP ${gapP(m)}`
      : isVar ? `shape discount ${pct(1 - m.capture, 1)} · GWAP − TWAP ${gapP(m)}` : "geothermal is the flat benchmark"],
    ["Spot revenue", fmt$(m.rev), "cleared MW × node price"],
    isVar ? ["Curtailed (est.)", fmtE(m.cur), isFinite(m.curPct) ? `${pct(m.curPct, 1)} of offered potential` : "no offer forecasts"]
          : ["Output lost to outages", fmtE(lost), `days below ${pct(D.meta.settings.geo_outage_cf || 0.6)} of normal`],
  ]) +
    card("c-vol", "Daily volume and capacity factor", "Output per day (top) and capacity factor (bottom).", `<div class="chart tall" id="g-vol"></div>`) +
    `<div class="grid2">` +
    card("c-gw", "GWAP vs TWAP", "What the output earned per MWh against the plain time-average price at the same node.", `<div class="chart" id="g-gw"></div>`) +
    card("c-cap", "Capture rate by month", isVar ? "GWAP ÷ TWAP. The dashed line is geothermal, which runs flat: the gap is the shape discount." : "GWAP ÷ TWAP per month.",
      `<div class="chart" id="g-cap"></div>`) + `</div>` +
    `<div class="grid2">` +
    card("c-corr", "How closely output moves together", "Correlation of output. Per farm compares farms; national and by island compare technologies.",
      `<div class="heat" id="g-corr"></div><div class="note" id="corr-note"></div>`, seg("basis", [["hh", "Half-hourly"], ["daily", "Daily"]], S.basis)) +
    card("c-prof", "Average day by month", "Average MW in each half-hour, one line per month in the period.",
      `<div class="chart" id="g-prof"></div>`, `<select id="profSel"></select>`) + `</div>` +
    (isVar ? card("c-can", "Does more output mean lower prices?", "Each dot is a day: capacity factor against capture rate. A downward slope is cannibalisation.",
      `<div class="chart short" id="g-can"></div><div class="note" id="can-note"></div>`) : "") +
    card("c-low", f === "wind" ? "Wind lulls" : f === "solar" ? "Weak solar days" : "Outages and derates",
      f === "wind" ? `Periods when fleet capacity factor stayed below ${pct(D.meta.settings.lull_cf || 0.1)} for ${D.meta.settings.lull_hours || 6} hours or more.`
        : f === "solar" ? "Days below half the trailing 30-day median capacity factor." : "Runs of days a station produced well below its own normal output.",
      `<div id="t-low"></div>`) +
    card("c-tab", isVar ? "Farm table" : "Station table", "Click a row to open that day view below.", `<div id="t-farm"></div>`) +
    card("c-day", "Day view", "Half-hourly output" + (isVar ? " with offered potential (dashed)" : "") + " and island prices.",
      `<div class="chart tall" id="g-day"></div>`, `<button class="navbtn" id="dPrev">‹</button><input type="date" id="dDate"><button class="navbtn" id="dNext">›</button>`);
  if (!series.length) return;
  volChart(f, series); gwapChart(series); capChart(f, series); lowTable(f, series); farmTable(f, series);
  if (isVar) canChart(f, series);
  onSeg("basis", (v) => { S.basis = v; corrChart(f); });
  corrChart(f); profChart(f, series); dayCard(f, series);
}

function volChart(f, series) {
  const days = datesInRange(), ix = Object.fromEntries(days.map((d, i) => [d, i]));
  const bs = bucketed(series), traces = [], cfTr = [];
  for (const s of bs) {
    const e = new Array(days.length).fill(0), c = new Array(days.length).fill(0);
    for (const r of D.R) if (s.test(r)) { e[ix[r.date]] += r.mwh; if (r.cap) c[ix[r.date]] += r.cap * 24; }
    traces.push({ type: "bar", name: s.label, x: days, y: e, legendgroup: s.key, marker: { color: s.color, line: { color: css("--surface-1"), width: 1 } },
      hovertemplate: `<b>${esc(s.label)}</b> %{x}<br>%{y:,.0f} MWh<extra></extra>` });
    cfTr.push({ type: "scatter", mode: "lines", name: s.label, x: days, y: e.map((v, i) => (c[i] ? v / c[i] : null)), yaxis: "y2", showlegend: false,
      legendgroup: s.key, line: { color: s.color, width: 2 }, hovertemplate: `<b>${esc(s.label)}</b> %{x}<br>CF %{y:.0%}<extra></extra>` });
  }
  plot("g-vol", [...traces, ...cfTr], { barmode: "stack", bargap: 0.1, barcornerradius: 0, yaxis: { domain: [0.4, 1], title: { text: "MWh per day" } },
    yaxis2: { domain: [0, 0.3], tickformat: ".0%", rangemode: "tozero", title: { text: "Capacity factor" } }, xaxis: { anchor: "y2" } });
}

function gwapChart(series) {
  const rows = series.map((s) => ({ s, m: metrics(D.R.filter(s.test)) })).filter((x) => x.m.mwh > 0).sort((a, b) => b.m.capture - a.m.capture);
  const x = rows.map((r) => r.s.label);
  const cd = rows.map((r) => [r.m.capture]);
  plot("g-gw", [
    { type: "bar", name: "GWAP", x, y: rows.map((r) => r.m.gwap), marker: { color: css("--arb") }, customdata: cd,
      hovertemplate: "<b>%{x}</b><br>GWAP $%{y:,.0f}/MWh · capture %{customdata[0]:.0%}<extra></extra>" },
    { type: "bar", name: "TWAP", x, y: rows.map((r) => r.m.twap), marker: { color: css("--res") },
      hovertemplate: "<b>%{x}</b><br>TWAP $%{y:,.0f}/MWh<extra></extra>" },
  ], { barmode: "group", yaxis: { tickprefix: "$", title: { text: "$/MWh" } }, xaxis: { tickangle: rows.length > 6 ? -40 : 0 },
       legend: { orientation: "h", y: 1.12, x: 0 }, margin: { l: 64, r: 16, t: 30, b: rows.length > 6 ? 130 : 40 } });
}

function monthly(rows) {   // month -> metrics
  const m = {}; for (const r of rows) (m[r.date.slice(0, 7)] ||= []).push(r);
  return Object.fromEntries(Object.entries(m).sort().map(([k, v]) => [k, metrics(v)]));
}
function capChart(f, series) {
  const show = S.view === "asset" ? series.filter((s) => s.color !== css("--s-other")) : series;
  const tr = show.map((s) => { const mm = monthly(D.R.filter(s.test)), ks = Object.keys(mm);
    return { type: "scatter", mode: "lines+markers", name: s.label, x: ks.map(monthLabel), y: ks.map((k) => mm[k].capture),
      line: { color: s.color, width: 2 },
      marker: { size: 8, color: ks.map((k) => (lowP(mm[k]) ? css("--surface-1") : s.color)), line: { color: s.color, width: 2 } },
      customdata: ks.map((k) => [mm[k].gwap, mm[k].twap, lowP(mm[k]) ? "<br><i>Prices near zero: ratio not meaningful</i>" : ""]),
      hovertemplate: `<b>${esc(s.label)}</b> %{x}<br>capture %{y:.0%}<br>GWAP $%{customdata[0]:,.1f} · TWAP $%{customdata[1]:,.1f}/MWh%{customdata[2]}<extra></extra>` }; });
  if (f !== "geothermal") {
    const mm = monthly(D.R.filter((r) => st(r.st).fuel === "geothermal")), ks = Object.keys(mm);
    tr.push({ type: "scatter", mode: "lines", name: "Geothermal (benchmark)", x: ks.map(monthLabel), y: ks.map((k) => mm[k].capture),
      line: { color: css("--text-muted"), width: 2, dash: "dash" }, hovertemplate: "<b>Geothermal</b> %{x}<br>capture %{y:.0%}<extra></extra>" });
  }
  plot("g-cap", tr, { yaxis: { tickformat: ".1%", title: { text: "Capture rate" } }, xaxis: { type: "category" } });
  if (S.view === "asset" && show.length < series.length) $("#c-cap .muted").textContent += ` Showing the ${show.length} largest selected farms.`;
  $("#c-cap .muted").textContent += ` Hollow markers: months when the average price was below $${LOW_TWAP}/MWh, so the ratio isn't meaningful (hover for the prices).`;
}

async function corrChart(f) {
  let keys, labels;
  if (S.view === "asset") {
    const ss = stationsOf(f).filter((s) => S.sel[f].has(s.id)).slice(0, 24);
    keys = ss.map((s) => s.id); labels = ss.map((s) => s.name.replace(/ (Wind|Solar) Farm$/i, ""));
  } else if (S.view === "island") {
    const fs = ["wind", "solar", "geothermal", "hydro", "thermal", "cogen"];
    keys = fs.flatMap((x) => ["NI", "SI"].map((i) => `@${x}:${i}`)); labels = fs.flatMap((x) => ["NI", "SI"].map((i) => `${FL[x]} ${i}`));
  } else {
    const fs = ["wind", "solar", "geothermal", "hydro", "thermal", "cogen", "battery"];
    keys = fs.map((x) => `@${x}:NZ`); labels = fs.map((x) => FL[x]);
  }
  let r;
  if (S.basis === "hh") {
    const c = await combined(); if (!c) return;
    r = keys.map((a) => keys.map((b) => c.r(a, b)));
    $("#corr-note").textContent = `Half-hourly basis, built from whole months (${monthsInRange().map(monthLabel).join(", ")}). Farms commissioned part-way through count as zero before they start.`;
  } else {
    const days = datesInRange(), ix = Object.fromEntries(days.map((d, i) => [d, i]));
    const v = keys.map((k) => { const a = new Array(days.length).fill(0);
      const test = k.startsWith("@") ? ((fu, i) => (row) => { const s = st(row.st); return (fu === "thermal" ? ["gas", "coal", "diesel"].includes(s.fuel) : s.fuel === fu) && (i === "NZ" || s.island === i); })(...k.slice(1).split(":"))
        : (row) => row.st === k;
      for (const row of D.R) if (test(row)) a[ix[row.date]] += row.mwh; return a; });
    r = v.map((a) => v.map((b) => pearson(a, b)));
    $("#corr-note").textContent = `Daily basis: correlation of daily MWh over the ${days.length} days selected.`;
  }
  const keep = r.map((row, i) => isFinite(row[i]));            // drop series with no output (e.g. no SI geothermal)
  r = r.filter((_, i) => keep[i]).map((row) => row.filter((_, j) => keep[j])); labels = labels.filter((_, i) => keep[i]); keys = keys.filter((_, i) => keep[i]);
  const big = keys.length > 12;
  plot("g-corr", [{ type: "heatmap", z: r, x: labels, y: labels, zmin: -1, zmax: 1, xgap: 2, ygap: 2,
    colorscale: [[0, css("--neg")], [0.5, css("--mid")], [1, css("--pos")]], colorbar: { thickness: 10, len: 0.8, tickformat: ".1f" },
    text: r.map((row) => row.map((v) => (isFinite(v) ? v.toFixed(2) : ""))), texttemplate: big ? "" : "%{text}",
    hovertemplate: "%{y} × %{x}<br>r = %{z:.2f}<extra></extra>" }],
    { margin: { l: 130, r: 10, t: 8, b: 110 }, xaxis: { tickangle: -40 }, yaxis: { autorange: "reversed" } });
}

async function profChart(f, series) {
  const sel = $("#profSel"), opts = series.map((s) => [s.prof, s.label]);
  if (!opts.some(([k]) => k === S.prof[f])) S.prof[f] = opts[0]?.[0];
  sel.innerHTML = opts.map(([k, l]) => `<option value="${esc(k)}" ${k === S.prof[f] ? "selected" : ""}>${esc(l)}</option>`).join("");
  sel.onchange = () => { S.prof[f] = sel.value; profChart(f, series); };
  const ms = monthsInRange(), files = await Promise.all(ms.map(monthFile));
  const base = series.find((s) => s.prof === S.prof[f])?.color || fuelColor(f);
  const x = Array.from({ length: 48 }, (_, i) => tpTime(i + 1));
  const tr = ms.map((m, i) => ({ m, p: files[i]?.profile?.[S.prof[f]] })).filter((o) => o.p).map((o, i, arr) => ({
    type: "scatter", mode: "lines", name: monthLabel(o.m), x, y: o.p, line: { color: tint(base, 0.25 + (0.75 * (i + 1)) / arr.length), width: 2 },
    hovertemplate: `<b>${monthLabel(o.m)}</b> %{x}<br>%{y:,.0f} MW<extra></extra>` }));
  plot("g-prof", tr, { yaxis: { title: { text: "Average MW" }, rangemode: "tozero" }, xaxis: { nticks: 9 }, hovermode: "x unified" });
}

function dailySeries(test) {   // per day: mwh, rev, tw, cap
  const m = new Map();
  for (const r of D.R) if (test(r)) {
    const o = m.get(r.date) || { mwh: 0, rev: 0, tw: 0, twc: 0, capH: 0 };
    o.mwh += r.mwh; o.rev += r.rev; if (r.cap) { o.capH += r.cap * 24; if (r.n) { o.tw += (r.cap * r.psum) / r.n; o.twc += r.cap; } }
    m.set(r.date, o);
  }
  return m;
}
function canChart(f, series) {
  let groups = series;
  if (S.view === "asset") { const ids = new Set(series.map((s) => s.key)); groups = [{ label: "Selected farms", color: fuelColor(f), test: (r) => ids.has(r.st) }]; }
  const tr = [], notes = [];
  for (const g of groups) {
    const pts = [...dailySeries(g.test).entries()].map(([d, o]) => ({ d, cf: o.capH ? o.mwh / o.capH : NaN, c: o.mwh > 0 && o.twc ? o.rev / o.mwh / (o.tw / o.twc) : NaN }))
      .filter((p) => isFinite(p.cf) && isFinite(p.c));
    tr.push({ type: "scatter", mode: "markers", name: g.label, x: pts.map((p) => p.cf), y: pts.map((p) => p.c), text: pts.map((p) => prettyDate(p.d)),
      marker: { size: 8, color: tint(g.color, 0.7), line: { color: css("--surface-1"), width: 1 } },
      hovertemplate: `<b>${esc(g.label)}</b> %{text}<br>CF %{x:.0%} · capture %{y:.0%}<extra></extra>` });
    if (pts.length > 10) { const { a, b } = ols(pts.map((p) => p.cf), pts.map((p) => p.c));
      notes.push(`${g.label}: each +10 points of capacity factor goes with ${b < 0 ? "−" : "+"}${fmtN(Math.abs(b * 10), 1)} points of capture rate`); }
  }
  plot("g-can", tr, { xaxis: { tickformat: ".0%", title: { text: "Daily capacity factor" } }, yaxis: { tickformat: ".0%", title: { text: "Daily capture rate" } } });
  $("#can-note").textContent = notes.join(". ") + (notes.length ? "." : "");
}

const regionsFor = () => (S.view === "asset" ? ["NZ", "NI", "SI"] : S.view === "island" ? ["NI", "SI"] : ["NZ"]);
function geoLows(series) {
  const ids = S.view === "asset" ? new Set(series.map((s) => s.key)) : null;
  return D.lows.geothermal.filter((x) => x.end >= S.from && x.start <= S.to && (!ids || ids.has(x.station)));
}
function lowTable(f, series) {
  const regs = new Set(regionsFor());
  let html;
  if (f === "wind") {
    const rows = D.lows.wind.filter((x) => regs.has(x.region) && x.end[0] >= S.from && x.start[0] <= S.to).slice(0, 25);
    html = table([{ h: "Starts", f: (r) => `${prettyDate(r.start[0])} ${tpTime(r.start[1])}` }, { h: "Ends", f: (r) => `${prettyDate(r.end[0])} ${tpTime(r.end[1] + 1)}` },
      { h: "Where", f: (r) => r.region }, { h: "Hours", f: (r) => fmtN(r.hours, 1) }, { h: "Average CF", f: (r) => pct(r.cf, 1) }, { h: "Average price", f: (r) => fmtP(r.price) }], rows);
  } else if (f === "solar") {
    const rows = D.lows.solar.filter((x) => regs.has(x.region) && x.date >= S.from && x.date <= S.to).slice(-25).reverse();
    html = table([{ h: "Day", f: (r) => prettyDate(r.date) }, { h: "Where", f: (r) => r.region }, { h: "Capacity factor", f: (r) => pct(r.cf, 1) },
      { h: "Usual (30-day median)", f: (r) => pct(r.median, 1) }], rows);
  } else {
    const rows = geoLows(series).slice(0, 25);
    html = table([{ h: "Station", f: (r) => esc(st(r.station).name) }, { h: "From", f: (r) => prettyDate(r.start) }, { h: "To", f: (r) => prettyDate(r.end) },
      { h: "Days", f: (r) => r.days }, { h: "Capacity factor", f: (r) => pct(r.cf) }, { h: "Normal", f: (r) => pct(r.normal_cf) }, { h: "Output lost", f: (r) => fmtE(r.lost_mwh) }], rows);
  }
  $("#t-low").innerHTML = html;
}

function farmTable(f, series) {
  const isVar = f !== "geothermal";
  const rows = series.map((s) => { const rr = D.R.filter(s.test), m = metrics(rr), x = st(s.key);
    return { _k: s.key, s, mw: capOn(rr, lastDate(rr)), ...m, first: x.first_seen, op: x.operator }; }).sort((a, b) => b.mwh - a.mwh);
  const cols = [{ h: S.view === "asset" ? "Farm" : "Group", f: (r) => `<i class="sw" style="background:${r.s.color}"></i> ${esc(r.s.label)}` }];
  if (S.view === "asset") cols.push({ h: "Island", f: (r) => st(r._k).island }, { h: "Operator", l: true, f: (r) => esc(r.op || "") });
  cols.push({ h: "Installed", f: (r) => `${fmtN(r.mw)} MW` }, { h: "Output", f: (r) => fmtE(r.mwh) }, { h: "CF", f: (r) => pct(r.cf) },
    { h: "GWAP", f: (r) => fmtP(r.gwap) }, { h: "TWAP", f: (r) => fmtP(r.twap) }, { h: "Capture", f: (r) => capCell(r) },
    { h: "GWAP − TWAP", f: (r) => gapP(r) }, { h: "Revenue", f: (r) => fmt$(r.rev) });
  if (isVar) cols.push({ h: "Curtailed (est.)", f: (r) => (r.pot > 0 ? `${fmtE(r.cur)} (${pct(r.curPct, 1)})` : "–") });
  if (S.view === "asset") cols.push({ h: "First output", f: (r) => (r.first && r.first > D.meta.first_date ? prettyDate(r.first) : "before history") });
  const el = $("#t-farm"); el.innerHTML = table(cols, rows, { click: true }) + (rows.some(lowP) ? `<div class="note">${LOW_NOTE}</div>` : "");
  el.onclick = (e) => { const tr = e.target.closest("tr[data-k]"); if (!tr) return; S.dayKey[f] = tr.dataset.k; dayCard(f, series);
    $("#c-day").scrollIntoView({ behavior: "smooth", block: "start" }); };
}

async function dayCard(f, series) {
  const inp = $("#dDate"); S.day[f] = S.day[f] && S.day[f] >= D.meta.first_date && S.day[f] <= D.meta.last_date ? S.day[f] : S.to;
  inp.min = D.meta.first_date; inp.max = D.meta.last_date; inp.value = S.day[f];
  inp.onchange = () => { S.day[f] = inp.value; dayCard(f, series); };
  $("#dPrev").onclick = () => { S.day[f] = addDays(S.day[f], -1); dayCard(f, series); };
  $("#dNext").onclick = () => { S.day[f] = addDays(S.day[f], 1); dayCard(f, series); };
  const d = S.day[f], [day, mk] = await Promise.all([dayFile(d), mktFile(d.slice(0, 7))]);
  if (!day) { Plotly.purge("g-day"); $("#g-day").innerHTML = `<p class="muted">No data for ${prettyDate(d)}.</p>`; return; }
  let show = bucketed(series);
  if (S.dayKey[f]) { const one = series.find((s) => s.key === S.dayKey[f]); if (one) show = [one]; }
  const last = Math.max(...day.mix.map((r) => r[0]), 46);
  const x = Array.from({ length: last }, (_, i) => tpTime(i + 1)), tr = [];
  const potTot = new Array(last).fill(null);
  for (const s of show) {
    const y = new Array(last).fill(0);
    for (const [tp, id, mw, pot] of day.st) {
      if (tp > last) continue;
      const r = { st: id, date: d };
      if (st(id).fuel !== f || !(s.ids ? s.ids.has(id) : s.test(r))) continue;
      y[tp - 1] += mw; if (pot != null) potTot[tp - 1] = (potTot[tp - 1] || 0) + pot;
    }
    tr.push({ type: "scatter", mode: "lines", stackgroup: "o", name: s.label, x, y, line: { color: s.color, width: 1 }, fillcolor: tint(s.color, 0.55),
      hovertemplate: `<b>${esc(s.label)}</b> %{x}<br>%{y:,.0f} MW<extra></extra>` });
  }
  if (f !== "geothermal" && potTot.some((v) => v != null))
    tr.push({ type: "scatter", mode: "lines", name: "Offered potential", x, y: potTot, line: { color: css("--text-primary"), width: 1.5, dash: "dash" },
      hovertemplate: "<b>Offered potential</b> %{x}<br>%{y:,.0f} MW<extra></extra>" });
  if (mk) { const c = Object.fromEntries(mk.cols.map((k, i) => [k, i]));
    const rows = mk.rows.filter((r) => r[c.date] === d).sort((a, b) => a[c.tp] - b[c.tp]);
    for (const [k, nm, dash] of [["ni_price", "NI price", "solid"], ["si_price", "SI price", "dot"]])
      tr.push({ type: "scatter", mode: "lines", name: nm, x: rows.map((r) => tpTime(r[c.tp])), y: rows.map((r) => r[c[k]]), yaxis: "y2",
        line: { color: css(dash === "solid" ? "--price" : "--text-muted"), width: 2, shape: "hv", dash }, hovertemplate: `<b>${nm}</b> %{x}<br>$%{y:,.0f}/MWh<extra></extra>` }); }
  plot("g-day", tr, { yaxis: { domain: [0.4, 1], title: { text: "MW" }, rangemode: "tozero" }, yaxis2: { domain: [0, 0.3], tickprefix: "$", title: { text: "$/MWh" } },
    xaxis: { nticks: 13, anchor: "y2" }, hovermode: "x unified" });
  const one = S.dayKey[f] && series.find((s) => s.key === S.dayKey[f]);
  $("#c-day .muted").innerHTML = `${prettyDate(d)} · ${one ? `${esc(one.label)} <a href="#" id="dAll">show all</a>` : "half-hourly output" + (f !== "geothermal" ? " with offered potential (dashed)" : "") + " and island prices"}.`;
  const a = $("#dAll"); if (a) a.onclick = (e) => { e.preventDefault(); S.dayKey[f] = null; dayCard(f, series); };
}

// ===================== Hydro & interplay =====================
async function hydroTab() {
  const reg = S.region, rn = reg === "NZ" ? "New Zealand" : reg === "NI" ? "North Island" : "South Island";
  $("#main").innerHTML =
    card("c-stack", `Supply stack by half-hour · ${rn}`, `Average MW in each half-hour across the period, by fuel.${reg === "NZ" ? " Pick an island to see the HVDC transfer." : " Hatched: HVDC import; below zero: HVDC export (imports and exports are averaged separately, so flows both ways don't cancel)."}`, `<div class="chart tall" id="g-stack"></div>`) +
    card("c-thrun", "Is flexible thermal still in the stack?", "Monthly output of the plants that compete on price (Huntly units and peakers), and the share of half-hours they ran above 20 MW. Industrial cogeneration is shown separately: it runs on heat demand, not price.",
      `<div class="chart tall" id="g-thrun"></div>`) +
    card("c-disp", "What the batteries displaced (est.)", "For every half-hour: battery discharge is filled from the next-cheapest offers that weren't dispatched (above zero); battery charging is traced to the most expensive offers that ran (below zero). See How it's calculated for what this ignores.",
      `<div id="disp-tiles"></div><div class="chart tall" id="g-disp"></div><div class="note" id="disp-note"></div><div id="t-disp"></div>`,
      seg("dscope", [["hv", "With HVDC limits"], ["ni", "NI offers only"], ["nz", "National offers"]], S.dscope || "hv")) +
    `<div class="grid2">` +
    card("c-slope", "Response to wind + solar, by month", "Change in hydro and flexible thermal MW per extra MW of national wind + solar, half-hourly. −1 would be a perfect offset. Faded bars: thermal was barely running, or wind and solar were heavily curtailed, so the figure means little.", `<div class="chart" id="g-slope"></div>`) +
    card("c-roll", "Rolling 30-day correlation", "Half-hourly correlation with national wind + solar, over the trailing 30 days. National.", `<div class="chart" id="g-roll"></div>`) + `</div>` +
    `<div class="grid2">` +
    card("c-hs", "Daily hydro vs wind + solar", "Each dot is a day. Lake storage would sit here too, but there's no free daily 2026 storage series (see How it's calculated).", `<div class="chart" id="g-hs"></div><div class="note" id="hs-note"></div>`) +
    card("c-flex", "Which schemes flex", "Each hydro station's MW change per extra MW of national wind + solar over the period, half-hourly. Longer bars to the left flex more.", `<div class="chart" id="g-flex"></div>`) + `</div>` +
    card("c-th", "Flexible thermal response check", "Daily flexible thermal against national wind + solar, and the monthly figures behind the charts above.",
      `<div class="grid2"><div class="chart" id="g-th"></div><div id="t-th"></div></div>`);
  onSeg("dscope", (v) => { S.dscope = v; dispCard(reg); });
  await stackChart(reg); await thermalRunning(reg); await dispCard(reg); await slopeChart(reg); rollChart(); scatterHS(reg); await flexChart(reg); await thermalCheck(reg);
}

function thermalStations() {   // biggest first: fixes each thermal plant's colour
  return D.meta.stations.filter((s) => ["gas", "coal", "diesel"].includes(s.fuel)).sort((a, b) => (b.mw || 0) - (a.mw || 0) || a.name.localeCompare(b.name));
}
async function thermalRunning(reg) {
  const ms = monthsInRange(), files = await Promise.all(ms.map(monthFile));
  const th = thermalStations().filter((s) => reg === "NZ" || s.island === reg);
  const x = ms.map(monthLabel), tr = [];
  th.forEach((s, i) => {
    const y = files.map((f) => f?.thermal?.gwh?.[s.id] || 0);
    if (!y.some((v) => v > 0.05)) return;
    const col = i < 7 ? css(`--s${i + 1}`) : css("--s-other");
    tr.push({ type: "bar", name: s.name, x, y, marker: { color: col, line: { color: css("--surface-1"), width: 1 } },
      hovertemplate: `<b>${esc(s.name)}</b> %{x}<br>%{y:,.1f} GWh<extra></extra>` });
  });
  const cg = D.meta.stations.filter((s) => s.fuel === "cogen" && (reg === "NZ" || s.island === reg)).map((s) => s.id);
  const cgw = monthlyGWh((r) => cg.includes(r.st));
  tr.push({ type: "scatter", mode: "lines+markers", name: "Cogeneration (for reference)", x, y: ms.map((m) => cgw[m] || 0),
    line: { color: fuelColor("cogen"), width: 2, dash: "dot" }, marker: { size: 8, color: fuelColor("cogen") },
    hovertemplate: "<b>Cogeneration</b> %{x}<br>%{y:,.1f} GWh<extra></extra>" });
  const on = files.map((f) => f?.thermal?.on?.[reg]);
  tr.push({ type: "scatter", mode: "lines+markers", name: "Share of half-hours running", x, y: on, yaxis: "y2", showlegend: false,
    line: { color: css("--text-primary"), width: 2 }, marker: { size: 8, color: on.map((v) => (v != null && v < THERMAL_ON ? css("--surface-1") : css("--text-primary"))), line: { color: css("--text-primary"), width: 2 } },
    hovertemplate: "<b>Flexible thermal running</b> %{x}<br>%{y:.0%} of half-hours above 20 MW<extra></extra>" });
  plot("g-thrun", tr, { barmode: "stack", barcornerradius: 0, yaxis: { domain: [0.38, 1], title: { text: "GWh per month" } },
    yaxis2: { domain: [0, 0.28], range: [0, 1], tickformat: ".0%", title: { text: "Running" } }, xaxis: { type: "category", anchor: "y2" },
    shapes: [{ type: "line", xref: "paper", x0: 0, x1: 1, yref: "y2", y0: THERMAL_ON, y1: THERMAL_ON, line: { color: css("--text-muted"), width: 1, dash: "dash" } }] });
}
function monthlyGWh(test) { const m = {}; for (const r of D.rows) if (test(r)) m[r.date.slice(0, 7)] = (m[r.date.slice(0, 7)] || 0) + r.mwh / 1000; return m; }
function curtailByMonth() {   // wind + solar curtailed share of offered potential, per month (all history)
  const m = {}; for (const r of D.rows) { const f = st(r.st).fuel; if ((f === "wind" || f === "solar") && r.pot) { const k = r.date.slice(0, 7);
    (m[k] ||= { c: 0, p: 0 }); m[k].c += r.cur || 0; m[k].p += r.pot; } }
  return Object.fromEntries(Object.entries(m).map(([k, v]) => [k, v.p ? v.c / v.p : NaN]));
}

const DGROUPS = ["hydro", "geothermal", "wind", "solar", "thermal", "cogen", "other"];
const DLABEL = { hydro: "Hydro", geothermal: "Geothermal", wind: "Wind (curtailed)", solar: "Solar (curtailed)", thermal: "Flexible thermal", cogen: "Cogeneration", other: "Other" };
async function dispCard(reg) {
  D.disp ||= await getJSON("data/ren/displace.json").catch(() => null);
  if (!D.disp) { $("#g-disp").innerHTML = `<p class="muted">Not built yet - appears after the next nightly run.</p>`; return; }
  const sc = S.dscope || "hv", c = Object.fromEntries(D.disp.cols.map((k, i) => [k, i]));
  const rows = D.disp.rows.filter((r) => r[0] >= S.from && r[0] <= S.to);
  const sum = (k) => rows.reduce((a, r) => a + (r[c[k]] || 0), 0);
  const dis = sum("dis_mwh"), chg = sum("chg_mwh");
  const D_ = Object.fromEntries(DGROUPS.map((g) => [g, sum(`${sc}_dis_${g}`)])), C_ = Object.fromEntries(DGROUPS.map((g) => [g, sum(`${sc}_chg_${g}`)]));
  const net = (x) => sum(`${x}_dis_thermal`) - sum(`${x}_chg_thermal`);
  $("#disp-tiles").innerHTML = tiles([
    ["Battery discharge", fmtE(dis), `${sc === "hv" && dis ? `${pct(sum("bind_dis_mwh") / dis)} while the link was full northwards · ` : ""}charging ${fmtE(chg)}`],
    ["Flexible thermal displaced", fmtE(D_.thermal), dis ? `${pct(D_.thermal / dis)} of discharge` : ""],
    ["Flexible thermal run for charging", fmtE(C_.thermal), chg ? `${pct(C_.thermal / chg)} of charging` : ""],
    ["Net flexible thermal displaced", fmtE(D_.thermal - C_.thermal), `range ${fmtE(net("nz"))} (national) – ${fmtE(net("ni"))} (NI only)`],
    ["Hydro displaced / run for charging", `${fmtE(D_.hydro)} / ${fmtE(C_.hydro)}`, "hydro water is stored, so this mostly shifts it in time"],
  ]);
  // monthly diverging stacked bars
  const months = [...new Set(rows.map((r) => r[0].slice(0, 7)))].sort(), x = months.map(monthLabel);
  const mv = (k) => months.map((m) => rows.filter((r) => r[0].startsWith(m)).reduce((a, r) => a + (r[c[k]] || 0), 0) / 1000);
  const tr = [];
  for (const g of DGROUPS) {
    const col = g === "thermal" ? css("--f-thermal") : g === "other" ? css("--f-other") : fuelColor(g);
    const up = mv(`${sc}_dis_${g}`), dn = mv(`${sc}_chg_${g}`).map((v) => -v);
    if (up.some((v) => v > 0.001)) tr.push({ type: "bar", name: DLABEL[g], legendgroup: g, x, y: up, marker: { color: col, line: { color: css("--surface-1"), width: 1 } },
      hovertemplate: `<b>${DLABEL[g]}</b> %{x}<br>displaced %{y:,.2f} GWh<extra></extra>` });
    if (dn.some((v) => v < -0.001)) tr.push({ type: "bar", name: DLABEL[g], legendgroup: g, showlegend: !up.some((v) => v > 0.001), x, y: dn,
      marker: { color: tint(col.startsWith("#") ? col : "#888888", 0.55), line: { color: css("--surface-1"), width: 1 } },
      hovertemplate: `<b>${DLABEL[g]}</b> %{x}<br>ran for charging %{customdata:,.2f} GWh<extra></extra>`, customdata: dn.map((v) => -v) });
  }
  plot("g-disp", tr, { barmode: "relative", barcornerradius: 0, xaxis: { type: "category" }, yaxis: { title: { text: "GWh (up: displaced · down: for charging)" }, zeroline: true } });
  $("#disp-note").textContent = `${{ hv: "South Island offers count only up to the HVDC headroom in each half-hour (northward room for discharge, room to swing south for charging), and not at all when island prices show the link was full northwards (NI at least $50 and 1.5× above SI). This is the main estimate.",
    ni: "North Island offers only: the upper bound for thermal, as if the HVDC were always at its limit.",
    nz: "National offers: the lower bound for thermal, as if the HVDC never limited anything." }[sc]} Pale bars below zero: plant that ran to supply the charging.`;
  $("#t-disp").innerHTML = table([{ h: "Month", f: (r) => monthLabel(r.m) }, { h: "Discharge", f: (r) => fmtE(r.dis) },
    { h: "Charging", f: (r) => fmtE(r.chg) },
    { h: "Thermal displaced (HVDC limits)", f: (r) => fmtE(r.hv_d) }, { h: "Thermal for charging", f: (r) => fmtE(r.hv_c) },
    { h: "Net thermal (HVDC limits)", f: (r) => fmtE(r.hv_d - r.hv_c) }, { h: "Range: national – NI only", f: (r) => `${fmtE(r.nz_d - r.nz_c)} – ${fmtE(r.ni_d - r.ni_c)}` }],
    months.map((m) => { const rr = rows.filter((r) => r[0].startsWith(m)), s2 = (k) => rr.reduce((a, r) => a + (r[c[k]] || 0), 0);
      return { m, dis: s2("dis_mwh"), chg: s2("chg_mwh"), hv_d: s2("hv_dis_thermal"), hv_c: s2("hv_chg_thermal"),
        ni_d: s2("ni_dis_thermal"), nz_d: s2("nz_dis_thermal"), ni_c: s2("ni_chg_thermal"), nz_c: s2("nz_chg_thermal") }; }).reverse());
}

async function stackChart(reg) {
  const ms = monthsInRange(), files = await Promise.all(ms.map(monthFile));
  const w = ms.map((m) => datesInRange().filter((d) => d.startsWith(m)).length);
  const keys = { hydro: ["hydro"], geothermal: ["geothermal"], wind: ["wind"], solar: ["solar"], gas: ["gas"], cogen: ["cogen"], battery: ["battery"], coal: ["coal"], other: ["diesel", "other"] };
  const x = Array.from({ length: 48 }, (_, i) => tpTime(i + 1)), tr = [];
  for (const f of STACK) {
    const y = new Array(48).fill(0); let W = 0;
    files.forEach((fl, i) => { if (!fl) return; W += w[i]; for (const k of keys[f]) { const p = fl.profile[`@${k}:${reg}`]; if (p) p.forEach((v, t) => (y[t] += v * w[i])); } });
    if (!W || !y.some((v) => v > 0.5)) continue;
    tr.push({ type: "scatter", mode: "lines", stackgroup: "s", name: FL[f], x, y: y.map((v) => v / W), line: { color: fuelColor(f), width: 0.5 }, fillcolor: fuelColor(f),
      hovertemplate: `<b>${FL[f]}</b> %{x}<br>%{y:,.0f} MW<extra></extra>` });
  }
  if (reg !== "NZ") {
    const prof = (k) => { const y = new Array(48).fill(0); let W = 0;
      files.forEach((fl, i) => { const p = fl?.profile?.[k]; if (!p) return; W += w[i]; p.forEach((v, t) => (y[t] += v * w[i])); });
      return W ? y.map((v) => v / W) : null; };
    const other = reg === "NI" ? "South Island" : "North Island";
    const inn = prof(`@hvdc_in:${reg}`), out = prof(`@hvdc_out:${reg}`), col = css("--f-hvdc");
    if (inn && inn.some((v) => v > 1)) tr.push({ type: "scatter", mode: "lines", stackgroup: "s", name: `HVDC import from ${other}`, x, y: inn,
      line: { color: col, width: 0.5 }, fillcolor: col, fillpattern: { shape: "/", bgcolor: col, fgcolor: css("--surface-1"), size: 7, solidity: 0.25 },
      hovertemplate: `<b>HVDC import</b> %{x}<br>%{y:,.0f} MW<extra></extra>` });
    if (out && out.some((v) => v > 1)) tr.push({ type: "scatter", mode: "lines", stackgroup: "neg", name: `HVDC export to ${other}`, x, y: out.map((v) => -v),
      line: { color: col, width: 0.5 }, fillcolor: tint(col, 0.45),
      hovertemplate: `<b>HVDC export</b> %{x}<br>%{customdata:,.0f} MW<extra></extra>`, customdata: out });
  }
  plot("g-stack", tr, { yaxis: { title: { text: "Average MW" }, zeroline: true }, xaxis: { nticks: 13 }, hovermode: "x unified" });
}

async function monthStats(reg) {
  const ms = monthsInRange(), files = await Promise.all(ms.map(monthFile));
  const keys = D.meta.corr_series, ix = Object.fromEntries(keys.map((k, i) => [k, i])), k = keys.length;
  return ms.map((m, n) => { const fl = files[n]; if (!fl) return null; const cu = fl.corr.C;
    const at = (i, j) => { if (i > j) [i, j] = [j, i]; return cu[i * k - (i * (i - 1)) / 2 + (j - i)]; };
    const X = ix["@intermittent:NZ"], out = { m };
    for (const y of ["hydro", "thermal"]) { const Y = ix[`@${y}:${reg}`];
      out[y] = { slope: at(X, Y) / at(X, X), r: at(X, Y) / Math.sqrt(at(X, X) * at(Y, Y)) }; }
    return out; }).filter(Boolean);
}
async function slopeChart(reg) {
  const st_ = await monthStats(reg); D.monthStats = st_;
  const files = await Promise.all(st_.map((s) => monthFile(s.m))), cur = curtailByMonth();
  st_.forEach((s, i) => { s.on = files[i]?.thermal?.on?.[reg]; s.cur = cur[s.m]; });
  const x = st_.map((s) => monthLabel(s.m)), hy = fuelColor("hydro"), th = css("--f-thermal");
  const hNote = st_.map((s) => (s.cur > CURTAIL_HEAVY ? `<br><i>Wind + solar ${pct(s.cur)} curtailed: extra wind was curtailed rather than hydro backing off</i>` : ""));
  const tNote = st_.map((s) => (s.on != null && s.on < THERMAL_ON ? `<br><i>Flexible thermal ran in only ${pct(s.on)} of half-hours: nothing left to push out</i>` : ""));
  plot("g-slope", [
    { type: "bar", name: `Hydro (${reg})`, x, y: st_.map((s) => s.hydro.slope), marker: { color: st_.map((s) => (s.cur > CURTAIL_HEAVY ? tint(hy, 0.3) : hy)) },
      customdata: st_.map((s, i) => [s.hydro.r, hNote[i]]), hovertemplate: "<b>Hydro</b> %{x}<br>%{y:.2f} MW per MW · r %{customdata[0]:.2f}%{customdata[1]}<extra></extra>" },
    { type: "bar", name: `Flexible thermal (${reg})`, x, y: st_.map((s) => s.thermal.slope), marker: { color: st_.map((s) => (s.on != null && s.on < THERMAL_ON ? tint(th, 0.3) : th)) },
      customdata: st_.map((s, i) => [s.thermal.r, tNote[i]]), hovertemplate: "<b>Flexible thermal</b> %{x}<br>%{y:.2f} MW per MW · r %{customdata[0]:.2f}%{customdata[1]}<extra></extra>" },
  ], { barmode: "group", yaxis: { title: { text: "MW per MW of wind + solar" }, zeroline: true }, xaxis: { type: "category" } });
}
function rollChart() {
  const rows = D.rolling.filter((r) => r[0] >= S.from && r[0] <= S.to);
  const line = (i, nm, f) => ({ type: "scatter", mode: "lines", name: nm, x: rows.map((r) => r[0]), y: rows.map((r) => r[i]), line: { color: f === "thermal" ? css("--f-thermal") : fuelColor(f), width: 2 },
    hovertemplate: `<b>${nm}</b> %{x}<br>r %{y:.2f}<extra></extra>` });
  plot("g-roll", [line(1, "Hydro", "hydro"), line(3, "Flexible thermal", "thermal")], { yaxis: { range: [-1, 1], title: { text: "Correlation" }, zeroline: true }, hovermode: "x unified" });
}
function dailyFuel(reg, fuels) {
  const m = new Map(); for (const r of D.R) { const s = st(r.st); if (fuels.includes(s.fuel) && (reg === "NZ" || s.island === reg)) m.set(r.date, (m.get(r.date) || 0) + r.mwh); }
  return m;
}
function scatterPair(id, yF, yName, color, reg, noteId) {
  const I = dailyFuel("NZ", ["wind", "solar"]), Y = dailyFuel(reg, yF);
  const ds = [...I.keys()].filter((d) => Y.has(d)).sort();
  const x = ds.map((d) => I.get(d) / 1000), y = ds.map((d) => Y.get(d) / 1000);
  const tr = [{ type: "scatter", mode: "markers", name: yName, x, y, text: ds.map(prettyDate), marker: { size: 8, color: tint(color, 0.7), line: { color: css("--surface-1"), width: 1 } },
    hovertemplate: `%{text}<br>wind + solar %{x:,.1f} GWh<br>${yName} %{y:,.1f} GWh<extra></extra>` }];
  let note = "";
  if (x.length > 5) { const { a, b } = ols(x, y), x0 = Math.min(...x), x1 = Math.max(...x);
    tr.push({ type: "scatter", mode: "lines", name: "Fit", x: [x0, x1], y: [a + b * x0, a + b * x1], line: { color: css("--text-primary"), width: 1.5, dash: "dash" }, hoverinfo: "skip" });
    note = `Each extra GWh of national wind + solar in a day goes with ${b < 0 ? "−" : "+"}${fmtN(Math.abs(b), 2)} GWh of ${yName.toLowerCase()} (r ${pearson(x, y).toFixed(2)}).`; }
  plot(id, tr, { xaxis: { title: { text: "Wind + solar, GWh per day (NZ)" } }, yaxis: { title: { text: `${yName}, GWh per day (${reg})` } }, showlegend: false });
  if (noteId) $(noteId).textContent = note;
  return note;
}
const scatterHS = (reg) => scatterPair("g-hs", ["hydro"], "Hydro", fuelColor("hydro"), reg, "#hs-note");
async function flexChart(reg) {
  const c = await combined(); if (!c) return;
  const hs = D.meta.stations.filter((s) => s.fuel === "hydro" && (reg === "NZ" || s.island === reg) && c.has(s.id))
    .map((s) => ({ s, b: c.slope(s.id, "@intermittent:NZ"), r: c.r(s.id, "@intermittent:NZ") })).filter((x) => isFinite(x.b)).sort((a, b) => b.b - a.b);
  plot("g-flex", [{ type: "bar", orientation: "h", x: hs.map((h) => h.b), y: hs.map((h) => h.s.name), customdata: hs.map((h) => [h.r, h.s.mw]),
    marker: { color: hs.map((h) => (h.s.island === "SI" ? islColor("SI") : islColor("NI"))) },
    hovertemplate: "<b>%{y}</b><br>%{x:.3f} MW per MW · r %{customdata[0]:.2f}<br>%{customdata[1]:,.0f} MW installed<extra></extra>" }],
    { margin: { l: 150, r: 16, t: 8, b: 40 }, xaxis: { title: { text: "MW per MW of national wind + solar (blue NI, orange SI)" }, zeroline: true }, showlegend: false,
      height: Math.max(300, 22 * hs.length + 60) });
}
async function thermalCheck(reg) {
  scatterPair("g-th", ["gas", "coal", "diesel"], "Flexible thermal", css("--f-thermal"), reg);
  const s = D.monthStats || [];
  const faded = (ok, v) => (ok ? v : `<span class="muted">${v}</span>`);
  $("#t-th").innerHTML = table([{ h: "Month", f: (r) => monthLabel(r.m) },
    { h: "Thermal running", f: (r) => pct(r.on) }, { h: "Curtailed", f: (r) => pct(r.cur) },
    { h: "Hydro slope", f: (r) => faded(!(r.cur > CURTAIL_HEAVY), fmtN(r.hydro.slope, 2)) }, { h: "Hydro r", f: (r) => faded(!(r.cur > CURTAIL_HEAVY), fmtN(r.hydro.r, 2)) },
    { h: "Thermal slope", f: (r) => faded(!(r.on < THERMAL_ON), fmtN(r.thermal.slope, 2)) }, { h: "Thermal r", f: (r) => faded(!(r.on < THERMAL_ON), fmtN(r.thermal.r, 2)) }], s) +
    `<div class="note">Grey figures: months when thermal ran in under ${pct(THERMAL_ON)} of half-hours, or wind and solar were more than ${pct(CURTAIL_HEAVY)} curtailed.</div>`;
}

// ===================== Notes =====================
function notes() {
  $("#main").innerHTML = `<section class="card notes">
  <h3>What is on this page</h3>
  <p>Every dispatched generating station in New Zealand, grouped by fuel, built each night from the same EMI files the battery page uses. Small embedded generators that don't offer into the market are not included, so totals are a little below national generation.</p>
  <h3>Definitions</h3>
  <ul>
    <li><b>Output (MWh)</b>: cleared generation from EMI's ClearedOffers, 5-minute intervals averaged to half-hours, × 0.5 h.</li>
    <li><b>Installed capacity</b>: nameplate MW from EMI's dispatched-plant list, counted from the commissioning date (or the first day a unit generates, if earlier). A unit split across two connection points counts once.</li>
    <li><b>Capacity factor</b>: output ÷ (installed MW × hours).</li>
    <li><b>GWAP</b>: Σ (MWh × node price) ÷ Σ MWh. <b>TWAP</b>: the plain average of every half-hour's price at the station's node(s), whether or not it ran. For groups of stations, TWAP is weighted by capacity.</li>
    <li><b>Capture rate</b> = GWAP ÷ TWAP; <b>shape discount</b> = 1 − capture rate. Geothermal runs flat, so it sits near 100% and is the benchmark. When the average price is very low (below $${LOW_TWAP}/MWh, as in the South Island in December 2026), the ratio divides two near-zero numbers and can exceed 100%: a heavily curtailed farm that only runs in the few higher-priced half-hours shows, say, $11 against $5 = 214%. Those figures are marked * (hollow markers on the chart). Use the GWAP − TWAP gap in dollars instead.</li>
    <li><b>Aggregates</b> (national, by island, by technology) add up the half-hourly MWh and revenue first. They never average farms.</li>
    <li><b>Curtailment (estimate)</b>: wind and solar offers carry a "forecast of generation potential". Curtailed MWh = Σ max(0, potential − cleared) × 0.5 h, using the last offer for each half-hour. It includes both grid-driven and self-curtailment (for example, offering less when prices go negative), and relies on the generator's own forecast.</li>
    <li><b>Correlations</b>: half-hourly correlations come from monthly statistics combined exactly, so they cover whole months. The daily basis uses exactly the days selected. A farm counts as zero before it starts.</li>
    <li><b>Hydro response</b>: the slope of hydro MW against national wind + solar MW, half-hourly. −0.6 means hydro ran 0.6 MW lower for each extra MW of wind and solar. This shows association, not proof that hydro moved because of wind.</li>
    <li><b>Flexible thermal vs cogeneration</b>: "flexible thermal" is the gas, coal and diesel plant that competes on price (Huntly units, Stratford, Junction Road, McKee, Whirinaki). Industrial cogeneration (Glenbrook Steel, Kinleith, Fonterra Whareroa, Kapuni; listed in <code>config/renewables.yaml</code>) runs on its host's heat demand, so it is shown as its own group and left out of every thermal response figure.</li>
    <li><b>When a response figure means little</b>: when flexible thermal ran in fewer than ${pct(THERMAL_ON)} of half-hours in a month, there is almost nothing left for wind or batteries to push out, so its slope is near zero by construction. When more than ${pct(CURTAIL_HEAVY)} of wind and solar's offered potential was curtailed, extra wind was curtailed rather than met by hydro backing off. Both cases are faded.</li>
    <li><b>What the batteries displaced (estimate)</b>: for every half-hour, using every generator's last energy offer and its cleared MW (wind and solar capped at their offered forecast). Battery discharge is filled from the cheapest offer tranches that were not dispatched: that is the plant the discharge kept out. Battery charging is traced to the most expensive tranches that were dispatched: that is the plant that ran to supply it. The main estimate lets South Island offers in only up to the HVDC headroom in that half-hour (see HVDC). It's also run on North Island offers only (upper bound for thermal) and on national offers (lower bound, as if the HVDC never binds). It ignores transmission constraints and losses, unit commitment (a Huntly unit that was off can't start for one half-hour, so the estimate can overstate thermal), reserves (batteries carrying reserve frees other plant from it, which isn't counted), and that hydro water not used now is used later. Read it as "the next offer in the stack", not a market re-solve.</li>
    <li><b>HVDC</b>: each half-hour's transfer is North Island load minus North Island generation, from EMI's dispatch nodal volumes (positive = northward, so net of NI losses); the South Island side is SI generation minus SI load. Imports and exports are averaged separately, so a month with flow both ways doesn't cancel out. Checked monthly against EMI's metered HVDC flows (Data quality on the Overview tab). In the battery estimate, transfer limits are the highest flow seen in each direction over the trailing 90 days, capped at ${"1,200"} MW north and 850 MW south, with a 400 MW floor southward (<code>config/renewables.yaml</code>). Discharge can draw South Island offers up to the northward headroom (limit − flow; larger when the link was running south). Charging can be supplied from the South Island only as far as the flow can still move south (south limit + flow). Flow-based limits miss what usually binds (reserve cover, poles on the day), so when island prices separate (NI at least $50 and 1.5× above SI, the same rule as the battery page's event tags) the link is treated as full and only North Island offers count. Looser rules (gap $20 and 1.2×) raise net thermal displaced by about 60%; that's the main sensitivity. The daily transfer estimate runs 10–30% below the metered flow at Haywards because North Island AC losses are not in it. Limits come from the same estimate, so the headroom is consistent.</li>
    <li><b>Wind lulls</b>: the fleet capacity factor stays below ${pct(D.meta.settings.lull_cf || 0.1)} for ${D.meta.settings.lull_hours || 6}+ hours. <b>Geothermal outages</b>: runs of days below ${pct(D.meta.settings.geo_outage_cf || 0.6)} of the station's median output.</li>
  </ul>
  <h3>Sources</h3>
  <ul>
    <li>EMI wholesale datasets (Electricity Authority), public blob store: ClearedOffers, FinalEnergyPrices, Offers, DispatchedGenerationPlant, Generation_MD.</li>
    <li>Island prices on the day view: the reference nodes used on the battery page (Ōtāhuhu and Benmore).</li>
    <li>Cross-check: monthly metered generation (Generation_MD) is compared with dispatched MWh at the same connection points once it is published, about 5 weeks after month end. See Data quality on the Overview tab.</li>
  </ul>
  <h3>Not included yet</h3>
  <ul>
    <li><b>Lake storage</b>: EMI's Hydrological Modelling Dataset is updated once a year and currently ends in 2025. Daily 2026 storage is only in NZX Hydro (paid) or Transpower's weekly reports, which this pipeline can't read automatically yet.</li>
    <li><b>Weather normalisation</b>: wind speed and irradiance (for example from Open-Meteo) to separate "a windy month" from "more farms".</li>
  </ul>
  <h3>New farms</h3>
  <p>Nothing to configure. A new wind, solar or geothermal station is picked up from EMI's plant list and its first cleared output, and is listed under Data quality. If a unit is missing from the plant list, it shows as "other" until it's mapped in <code>config/renewables.yaml</code>.</p>
  </section>`;
}

// ---------- controls & boot ----------
function setRange(p) {
  const last = D.meta.last_date, first = D.meta.first_date;
  S.to = last;
  S.from = p === "all" ? first : p === "ytd" ? `${last.slice(0, 4)}-01-01` : addDays(last, -(+p) + 1);
  if (S.from < first) S.from = first;
  $("#from").value = S.from; $("#to").value = S.to;
}
async function boot() {
  try {
    const [meta, daily, lows, rolling] = await Promise.all(["meta", "daily", "lows", "rolling"].map((n) => getJSON(`data/ren/${n}.json`)));
    D.meta = meta; D.lows = lows; D.rolling = rolling.rows;
    D.st = Object.fromEntries(meta.stations.map((s) => [s.id, s]));
    D.rows = daily.rows.map((r) => ({ date: r[0], st: r[1], mwh: r[2], rev: r[3], psum: r[4], n: r[5], pot: r[6], cur: r[7], cap: r[8] }));
    for (const f of FOCUS) S.sel[f] = new Set(stationsOf(f).map((s) => s.id));
  } catch (e) {
    $("#coverage").textContent = "The renewables data hasn't been built yet - it appears after the next nightly run.";
    $("#main").innerHTML = `<p class="muted">${esc(e.message)}</p>`; return;
  }
  $("#coverage").textContent = `Data ${prettyDate(D.meta.first_date)} – ${prettyDate(D.meta.last_date)} · updated ${D.meta.generated_utc.replace("T", " ")} UTC`;
  $("#footer").textContent = "Source: Electricity Authority EMI wholesale datasets. Dispatched plant only. Curtailment is an estimate from offered potential.";
  $("#from").min = $("#to").min = D.meta.first_date; $("#from").max = $("#to").max = D.meta.last_date;
  setRange("90");
  $("#preset").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return;
    $("#preset").querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", x === b)); setRange(b.dataset.p); render(); });
  for (const id of ["from", "to"]) $(`#${id}`).addEventListener("change", () => {
    S.from = $("#from").value || D.meta.first_date; S.to = $("#to").value || D.meta.last_date; if (S.from > S.to) [S.from, S.to] = [S.to, S.from];
    $("#preset").querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", false)); render(); });
  $("#view").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return;
    $("#view").querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", x === b)); S.view = b.dataset.v; render(); });
  $("#region").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return;
    $("#region").querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", x === b)); S.region = b.dataset.r; render(); });
  document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll(".tabs button").forEach((x) => x.setAttribute("aria-selected", x === b)); S.tab = b.dataset.tab;
    history.replaceState(null, "", `#${S.tab}`); render(); }));
  const h = location.hash.slice(1); if (["overview", "wind", "solar", "geothermal", "hydro", "notes"].includes(h)) document.querySelector(`.tabs button[data-tab="${h}"]`).click();
  else render();
}
boot();
