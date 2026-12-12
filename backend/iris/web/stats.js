// Stats explorer: units, items, augments and traits from recent high-rank games, with best-in-slot
// items per unit. Uses $ and esc from index.html and helpers from ui.js (window.irisUI).
(() => {
const UI = () => window.irisUI;
const KINDS = { units: "Units", items: "Items", augments: "Augments", traits: "Traits" };
const STAGES = ["2-1", "3-2", "4-2"];
let data = null, loading = false, retryTimer = null;
let state = { kind: "units", q: "", sort: "avg_placement", dir: 1, cost: 0, stage: "", minGames: null, open: null };

const f2 = (x) => x == null ? "–" : x.toFixed(2);
const pct = (x) => x == null ? "–" : (x * 100).toFixed(1) + "%";
const avgCls = (x) => x <= 4.3 ? "g" : x >= 4.7 ? "b" : "";

async function open(force) {
  if (loading) return;
  if (data && !force) return render();
  loading = true;
  $("statsPage").innerHTML = `<div class="empty-note">Loading stats…</div>`;
  await UI().ensureGameData();
  try { data = await UI().api("/api/stats"); }
  catch (e) {
    data = null; loading = false;
    let msg = e.message;
    try {
      const u = await (await fetch("/api/update")).json();
      if (u.running) {
        const last = u.log.length ? u.log[u.log.length - 1] : "";
        msg = "Building stats from ranked games. The first update can take several minutes; this page fills in "
          + "when it's done." + (last ? `<br><span style="color:var(--muted);font-size:12px">${esc(last)}</span>` : "");
        clearTimeout(retryTimer); retryTimer = setTimeout(() => open(true), 3000);
        $("statsPage").innerHTML = `<div class="empty-note" style="padding-top:80px">${msg}</div>`;
        return;
      }
    } catch {}
    $("statsPage").innerHTML = `<div class="empty-note" style="padding-top:80px">${esc(msg)}</div>`;
    return;
  }
  loading = false;
  if (state.minGames == null) state.minGames = defaultMin();
  render();
}

function defaultMin() {
  const boards = data.sample.boards || 0;
  return Math.max(5, Math.round(boards / 400 / 5) * 5);
}

function rowsFor(kind) {
  let rows = (data[kind] || []).map(r => ({ ...r }));
  if (kind === "augments" && state.stage) {
    rows = rows.filter(r => r.stages && r.stages[state.stage]).map(r => ({ ...r, games: r.stages[state.stage].games,
      avg_placement: r.stages[state.stage].avg_placement, top4_rate: null, win_rate: null, play_rate: null }));
  }
  if (kind === "traits") rows = rows.map(r => ({ ...r, id: r.trait + ":" + r.tier, name: `${r.name} (${r.units})` }));
  if (kind === "units" && state.cost) rows = rows.filter(r => r.cost === state.cost);
  const q = state.q.trim().toLowerCase();
  if (q) rows = rows.filter(r => r.name.toLowerCase().includes(q));
  rows = rows.filter(r => r.games >= state.minGames);
  const k = state.sort;
  rows.sort((a, b) => {
    const x = a[k] ?? (k === "avg_placement" ? 9 : -1), y = b[k] ?? (k === "avg_placement" ? 9 : -1);
    if (k === "name") return state.dir * x.localeCompare(y);
    return state.dir * (k === "avg_placement" ? x - y : y - x);
  });
  return rows;
}

function idOf(kind, r) { return kind === "units" ? r.unit : kind === "items" ? r.item : kind === "augments" ? r.augment : r.id; }

function nameCell(kind, r) {
  if (kind === "units") return `<div class="namecell">${UI().champ(r.unit, { size: 30 })}<span>${esc(r.name)}</span><span class="note">${r.cost}g</span></div>`;
  const icon = r.icon ? `<img class="ic" src="${UI().attr(r.icon)}" alt="" loading="lazy">` : "";
  return `<div class="namecell">${icon}<span>${esc(r.name)}</span></div>`;
}

function render() {
  if (!data) return;
  const kind = state.kind;
  const s = data.sample;
  const ranks = s.min_rank ? `${s.min_rank[0].toUpperCase() + s.min_rank.slice(1)}+` : "high-rank";
  let html = `<div class="stats-head"><h2>Stats</h2><span class="note">${esc((data.set || "").replace(/^TFTSet/, "Set "))} · patch ${esc((data.patches || []).join(", "))} · ${Number(s.matches).toLocaleString()} ${ranks} games (${esc((s.platform || "").toUpperCase())})</span></div>
    <div class="stats-tools"><div class="seg" id="kindSeg">${Object.entries(KINDS).map(([k, v]) => `<button data-k="${k}" class="${k === kind ? "on" : ""}">${v}</button>`).join("")}</div>
    <input type="search" id="statQ" placeholder="Search ${KINDS[kind].toLowerCase()}…" value="${UI().attr(state.q)}">`;
  if (kind === "units") html += `<div class="seg" id="costSeg">${[0, 1, 2, 3, 4, 5].map(c => `<button data-c="${c}" class="${c === state.cost ? "on" : ""}">${c ? c + "g" : "All"}</button>`).join("")}</div>`;
  if (kind === "augments") html += `<div class="seg" id="stageSeg">${["", ...STAGES].map(st => `<button data-s="${st}" class="${st === state.stage ? "on" : ""}">${st || "Any stage"}</button>`).join("")}</div>`;
  html += `<label class="note">Min games <select id="minG">${[1, 5, 10, 20, 50, 100, 200].concat(state.minGames).filter((v, i, a) => a.indexOf(v) === i).sort((a, b) => a - b)
    .map(v => `<option${v === state.minGames ? " selected" : ""}>${v}</option>`).join("")}</select></label></div>`;

  if (kind === "augments" && data.augments_hidden) {
    html += `<div class="empty-note" style="padding-top:40px">Augment stats are hidden while a game is running (Riot's rules). They come back when the game ends.</div>`;
    $("statsPage").innerHTML = html; wire(); return;
  }
  const rows = rowsFor(kind);
  const cols = [["name", "Name"], ["avg_placement", "Avg place"], ["top4_rate", "Top 4"], ["win_rate", "Win"]];
  if (kind !== "items") cols.push(["play_rate", "Play rate"]); else cols.push(["play_rate", "Boards"]);
  cols.push(["games", "Games"]);
  const maxGames = Math.max(1, ...rows.map(r => r.games));
  html += `<table class="grid"><thead><tr>${cols.map(([k, v]) => `<th data-sort="${k}" class="${state.sort === k ? "sorted" : ""}">${v}${state.sort === k ? (state.dir === 1 ? " ▾" : " ▴") : ""}</th>`).join("")}</tr></thead><tbody>`;
  for (const r of rows.slice(0, 300)) {
    const id = idOf(kind, r), isOpen = state.open === id;
    html += `<tr class="srow${isOpen ? " open" : ""}" data-id="${UI().attr(id)}"><td>${nameCell(kind, r)}</td>
      <td><span class="avg ${avgCls(r.avg_placement)}">${f2(r.avg_placement)}</span></td><td>${pct(r.top4_rate)}</td><td>${pct(r.win_rate)}</td>
      <td>${pct(r.play_rate)}</td><td>${r.games.toLocaleString()}<span class="bar" style="width:${Math.round(40 * r.games / maxGames)}px"></span></td></tr>`;
    if (isOpen) html += `<tr><td colspan="${cols.length}" class="expand">${detail(kind, r)}</td></tr>`;
  }
  html += `</tbody></table>`;
  if (!rows.length) html += `<div class="empty-note">Nothing with ${state.minGames}+ games${state.q ? " matching that search" : ""}.</div>`;
  html += `<p class="note" style="margin-top:14px">Average placement of final boards that had it (lower is better). Correlation, not proof: small samples are noisy, so raise "Min games" to filter them.</p>`;
  $("statsPage").innerHTML = html;
  wire();
}

function line(icons, r) {
  return `<div class="bis-row">${icons}<span class="pl avg ${avgCls(r.avg_placement)}">${f2(r.avg_placement)}</span><span class="n">${r.games} g</span></div>`;
}

function detail(kind, r) {
  const { itemImg, champ } = UI();
  if (kind === "units") {
    const ui = data.unit_items[r.unit] || {};
    const builds = (ui.best_builds || []).slice(0, 6), items = (ui.best_items || []).slice(0, 10);
    const stars = Object.entries(r.stars || {}).sort();
    return `<div class="bis">
      <div><h4>Best builds (3 items)</h4>${builds.map(b => line(b.items.map(i => itemImg(i, 26)).join("") + `<span class="note">${esc(b.names.join(", "))}</span>`, b)).join("") || `<div class="note">Not enough full builds yet.</div>`}</div>
      <div><h4>Best items</h4>${items.map(i => line(itemImg(i.item, 24) + `<span>${esc(i.name)}</span><span class="note">${i.vs_baseline <= 0 ? "" : "+"}${i.vs_baseline.toFixed(2)}</span>`, i)).join("") || `<div class="note">Not enough games yet.</div>`}</div>
      <div><h4>By star level</h4>${stars.map(([st, v]) => line(`<span>${"★".repeat(Number(st))}</span>`, v)).join("")}</div></div>
      <p class="note">Item ± is the change in average placement versus ${esc(r.name)} without it filtered (negative is better).</p>`;
  }
  if (kind === "items") {
    return `<div class="bis"><div><h4>Best holders</h4>${(r.best_holders || []).map(h => line(champ(h.unit, { size: 24 }) + `<span>${esc(h.name)}</span>`, h)).join("") || `<div class="note">Not enough games yet.</div>`}</div></div>`;
  }
  if (kind === "augments") {
    return `<div class="bis"><div><h4>By pick stage</h4>${STAGES.filter(st => r.stages && r.stages[st]).map(st => line(`<span>Taken at ${st}</span>`, r.stages[st])).join("") || `<div class="note">–</div>`}</div>
      <div><h4>Best lines with it</h4>${(r.best_lines || []).map(l => line(`<span>${esc(l.name)}</span>`, l)).join("") || `<div class="note">Not enough games yet.</div>`}</div></div>`;
  }
  return "";
}

function wire() {
  document.querySelectorAll("#kindSeg button").forEach(b => b.onclick = () => { state.kind = b.dataset.k; state.open = null; state.q = ""; render(); });
  document.querySelectorAll("#costSeg button").forEach(b => b.onclick = () => { state.cost = Number(b.dataset.c); render(); });
  document.querySelectorAll("#stageSeg button").forEach(b => b.onclick = () => { state.stage = b.dataset.s; render(); });
  $("minG").onchange = (e) => { state.minGames = Number(e.target.value); render(); };
  const q = $("statQ");
  q.oninput = (e) => { state.q = e.target.value; const pos = e.target.selectionStart; render(); const n = $("statQ"); n.focus(); n.setSelectionRange(pos, pos); };
  document.querySelectorAll("table.grid th").forEach(th => th.onclick = () => {
    const k = th.dataset.sort; if (state.sort === k) state.dir *= -1; else { state.sort = k; state.dir = 1; } render();
  });
  document.querySelectorAll("table.grid tr.srow").forEach(tr => tr.onclick = () => {
    if (state.kind === "traits") return;
    state.open = state.open === tr.dataset.id ? null : tr.dataset.id; render();
  });
}

window.statsView = { open, modeChanged: () => { if (data) open(true); },
  dataUpdated: () => { data = null; if ($("statsView").classList.contains("active")) open(true); } };
})();
