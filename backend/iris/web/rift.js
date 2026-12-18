// Summoner's Rift review: your League games and the in-depth post-game review (deaths on the map,
// laning against your opponent, objectives, vision, economy) with IRIS's write-up.
// Uses $, esc, ask, markdown, showView from index.html and helpers from ui.js (window.irisUI).
(() => {
const UI = () => window.irisUI;
const DD = "https://ddragon.leagueoflegends.com/cdn/";
const FALLBACK_VER = "16.24.1";
const GRADE = { good: "Good", bad: "Needs work", mixed: "Mixed", neutral: "No verdict" };
const TAG = { outnumbered: "outnumbered", solo: "1v1", enemy_jungle: "enemy jungle", isolated: "alone",
  objective_lost: "objective lost", holding_gold: "holding gold", shutdown: "shutdown", late: "late game" };
const ISSUE = {
  death_before_objective: "Deaths before objectives", dies_in_enemy_jungle: "Dies in enemy jungle", caught_alone: "Caught alone",
  died_with_gold: "Dies holding gold", gave_shutdown: "Gives shutdowns", late_deaths: "Late-game deaths", early_deaths: "Early deaths",
  time_dead: "Lots of time dead", cs10: "Low CS at 10", cs_deficit: "Behind in CS", gold_deficit: "Behind in gold at 15",
  lost_1v1s: "Loses 1v1s", no_early_pressure: "Little early pressure", plates: "Loses plates", far_from_objectives: "Far from objectives",
  missed_big_objective: "Missed Baron/Elder", kill_participation: "Low kill participation", vision_score: "Low vision",
  no_control_wards: "No Control Wards", vision_vs_opponent: "Out-visioned", stopped_warding: "Stops warding",
  first_item: "Slow first item", sat_on_gold: "Sits on gold", damage_share: "Low damage", cs_per_min: "Low CS/min",
};
let data = null, current = null, pollTimer = null, writeTimer = null;
const attr = (s) => esc(String(s ?? ""));
const when = (ms) => ms ? new Date(ms).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
const ver = (v) => v || (data && data.games.find(g => g.ddragon)?.ddragon) || FALLBACK_VER;
const champImg = (id, v, size = 36) => id ? `<img class="lol-ic" style="width:${size}px;height:${size}px" src="${DD}${attr(ver(v))}/img/champion/${attr(id)}.png" alt="" loading="lazy" onerror="this.style.visibility='hidden'">` : "";
const itemImg = (id, v, size = 24, title = "") => id ? `<img class="lol-item" style="width:${size}px;height:${size}px" src="${DD}${attr(ver(v))}/img/item/${attr(id)}.png" alt="" title="${attr(title)}" loading="lazy" onerror="this.style.visibility='hidden'">` : "";
const result = (win) => `<span class="wl ${win ? "w" : "l"}">${win ? "W" : "L"}</span>`;
const fmtK = (n) => n == null ? "–" : n >= 1000 ? (n / 1000).toFixed(1) + "k" : String(n);

async function open() {
  try { data = await UI().api("/api/rift/games"); }
  catch (e) { $("gameList").innerHTML = `<div class="empty-note">${esc(e.message)}</div>`; $("gameDetail").innerHTML = ""; return; }
  renderList();
  clearTimeout(pollTimer);
  if (data.sync.running || data.waiting) pollTimer = setTimeout(() => window.gamesView.mode() === "lol" && open(), 3000);
  if ((!current || !data.games.some(g => g.match_id === current)) && data.games.length) openGame(data.new_review || data.games[0].match_id);
  else if (!data.games.length) $("gameDetail").innerHTML = emptyDetail();
}

function emptyDetail() {
  return `<div class="empty-note" style="padding-top:70px;max-width:540px;margin:0 auto">
    <h3 style="color:var(--text)">Summoner's Rift review</h3>
    While you play, IRIS quietly records your gold, level, score and deaths (nothing is shown in-game). After the game it downloads Riot's full match timeline and reviews your <b>deaths</b>, <b>laning</b>, <b>map &amp; objectives</b>, <b>vision</b> and <b>economy &amp; build</b>.
    <br><br>${data && !data.riot_id ? "Add your <b>Riot ID</b> (Name#TAG) and Riot API key in Settings (⚙), then press Sync." : "Press <b>Sync</b> to download your recent Summoner's Rift games."}</div>`;
}

function renderList() {
  const t = data.trends || {};
  const s = data.sync;
  let html = `<div class="comp-tools"><div class="row"><div><b>${esc(data.riot_id || "No Riot ID set")}</b><div class="note">${
    s.running ? "Syncing…" : data.waiting ? "Waiting for Riot to publish your last game…" : s.error ? "" : s.last_sync ? "Synced " + new Date(s.last_sync * 1000).toLocaleTimeString() : ""}</div></div>
    <button class="btn secondary" id="riftSync"${s.running ? " disabled" : ""}>Sync</button></div>${s.error ? `<div class="err-text">${esc(s.error)}</div>` : ""}</div>`;
  if (t.games) {
    html += `<div class="trend"><div class="stats-row" style="margin:0"><div class="stat"><b>${Math.round(t.win_rate * 100)}%</b><span>Win rate</span></div>
      <div class="stat"><b>${t.kda}</b><span>KDA</span></div><div class="stat"><b>${t.deaths_per_game}</b><span>Deaths/game</span></div>
      <div class="stat"><b>${t.cs_per_min}</b><span>CS/min</span></div></div>
      <div class="note" style="margin-top:6px">Last ${t.games} games: ${t.recent.map(g => result(g.win)).join("")}</div>
      ${t.death_patterns.length ? `<div class="note" style="margin-top:6px">How you die: ${t.death_patterns.slice(0, 4).map(d => `<span class="issue">${esc(TAG[d.tag] || d.tag)} ${Math.round(d.share * 100)}%</span>`).join(" ")}</div>` : ""}
      ${t.recurring_issues.length ? `<div class="note" style="margin-top:6px">Keeps happening: ${t.recurring_issues.slice(0, 4).map(i => `<span class="issue">${esc(ISSUE[i.issue] || i.issue)} ×${i.games}</span>`).join(" ")}</div>` : ""}
      <button class="pill" id="riftAskTrends" style="margin-top:8px">Ask IRIS what to fix</button></div>`;
  }
  html += `<div class="cards">` + (data.games.map(g => `<div class="card game${current === g.match_id ? " sel" : ""}" data-id="${attr(g.match_id)}">
    <div class="card-top">${result(g.win)}${champImg(g.champion, g.ddragon, 30)}<div class="card-name">${esc(g.champion_name || g.champion || "Game")}${g.role ? ` <span class="note">${esc(g.role)}</span>` : ""}</div>
    <div class="card-stats">${g.kills != null ? `${g.kills}/${g.deaths}/${g.assists} · ` : ""}${esc(g.queue)}<br>${when(g.game_datetime)}${g.duration ? " · " + esc(g.duration) : ""}</div></div></div>`).join("")
    || `<div class="empty-note">No games yet.</div>`) + `</div>`;
  $("gameList").innerHTML = html;
  $("riftSync").onclick = async () => { await UI().api("/api/rift/sync", {}); open(); };
  $("riftAskTrends")?.addEventListener("click", () => { showView("chat"); ask("Look at my recent League games. What's the habit costing me the most games, and how do I fix it?"); });
  document.querySelectorAll("#gameList .card").forEach(c => c.onclick = () => openGame(c.dataset.id));
}

async function openGame(id) {
  current = id; renderList(); clearTimeout(writeTimer);
  if (data.new_review === id) { UI().api("/api/rift/seen", {}); data.new_review = null; window.refreshBanner?.(); }
  let r;
  try { r = await UI().api("/api/rift/games/" + encodeURIComponent(id)); }
  catch (e) { $("gameDetail").innerHTML = `<div class="empty-note">${esc(e.message)}</div>`; return; }
  const v = r.ddragon;
  const minutes = r.duration_s / 60;
  let html = `<div class="detail-head">${champImg(r.champion, v, 48)}<div><h2><span class="wl big ${r.win ? "w" : "l"}">${r.win ? "Victory" : "Defeat"}</span> ${esc(r.champion_name)} · ${esc(r.role)}</h2>
    <div class="detail-sub">${esc(r.queue)} · ${when(r.game_datetime)} · ${esc(r.duration)} · patch ${esc(r.patch || "?")}${r.recorded ? " · recorded by IRIS" : ""}</div></div>
    <div class="detail-actions"><button class="btn secondary" id="riftCoach">Ask IRIS about this game</button></div></div>
    <div class="stats-row"><div class="stat"><b>${r.kills}/${r.deaths}/${r.assists}</b><span>KDA</span></div>
    <div class="stat"><b>${r.cs} <small>(${r.cs_per_min})</small></b><span>CS (per min)</span></div><div class="stat"><b>${fmtK(r.gold)}</b><span>Gold</span></div>
    <div class="stat"><b>${fmtK(r.damage)}</b><span>Damage</span></div><div class="stat"><b>${r.vision ?? "–"}</b><span>Vision</span></div>
    <div class="stat"><b>${r.time_dead_s != null ? Math.floor(r.time_dead_s / 60) + ":" + String(r.time_dead_s % 60).padStart(2, "0") : "–"}</b><span>Time dead</span></div></div>
    <div class="lol-items">${r.items.map(i => itemImg(i, v, 30)).join("")}</div>`;
  html += `<div id="riftWriteup"></div>`;
  if (r.costliest.length) html += `<div class="rsec costly"><div class="rsec-h"><h3>Costliest moments</h3></div><ul class="pts">${r.costliest.map(c => `<li class="bad">${esc(c)}</li>`).join("")}</ul></div>`;
  for (const sec of r.sections) {
    html += `<div class="rsec"><div class="rsec-h"><h3>${esc(sec.title)}</h3><span class="grade ${sec.grade}">${GRADE[sec.grade]}</span></div>`;
    if (sec.key === "deaths") html += deathsBlock(sec);
    if (sec.key === "laning") html += laningBlock(sec);
    if (sec.key === "map") html += mapBlock(sec);
    if (sec.key === "vision") html += `<div class="stats-row"><div class="stat"><b>${sec.per_min}</b><span>Vision/min</span></div><div class="stat"><b>${sec.wards_placed ?? "–"}</b><span>Wards placed</span></div>
      <div class="stat"><b>${sec.wards_killed ?? "–"}</b><span>Wards cleared</span></div><div class="stat"><b>${sec.control_wards_bought}</b><span>Control Wards</span></div></div>
      <div class="note">Wards placed: ${Object.entries(sec.wards_by_phase).map(([k, n]) => `${k} min: <b>${n}</b>`).join(" · ")}</div>`;
    if (sec.key === "economy") html += economyBlock(sec, v, minutes);
    html += sec.points.length ? `<ul class="pts">${sec.points.map(p => `<li class="${p.kind}">${esc(p.text)}</li>`).join("")}</ul>` : `<p class="note">Nothing stood out.</p>`;
    html += `</div>`;
  }
  html += teamsBlock(r, v);
  html += `<p class="note" style="margin-top:20px">${esc(r.data_note)}</p>`;
  $("gameDetail").innerHTML = html;
  $("gameDetail").scrollTop = 0;
  $("riftCoach").onclick = () => { showView("chat"); ask(`Let's talk about my League game ${r.match_id} (${r.champion_name}, ${r.win ? "win" : "loss"}). What decided it, and what should I do differently?`); };
  showWriteup(r.match_id, r.writeup);
}

// Summoner's Rift is ~14,870 units square; y points up in the game, down in SVG.
const MAP = 14870;
function minimap(deaths, kills, v) {
  const S = 300;
  const p = (x, y) => [x / MAP * S, S - y / MAP * S];
  let svg = `<svg viewBox="0 0 ${S} ${S}" class="minimap"><image href="${DD}${attr(ver(v))}/img/map/map11.png" width="${S}" height="${S}"/><rect width="${S}" height="${S}" class="shade"/>`;
  for (const k of kills) if (k.x != null) { const [x, y] = p(k.x, k.y); svg += `<circle cx="${x}" cy="${y}" r="4.5" class="kill${k.assist ? " assist" : ""}"><title>${k.time} ${k.assist ? "assist on" : "killed"} ${esc(k.victim)}</title></circle>`; }
  deaths.forEach((d, i) => {
    if (d.x == null) return;
    const [x, y] = p(d.x, d.y);
    svg += `<g class="death"><circle cx="${x}" cy="${y}" r="8"/><text x="${x}" y="${y + 3.5}" text-anchor="middle">${i + 1}</text><title>${d.time} killed by ${esc(d.killer)} in ${esc(d.where || "?")}</title></g>`;
  });
  return svg + `</svg>`;
}

function deathsBlock(sec) {
  if (!sec.deaths.length && !sec.kills.length) return "";
  const rows = sec.deaths.map((d, i) => `<tr class="${sec.worst.includes(d.t) ? "worst" : ""}"><td><span class="dnum">${i + 1}</span></td><td>${esc(d.time)}</td><td>${esc(d.where || "–")}</td>
    <td>${esc(d.killer)}${d.enemies > 1 ? ` +${d.enemies - 1}` : ""}</td><td>${d.allies_near ?? "–"}</td><td>${d.gold_held ?? "–"}</td><td>${d.dead_for}s</td>
    <td>${d.lost.map(o => esc(o.name)).join(", ") || "–"}</td><td>${d.tags.map(t => `<span class="tag">${esc(TAG[t] || t)}</span>`).join(" ")}</td></tr>`).join("");
  return `<div class="deaths-wrap">${minimap(sec.deaths, sec.kills, data && data.games[0]?.ddragon)}
    <div class="map-legend"><span class="lg death">●</span> your deaths (numbered) <span class="lg kill">●</span> kills <span class="lg assist">●</span> assists</div></div>
    ${sec.deaths.length ? `<table class="stats lol-deaths"><tr><th>#</th><th>Time</th><th>Where</th><th>Killed by</th><th title="Teammates within ~2500 units (estimated)">Allies near</th><th>Gold held</th><th>Dead</th><th>Lost while dead</th><th></th></tr>${rows}</table>` : ""}`;
}

function laningBlock(sec) {
  let html = "";
  const at = sec.at || {};
  if (sec.opponent && (at["10"] || at["15"])) {
    const row = (label, key) => `<tr><td>${label}</td>${["10", "15"].map(m => at[m] ? `<td>${at[m][key] ?? "–"}</td><td>${at[m].opp ? at[m].opp[key] ?? "–" : "–"}</td><td class="${diffCls(at[m], key)}">${at[m].opp ? fmtDiff(at[m][key] - at[m].opp[key]) : ""}</td>` : "<td></td><td></td><td></td>").join("")}</tr>`;
    html += `<table class="stats lane-cmp"><tr><th></th><th colspan="3">10:00</th><th colspan="3">15:00</th></tr>
      <tr><th></th><th>You</th><th>${esc(sec.opponent.champion)}</th><th>±</th><th>You</th><th>${esc(sec.opponent.champion)}</th><th>±</th></tr>
      ${row("CS", "cs")}${row("Gold", "gold")}${row("Level", "level")}</table>`;
  }
  if (sec.diff && sec.diff.length > 2) html += diffChart(sec.diff, sec.opponent ? sec.opponent.champion : "opponent");
  return html;
}
const fmtDiff = (d) => d > 0 ? "+" + d : String(d);
const diffCls = (row, key) => !row.opp ? "" : row[key] > row.opp[key] ? "pos" : row[key] < row.opp[key] ? "neg" : "";

function diffChart(series, opp) {
  const W = 640, H = 130, pad = 22;
  const max = Math.max(500, ...series.map(s => Math.abs(s.gold)));
  const x = (m) => pad + (W - 2 * pad) * (m - series[0].min) / Math.max(1, series[series.length - 1].min - series[0].min);
  const y = (g) => H / 2 - (H / 2 - 12) * g / max;
  const pts = series.map(s => `${x(s.min)},${y(s.gold)}`).join(" ");
  let svg = `<svg viewBox="0 0 ${W} ${H}" class="diffchart"><line x1="${pad}" x2="${W - pad}" y1="${y(0)}" y2="${y(0)}" class="zero"/>
    <polygon points="${x(series[0].min)},${y(0)} ${pts} ${x(series[series.length - 1].min)},${y(0)}" class="area"/><polyline points="${pts}" class="line"/>`;
  for (const s of series) if (s.min % 5 === 0) svg += `<text x="${x(s.min)}" y="${H - 3}" text-anchor="middle" class="lbl">${s.min}:00</text>`;
  svg += `<text x="${pad}" y="11" class="lbl">+${max}</text><text x="${pad}" y="${H - 14}" class="lbl">−${max}</text>`;
  for (const s of series) svg += `<circle cx="${x(s.min)}" cy="${y(s.gold)}" r="5" class="hit"><title>${s.min}:00 gold ${fmtDiff(s.gold)}, CS ${fmtDiff(s.cs)}, XP ${fmtDiff(s.xp)}</title></circle>`;
  return svg + `</svg><div class="note">Your gold minus ${esc(opp)}'s, minute by minute (hover for CS and XP).</div>`;
}

function mapBlock(sec) {
  const you = { involved: "took part", near: "nearby", far: "far away", dead: "dead", unknown: "?" };
  let html = `<div class="stats-row"><div class="stat"><b>${sec.kill_participation != null ? Math.round(sec.kill_participation * 100) + "%" : "–"}</b><span>Kill participation</span></div>
    <div class="stat"><b>${sec.towers.taken}–${sec.towers.lost}</b><span>Towers taken–lost</span></div></div>`;
  if (sec.objectives.length) html += `<div class="obj-line">${sec.objectives.map(o => `<div class="obj ${o.ours ? "ours" : "theirs"}" title="${attr(o.time + " " + o.name + (o.distance != null ? ` · you were ~${o.distance} units away` : ""))}">
    <b>${esc(o.time)}</b> ${esc(o.name)}<span>${o.ours ? "your team" : "enemy"} · you: ${you[o.you] || o.you}</span></div>`).join("")}</div>`;
  const ph = Object.entries(sec.presence || {});
  if (ph.length) html += `<div class="presence">${ph.map(([name, rows]) => `<div><div class="note">${esc(name)} min</div><div class="pbar">${rows.map(r => `<span style="flex:${r.share}" class="z-${zoneCls(r.where)}" title="${attr(r.where)} ${Math.round(r.share * 100)}%">${r.share >= 0.14 ? esc(r.where.replace("the ", "").replace("your ", "own ")) : ""}</span>`).join("")}</div></div>`).join("")}
    <div class="note">Where you were in each phase (minute snapshots, while alive).</div></div>`;
  return html;
}
const zoneCls = (w) => w.includes("enemy") ? "enemy" : w.includes("base") ? "base" : w.includes("jungle") ? "jungle" : w.includes("river") ? "river" : "lane";

function economyBlock(sec, v, minutes) {
  let html = `<div class="stats-row"><div class="stat"><b>${sec.gold_per_min}</b><span>Gold/min</span></div><div class="stat"><b>${sec.cs_per_min}</b><span>CS/min</span></div>
    <div class="stat"><b>${Math.round(sec.damage_share * 100)}%</b><span>Team damage</span></div><div class="stat"><b>${Math.round(sec.gold_share * 100)}%</b><span>Team gold</span></div></div>`;
  if (sec.completed_items.length) {
    html += `<div class="item-line">${sec.completed_items.map(i => `<div class="it" style="left:${Math.min(96, 100 * i.t / 60000 / Math.max(minutes, 1))}%">${itemImg(i.id, v, 28, i.name)}<span>${esc(i.time)}</span></div>`).join("")}</div>
      <div class="note">Completed items over the game.</div>`;
  }
  return html;
}

function teamsBlock(r, v) {
  const teams = [r.teams.filter(p => p.team === r.teams[0].team), r.teams.filter(p => p.team !== r.teams[0].team)];
  const row = (p) => `<tr class="${p.you ? "you" : ""}"><td>${champImg(p.champion, v, 24)}</td><td>${esc(p.you ? "You" : p.name || "–")}<div class="note">${esc(p.champion_name)} · ${esc(p.role)}</div></td>
    <td>${p.kills}/${p.deaths}/${p.assists}</td><td>${p.cs}</td><td>${fmtK(p.damage)}</td><td>${fmtK(p.gold)}</td><td>${p.vision ?? "–"}</td><td class="its">${p.items.map(i => itemImg(i, v, 20)).join("")}</td></tr>`;
  return teams.map((t, i) => `<h3 class="sec">${i === 0 ? "Your team" : "Enemy team"} ${result(i === 0 ? r.win : !r.win)}</h3>
    <table class="stats lol-team"><tr><th></th><th>Player</th><th>KDA</th><th>CS</th><th>Dmg</th><th>Gold</th><th>Vis</th><th>Items</th></tr>${t.map(row).join("")}</table>`).join("");
}

function showWriteup(id, w) {
  if (current !== id) return;
  const el = $("riftWriteup"); if (!el) return;
  const head = (extra) => `<div class="writeup-h"><b>IRIS's review</b>${extra || ""}</div>`;
  const writing = () => { el.innerHTML = head() + `<div class="writeup"><p class="note">Writing…</p></div>`; };
  if (!w || w.status === "none") {
    writing();
    UI().api("/api/rift/writeup", { match_id: id }).then(() => pollWriteup(id)).catch(e => showWriteup(id, { status: "error", error: e.message }));
  } else if (w.status === "writing") { writing(); pollWriteup(id); }
  else if (w.status === "done") {
    el.innerHTML = head(`<button class="pill" id="riftRewrite">Rewrite</button>`) + `<div class="writeup">${markdown(w.text)}</div>`;
    el.querySelectorAll(".writeup li").forEach(li => {
      const m = li.innerHTML.match(/^\s*([+\-−])\s+/);
      if (m) { li.classList.add(m[1] === "+" ? "good" : "bad"); li.innerHTML = li.innerHTML.slice(m[0].length); }
    });
    $("riftRewrite").onclick = () => { writing(); UI().api("/api/rift/writeup", { match_id: id }).then(() => pollWriteup(id)); };
  } else if (w.status === "error") {
    el.innerHTML = head(`<button class="pill" id="riftRewrite">Try again</button>`) + `<p class="note">Couldn't write the review: ${esc(w.error || "")}</p>`;
    $("riftRewrite").onclick = () => showWriteup(id, { status: "none" });
  } else {
    el.innerHTML = `<p class="note">Add your Claude API key in Settings and IRIS will write each review up for you.</p>`;
  }
}
function pollWriteup(id) {
  clearTimeout(writeTimer);
  writeTimer = setTimeout(async () => {
    try { showWriteup(id, await UI().api("/api/rift/games/" + encodeURIComponent(id) + "/writeup")); } catch {}
  }, 2500);
}

window.riftView = { open, openGame: (id) => { current = null; return open().then(() => openGame(id)); } };
})();
