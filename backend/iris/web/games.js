// Review: your match history, trends and the post-game review (augments, line, economy) with
// IRIS's write-up. Uses $, esc, ask, markdown from index.html and helpers from ui.js (window.irisUI).
(() => {
const UI = () => window.irisUI;
const ISSUE = {
  weak_augment: "Weak augment picks", augment_misfit: "Augments that don't fit the line", better_line: "Line didn't fit augments",
  line_strength: "Weak line", contested: "Contested line", carry_items: "Carry short on items", board_not_full: "Board not full",
  unbuilt_components: "Unbuilt components", gold_unspent: "Died with gold", level_behind_stage: "Under-leveled for the stage",
  level_behind_lobby: "Behind the lobby on levels", hoarded: "Hoarded gold",
};
const GRADE = { good: "Good", bad: "Needs work", mixed: "Mixed", neutral: "No verdict" };
let writeTimer = null;
let data = null, current = null, pollTimer = null;
const attr = (s) => esc(String(s ?? ""));
const place = (p) => `<span class="place p${p}">${p}</span>`;
const when = (ms) => ms ? new Date(ms).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "";

// The Review tab covers TFT and Summoner's Rift; the switch at the top of the list picks one.
const mode = () => localStorage.getItem("reviewGame") || "tft";
function setMode(m) {
  localStorage.setItem("reviewGame", m);
  document.querySelectorAll("#reviewSwitch button").forEach(b => b.classList.toggle("on", b.dataset.game === m));
}
document.querySelectorAll("#reviewSwitch button").forEach(b => b.onclick = () => {
  if (b.dataset.game === mode()) return;
  setMode(b.dataset.game); current = null; clearTimeout(pollTimer);
  $("gameList").innerHTML = ""; $("gameDetail").innerHTML = "";
  open();
});

async function open() {
  setMode(mode());
  if (mode() === "lol") return window.riftView.open();
  await UI().ensureGameData();
  await load();
}

async function load() {
  try { data = await UI().api("/api/games"); }
  catch (e) { $("gameList").innerHTML = `<div class="empty-note">${esc(e.message)}</div>`; return; }
  renderList();
  clearTimeout(pollTimer);
  if (data.sync.running || data.waiting) pollTimer = setTimeout(() => mode() === "tft" && load(), 3000);
  if (!current && data.games.length) openGame(data.new_review || data.games[0].match_id);
  else if (!data.games.length) $("gameDetail").innerHTML = emptyDetail();
}

function emptyDetail() {
  return `<div class="empty-note" style="padding-top:70px;max-width:520px;margin:0 auto">
    <h3 style="color:var(--text)">Post-game review</h3>
    After every game IRIS downloads it from Riot and writes a review on three things: your <b>augment selections</b>, the <b>line</b> you played, and your <b>economy</b>, each graded against recent high-rank games.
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
  current = id; renderList(); clearTimeout(writeTimer);
  if (data.new_review === id) { UI().api("/api/games/seen", {}); data.new_review = null; window.refreshBanner?.(); }
  let r;
  try { r = await UI().api("/api/games/" + encodeURIComponent(id)); }
  catch (e) { $("gameDetail").innerHTML = `<div class="empty-note">${esc(e.message)}</div>`; return; }
  const { champ } = UI();
  const line = r.comp;
  let html = `<div class="detail-head">${place(r.placement)}<div><h2>${ordinal(r.placement)} place${line ? " · " + esc(line.name) : ""}</h2>
    <div class="detail-sub">${esc(r.queue)} · ${when(r.game_datetime)} · patch ${esc(r.patch || "?")}</div></div>
    <div class="detail-actions"><button class="btn secondary" id="coachBtn">Ask IRIS about this game</button></div></div>
    <div class="stats-row"><div class="stat"><b>${r.level}</b><span>Level</span></div><div class="stat"><b>${esc(r.eliminated_at || "–")}</b><span>${r.placement === 1 ? "Won" : "Out at"}</span></div>
    <div class="stat"><b>${r.gold_left}</b><span>Gold left</span></div><div class="stat"><b>${r.damage_to_players ?? "–"}</b><span>Damage dealt</span></div></div>
    <div class="card-units" style="gap:10px;padding:8px 0 14px">${r.board.map(u => champ(u.unit, { size: 46, star: u.star, items: u.items, carry: r.carry && r.carry.unit === u.unit, showStars: true })).join("")}</div>`;
  html += `<div id="writeup"></div>`;
  for (const sec of r.sections || []) {
    html += `<div class="rsec"><div class="rsec-h"><h3>${esc(sec.title)}</h3><span class="grade ${sec.grade}">${GRADE[sec.grade]}</span></div>`;
    if (sec.key === "augments" && sec.choices?.length) {
      html += sec.choices.map(c => `<div class="offer"><span class="offer-st">${esc(c.stage || "")}</span>${c.options.map(o => `<div class="aug-pick${o.picked ? " picked" : ""}">
        <div><div>${esc(o.name)}${o.picked ? ` <b class="tick">PICKED</b>` : ""}</div><div class="st">${o.stats ? o.stats.avg_placement.toFixed(2) + " avg" + (o.stats.with_line ? ` · ${o.stats.with_line.toFixed(2)} in your line` : "") : "no data"}</div></div></div>`).join("")}${c.rerolled ? `<span class="note">rerolled</span>` : ""}</div>`).join("");
    } else if (sec.key === "augments" && sec.augments?.length) {
      html += `<div class="aug-picks">${sec.augments.map(a => `<div class="aug-pick">${a.icon ? `<img src="${UI().attr(a.icon)}" alt="">` : ""}<div><div>${esc(a.name)}</div><div class="st">${esc(a.stage || "")}${a.at_stage ? ` · ${a.at_stage.avg_placement.toFixed(2)} avg` : a.overall ? ` · ${a.overall.avg_placement.toFixed(2)} avg` : ""}${a.best_line ? ` · best with ${esc(a.best_line.name)}` : ""}</div></div></div>`).join("")}</div>`;
    }
    if (sec.key === "economy" && sec.econ) html += goldChart(sec.econ);
    html += `<ul class="pts">${sec.points.map(p => `<li class="${p.kind}">${esc(p.text)}</li>`).join("")}</ul></div>`;
  }
  html += `<h3 class="sec">Lobby</h3><table class="stats lobby"><tr><th>#</th><th>Player</th><th>Line</th><th>Lvl</th><th>Board</th></tr>${r.lobby.map(p => `<tr class="${p.you ? "you" : ""}"><td>${p.placement}</td><td>${esc(p.you ? "You" : p.name || "–")}</td><td>${esc(p.comp || (p.carry ? p.carry + " (other)" : "–"))}</td><td>${p.level ?? ""}</td><td><div class="card-units">${p.units.map(u => champ(u, { size: 22 })).join("")}</div></td></tr>`).join("")}</table>`;
  html += `<p class="note" style="margin-top:20px">${esc(r.data_note)}</p>`;
  $("gameDetail").innerHTML = html;
  $("gameDetail").scrollTop = 0;
  $("coachBtn").onclick = () => { showView("chat"); ask(`Let's talk about my game ${r.match_id} (${ordinal(r.placement)} place). What decided it, and what should I do differently next time?`); };
  showWriteup(r.match_id, r.writeup);
}

// Gold at the start of each round (bars) with the 50-gold interest line and level-ups marked.
function goldChart(econ) {
  const rs = econ.rounds.filter(r => r.round >= "2-1" || r.round.length > 3);
  if (!rs.length) return "";
  const W = 640, H = 120, pad = 18, bw = Math.max(4, Math.min(18, (W - 2 * pad) / rs.length - 2));
  const max = Math.max(60, ...rs.map(r => r.high));
  const y = (g) => H - pad - (H - 2 * pad) * g / max;
  let svg = `<svg viewBox="0 0 ${W} ${H}" class="goldchart"><line x1="${pad}" x2="${W - pad}" y1="${y(50)}" y2="${y(50)}" class="cap"/><text x="${W - pad}" y="${y(50) - 3}" text-anchor="end" class="lbl">50</text>`;
  let lastLv = null;
  rs.forEach((r, i) => {
    const x = pad + i * ((W - 2 * pad) / rs.length);
    svg += `<rect x="${x}" y="${y(r.start)}" width="${bw}" height="${H - pad - y(r.start)}" class="${r.start >= 50 ? "full" : ""}"><title>${r.round}: ${r.start} → ${r.end} gold, spent ${r.spent}${r.level ? ", level " + r.level : ""}</title></rect>`;
    if (r.level && r.level !== lastLv && lastLv !== null) svg += `<text x="${x + bw / 2}" y="${y(r.start) - 4}" text-anchor="middle" class="lv">${r.level}</text>`;
    if (r.round.endsWith("-1")) svg += `<text x="${x}" y="${H - 4}" class="lbl">${r.round}</text>`;
    lastLv = r.level || lastLv;
  });
  return svg + `</svg><div class="note">Gold at the start of each round (hover a bar for details; numbers mark level-ups).</div>`;
}

function showWriteup(id, w) {
  if (current !== id) return;
  const el = $("writeup"); if (!el) return;
  const head = (extra) => `<div class="writeup-h"><b>IRIS's review</b>${extra || ""}</div>`;
  if (!w || w.status === "none") {   // not written yet: write it now, automatically
    el.innerHTML = head() + `<div class="writeup"><p class="note">Writing…</p></div>`;
    UI().api("/api/games/writeup", { match_id: id }).then(() => pollWriteup(id)).catch(e => showWriteup(id, { status: "error", error: e.message }));
  } else if (w.status === "writing") {
    el.innerHTML = head() + `<div class="writeup"><p class="note">Writing…</p></div>`;
    pollWriteup(id);
  } else if (w.status === "done") {
    el.innerHTML = head(`<button class="pill" id="rewrite">Rewrite</button>`) + `<div class="writeup">${markdown(w.text)}</div>`;
    el.querySelectorAll(".writeup li").forEach(li => {   // "+ ..." / "- ..." bullets become good/bad marks
      const m = li.innerHTML.match(/^\s*([+\-−])\s+/);
      if (m) { li.classList.add(m[1] === "+" ? "good" : "bad"); li.innerHTML = li.innerHTML.slice(m[0].length); }
    });
    $("rewrite").onclick = () => { el.innerHTML = head() + `<div class="writeup"><p class="note">Writing…</p></div>`;
      UI().api("/api/games/writeup", { match_id: id }).then(() => pollWriteup(id)); };
  } else if (w.status === "error") {
    el.innerHTML = head(`<button class="pill" id="rewrite">Try again</button>`) + `<p class="note">Couldn't write the review: ${esc(w.error || "")}</p>`;
    $("rewrite").onclick = () => showWriteup(id, { status: "none" });
  } else {
    el.innerHTML = `<p class="note">Add your Claude API key in Settings and IRIS will write each review up for you.</p>`;
  }
}
function pollWriteup(id) {
  clearTimeout(writeTimer);
  writeTimer = setTimeout(async () => {
    try { showWriteup(id, await UI().api("/api/games/" + encodeURIComponent(id) + "/writeup")); } catch {}
  }, 2500);
}
const ordinal = (n) => n + ({ 1: "st", 2: "nd", 3: "rd" }[n] || "th");

window.gamesView = {
  open, mode,
  openGame: async (id) => { setMode("tft"); showView("games"); await load(); openGame(id); },
  openRift: async (id) => { setMode("lol"); showView("games"); await window.riftView.openGame(id); },
};
})();
