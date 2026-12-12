// Games: your match history, trends and the post-game review. Uses $, esc, ask from index.html
// and champ/itemImg/api from comps.js (window.irisUI).
(() => {
const UI = () => window.irisUI;
const ISSUE = {
  contested: "Contested comp", weak_comp: "Low-tier comp", missing_core: "Missing core units",
  carry_items: "Carry short on items", carry_stars: "Carry under-starred", board_not_full: "Board not full",
  unbuilt_components: "Unbuilt components", gold_unspent: "Died with gold", under_leveled: "Under-leveled",
  weak_augment: "Weak augment picks",
};
let data = null, current = null, pollTimer = null;
const attr = (s) => esc(String(s ?? ""));
const place = (p) => `<span class="place p${p}">${p}</span>`;
const when = (ms) => ms ? new Date(ms).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "";

async function open() {
  await UI().ensureGameData();
  await load();
}

async function load() {
  try { data = await UI().api("/api/games"); }
  catch (e) { $("gameList").innerHTML = `<div class="empty-note">${esc(e.message)}</div>`; return; }
  renderList();
  clearTimeout(pollTimer);
  if (data.sync.running || data.waiting) pollTimer = setTimeout(load, 3000);
  if (!current && data.games.length) openGame(data.new_review || data.games[0].match_id);
  else if (!data.games.length) $("gameDetail").innerHTML = emptyDetail();
}

function emptyDetail() {
  return `<div class="empty-note" style="padding-top:70px;max-width:520px;margin:0 auto">
    <h3 style="color:var(--text)">Post-game coach</h3>
    IRIS downloads your games from Riot and reviews each one against the high-rank meta: comp choice and contest, carry items and stars, level, unspent gold, augments and near-miss traits.
    <br><br>${data && !data.riot_id ? "Add your <b>Riot ID</b> (Name#TAG) and Riot API key in Settings (⚙), then press Sync." : "Press <b>Sync</b> to download your recent games."}
    <br><br>While IRIS is open, each TFT game you finish is fetched and reviewed by itself a few minutes after it ends.</div>`;
}

function renderList() {
  const t = data.trends || {};
  const s = data.sync;
  let html = `<div class="comp-tools"><div class="row"><div><b>${esc(data.riot_id || "No Riot ID set")}</b><div class="note">${
    s.running ? "Syncing…" : data.waiting ? "Waiting for Riot to publish your last game…" : s.error ? "" : s.last_sync ? "Synced " + new Date(s.last_sync * 1000).toLocaleTimeString() : ""}</div></div>
    <button class="btn secondary" id="syncBtn"${s.running ? " disabled" : ""}>Sync</button></div>${s.error ? `<div class="err-text">${esc(s.error)}</div>` : ""}</div>`;
  if (t.games) {
    html += `<div class="trend"><div class="stats-row" style="margin:0"><div class="stat"><b>${t.avg_placement.toFixed(2)}</b><span>Avg place</span></div>
      <div class="stat"><b>${Math.round(t.top4_rate * 100)}%</b><span>Top 4</span></div><div class="stat"><b>${t.wins}</b><span>Wins</span></div></div>
      <div class="note" style="margin-top:6px">Last ${t.games} games: ${t.recent_placements.map(p => place(p)).join("")}</div>
      ${t.recurring_issues.length ? `<div class="note" style="margin-top:8px">Keeps happening: ${t.recurring_issues.slice(0, 4).map(i => `<span class="issue">${esc(ISSUE[i.issue] || i.issue)} ×${i.games}</span>`).join(" ")}</div>` : ""}
      <button class="pill" id="askTrends" style="margin-top:8px">Ask IRIS what to fix</button></div>`;
  }
  html += `<div class="cards">` + (data.games.map(g => `<div class="card game${current === g.match_id ? " sel" : ""}" data-id="${attr(g.match_id)}">
    <div class="card-top">${place(g.placement)}<div class="card-name">${esc(g.comp || (g.carry ? g.carry.name : "Game"))}</div><div class="card-stats">${esc(g.queue)} · ${when(g.game_datetime)}</div></div>
    ${g.board ? `<div class="card-units">${g.board.map(u => UI().champ(u.unit, { size: 26, star: u.star, carry: g.carry && g.carry.unit === u.unit })).join("")}</div>` : ""}</div>`).join("")
    || `<div class="empty-note">No games yet.</div>`) + `</div>`;
  $("gameList").innerHTML = html;
  $("syncBtn").onclick = async () => { await UI().api("/api/games/sync", {}); load(); };
  $("askTrends")?.addEventListener("click", () => { showView("chat"); ask("Look at my recent games. What's the one habit costing me the most placements, and how do I fix it?"); });
  document.querySelectorAll("#gameList .card").forEach(c => c.onclick = () => openGame(c.dataset.id));
}

async function openGame(id) {
  current = id; renderList();
  if (data.new_review === id) { UI().api("/api/games/seen", {}); data.new_review = null; window.refreshBanner?.(); }
  let r;
  try { r = await UI().api("/api/games/" + encodeURIComponent(id)); }
  catch (e) { $("gameDetail").innerHTML = `<div class="empty-note">${esc(e.message)}</div>`; return; }
  const { champ, itemImg } = UI();
  const kinds = { bad: "Cost you", good: "Went well", info: "Worth knowing" };
  let html = `<div class="detail-head">${place(r.placement)}<div><h2>${r.placement === 1 ? "1st place" : ordinal(r.placement) + " place"}${r.comp ? " · " + esc(r.comp.name) : ""}</h2>
    <div class="detail-sub">${esc(r.queue)} · ${when(r.game_datetime)} · patch ${esc(r.patch || "?")}${r.comp ? ` · ${esc(r.comp.tier)} tier comp` : ""}</div></div>
    <div class="detail-actions"><button class="btn" id="coachBtn">Coach me on this game</button></div></div>
    <div class="stats-row"><div class="stat"><b>${r.level}</b><span>Level</span></div><div class="stat"><b>${esc(r.eliminated_at || "–")}</b><span>${r.placement === 1 ? "Ended" : "Out at"}</span></div>
    <div class="stat"><b>${r.gold_left}</b><span>Gold left</span></div><div class="stat"><b>${r.damage_to_players ?? "–"}</b><span>Damage dealt</span></div></div>`;
  html += `<h3 class="sec">Final board</h3><div class="card-units" style="gap:10px;padding-bottom:10px">${r.board.map(u => champ(u.unit, { size: 48, star: u.star, items: u.items, carry: r.carry && r.carry.unit === u.unit })).join("")}</div>`;
  html += `<div class="traits">${r.traits.map(t => `<div class="trait ${["", "bronze", "bronze", "silver", "unique", "gold", "prismatic"][t.style] || "bronze"}"><span>${t.units} ${esc(t.name)}</span></div>`).join("")}</div>`;
  for (const k of ["bad", "good", "info"]) {
    const fs = r.findings.filter(f => f.kind === k);
    if (fs.length) html += `<h3 class="sec">${kinds[k]}</h3><ul class="findings ${k}">${fs.map(f => `<li>${esc(f.text)}</li>`).join("")}</ul>`;
  }
  if (r.augments.length) {
    html += `<h3 class="sec">Augments</h3>` + (r.augment_stats_hidden ? `<p class="note">Augment stats are hidden while you're in a game.</p>` : "")
      + `<table class="stats"><tr><th>Augment</th><th>Avg place in this comp</th><th>Avg place overall</th></tr>${r.augments.map(a => `<tr><td>${esc(a.name)}</td><td>${a.in_comp ? a.in_comp.avg_placement.toFixed(2) : "–"}</td><td>${a.overall ? a.overall.avg_placement.toFixed(2) : "–"}</td></tr>`).join("")}</table>`;
  }
  html += `<h3 class="sec">Lobby</h3><table class="stats lobby"><tr><th>#</th><th>Player</th><th>Comp</th><th>Lvl</th><th>Board</th></tr>${r.lobby.map(p => `<tr class="${p.you ? "you" : ""}"><td>${p.placement}</td><td>${esc(p.you ? "You" : p.name || "–")}</td><td>${esc(p.comp || (p.carry ? p.carry + " (off-meta)" : "–"))}</td><td>${p.level ?? ""}</td><td><div class="card-units">${p.units.map(u => champ(u, { size: 22 })).join("")}</div></td></tr>`).join("")}</table>`;
  if (r.timeline) html += `<h3 class="sec">Recorded timeline</h3><p class="note">${r.timeline.length} snapshots from IRIS's recorder.</p>`;
  html += `<p class="note" style="margin-top:20px">${esc(r.data_note)}</p>`;
  $("gameDetail").innerHTML = html;
  $("gameDetail").scrollTop = 0;
  $("coachBtn").onclick = () => { showView("chat"); ask(`Coach me on my game ${r.match_id} (${ordinal(r.placement)} place). What decided it, and what should I do differently next time?`); };
}
const ordinal = (n) => n + ({ 1: "st", 2: "nd", 3: "rd" }[n] || "th");

window.gamesView = { open, openGame: async (id) => { showView("games"); await open(); openGame(id); } };
})();
