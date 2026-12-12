// Comps: tier-list browser, comp guide with team planner, and the comp editor.
// Uses $, esc and ask() from index.html.
(() => {
const ROWS = 4, COLS = 7;
const STYLE_LABEL = { "standard": "Standard", "fast-8": "Fast 8", "fast-9": "Fast 9", "reroll-1": "1-cost reroll", "reroll-2": "2-cost reroll", "reroll-3": "3-cost reroll" };
let GD = null;                 // game data: champions, items, traits
let CH = {}, IT = {};          // lookups by id
let LIST = null;               // { meta: [...], custom: [...] }
let filter = { q: "", tier: "", mine: false };
let selected = null, detail = null;
let draft = null, selHex = null, pickerMode = "champs", planTimer = null, draftPlan = null;

const api = async (path, body) => {
  const res = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const out = await res.json();
  if (!res.ok) throw new Error(out.error || res.statusText);
  return out;
};
const pct = (x) => x == null ? "–" : Math.round(x * 100) + "%";
const attr = (s) => esc(String(s ?? ""));

// ------------------------------------------------------------ rendering helpers

function champ(id, o = {}) {
  const c = CH[id]; if (!c) return "";
  const size = o.size || 40;
  const items = (o.items || []).map(i => IT[i] ? `<img src="${attr(IT[i].icon)}" title="${attr(IT[i].name)}" alt="">` : "").join("");
  const cls = ["champ", `cost-${Math.min(c.cost, 5)}`, o.carry ? "carry" : "", o.cls || ""].join(" ");
  return `<div class="${cls}" style="width:${size}px;height:${size}px;background-image:url('${attr(c.icon)}')" title="${attr(c.name)} · ${c.cost}g${o.carry ? " · carry" : ""}">`
    + (o.star >= 3 ? `<div class="stars">${"★".repeat(o.star)}</div>` : "")
    + (items ? `<div class="its">${items}</div>` : "") + `</div>`;
}
function itemImg(id, size = 24) {
  const i = IT[id]; if (!i) return "";
  return `<img class="item-ic" style="width:${size}px;height:${size}px" src="${attr(i.icon)}" title="${attr(i.name)}" alt="${attr(i.name)}">`;
}
function traitsHtml(traits, showInactive = true) {
  return `<div class="traits">` + traits.filter(t => showInactive || t.active).map(t =>
    `<div class="trait ${t.style}" title="${attr(t.name)}: ${t.breakpoints.join(" / ")}"><img src="${attr(t.icon || "")}" alt=""><span>${esc(t.name)}</span>`
    + `<span class="bp">${t.breakpoints.map(b => b <= t.count && b === t.active ? `<b>${b}</b>` : b).join(" › ")}</span>`
    + `<span class="bp">(${t.count})</span></div>`).join("") + `</div>`;
}
function tierBadge(c) {
  return c.source === "custom" ? `<span class="tier tier-my" title="Your comp">MY</span>` : `<span class="tier tier-${c.tier}">${c.tier}</span>`;
}

// Units without a saved position: tanks and melee in front, ranged in the back, center out.
function autoPlace(units) {
  const taken = new Set(units.filter(u => u.pos).map(u => u.pos.join(",")));
  const order = [3, 2, 4, 1, 5, 0, 6];
  for (const u of units) {
    if (u.pos) continue;
    const c = CH[u.unit] || {};
    const ranged = (c.range || 1) >= 3 || /Caster|Marksman|Support|Specialist/i.test(c.role || "");
    const rows = u.carry || ranged ? [3, 2, 1, 0] : [0, 1, 2, 3];
    outer: for (const r of rows) for (const col of order) {
      if (!taken.has(r + "," + col)) { u.pos = [r, col]; taken.add(r + "," + col); break outer; }
    }
  }
  return units;
}
function boardHtml(units, editable) {
  const at = {}; units.forEach((u, i) => { if (u.pos) at[u.pos.join(",")] = { ...u, idx: i }; });
  let html = `<div class="board" id="${editable ? "edBoard" : "viewBoard"}">`;
  for (let r = 0; r < ROWS; r++) {
    html += `<div class="hex-row ${r % 2 ? "odd" : ""}">`;
    for (let col = 0; col < COLS; col++) {
      const u = at[r + "," + col], c = u && CH[u.unit];
      if (!c) { html += `<div class="hex" data-pos="${r},${col}"></div>`; continue; }
      const sel = editable && selHex === u.idx ? " sel" : "";
      html += `<div class="hex unit cost-${Math.min(c.cost, 5)}${u.carry ? " carry" : ""}${sel}" data-pos="${r},${col}" data-idx="${u.idx}" ${editable ? 'draggable="true"' : ""} title="${attr(c.name)}">`
        + `<div class="hc" style="background-image:url('${attr(c.icon)}')"></div>`
        + (u.star >= 3 ? `<div class="st">${"★".repeat(u.star)}</div>` : "")
        + `<div class="hex-label">${(u.items || []).map(i => IT[i] ? `<img src="${attr(IT[i].icon)}" alt="">` : "").join("")}</div></div>`;
    }
    html += `</div>`;
  }
  return html + `</div>`;
}
function planHtml(plan) {
  if (!plan || !plan.levels.length) return "";
  return `<div class="plan">` + plan.levels.map(lv => {
    const units = lv.units.map(u => champ(u, { size: 40, cls: lv.new.includes(u) ? "new" : "" })).join("");
    const gone = lv.out.map(u => champ(u, { size: 30, cls: "gone" })).join("");
    const open = Array.from({ length: lv.open_slots }, () => `<div class="slot" title="Open slot: play your strongest early units here">+</div>`).join("");
    const tr = lv.traits.filter(t => t.active).map(t => `<span class="${t.style}">${t.count} ${esc(t.name)}</span>`).join("");
    return `<div class="plan-row${lv.roll_here ? " roll" : ""}"><div class="plan-lv"><b>Level ${lv.level}</b><span>${esc(lv.stage || "")}</span></div>`
      + `<div><div class="plan-units">${units}${open}${gone ? `<span class="note" style="margin-left:6px">out:</span>${gone}` : ""}</div>`
      + `<div class="plan-meta">${lv.roll_here ? `<span class="hint">⟳ Roll here.</span>` : ""}${lv.hint ? `<span class="hint">${esc(lv.hint)}</span>` : ""}<div class="mini-traits">${tr}</div></div></div></div>`;
  }).join("") + `</div><p class="note">Buy order is a guide from shop odds and how often each unit shows up in the comp (Riot's data only has final boards). Dashed slots: play whatever strong early units you hit.</p>`;
}

// ------------------------------------------------------------------- list

async function loadAll() {
  try {
    [GD, LIST] = await Promise.all([GD || api("/api/gamedata"), api("/api/comps")]);
  } catch (e) {
    $("compCards").innerHTML = `<div class="empty-note">No game data yet. Open Settings (⚙) and press Update now.</div>`;
    return;
  }
  CH = Object.fromEntries(GD.champions.map(c => [c.id, c]));
  IT = Object.fromEntries(GD.items.map(i => [i.id, i]));
  renderList();
}

function renderList() {
  const el = $("compCards");
  if (!LIST) return;
  const q = filter.q.toLowerCase();
  const match = (c) => (!filter.tier || c.tier === filter.tier) && (!q || c.name.toLowerCase().includes(q)
    || c.units.some(u => (CH[u.unit]?.name || "").toLowerCase().includes(q)) || c.traits.some(t => t.active && t.name.toLowerCase().includes(q)));
  const mine = LIST.custom.filter(match), meta = filter.mine ? [] : LIST.meta.filter(match);
  let html = "";
  if (mine.length) html += `<div class="group-h">My comps</div>` + mine.map(card).join("");
  if (meta.length) {
    html += `<div class="group-h">Meta · ${esc(LIST.set || "")}${LIST.patches ? " · patch " + esc(LIST.patches.join(", ")) : ""}</div>`;
    let last = null;
    for (const c of meta) { if (c.tier !== last && !filter.tier) { last = c.tier; } html += card(c); }
  }
  if (!html) html = !LIST.meta.length && !filter.mine
    ? `<div class="empty-note">No tier list yet: it's built from ranked games once your Riot key is set (Settings → Update now).<br><br>You can still build your own comps with <b>+ New</b>.</div>`
    : `<div class="empty-note">Nothing matches.</div>`;
  el.innerHTML = html;
  el.querySelectorAll(".card").forEach(c => c.addEventListener("click", () => openComp(c.dataset.id)));
}
function card(c) {
  const stats = c.source === "meta" ? `${c.avg_placement.toFixed(2)} avg · ${pct(c.top4_rate)} top 4 · ${pct(c.play_rate)} play`
    : (c.base_name ? `from ${esc(c.base_name)}` : STYLE_LABEL[c.style] || "");
  return `<div class="card${selected === c.id ? " sel" : ""}" data-id="${attr(c.id)}"><div class="card-top">${tierBadge(c)}<div class="card-name">${esc(c.name)}</div><div class="card-stats">${stats}</div></div>`
    + `<div class="card-units">${c.units.map(u => champ(u.unit, { size: 30, carry: u.carry })).join("")}</div></div>`;
}

// ----------------------------------------------------------------- detail

async function openComp(id) {
  selected = id; draft = null; renderList();
  const el = $("compDetail");
  try { detail = await api("/api/comps/" + encodeURIComponent(id)); }
  catch (e) { el.innerHTML = `<div class="empty-note">${esc(e.message)}</div>`; return; }
  renderDetail();
}

function renderDetail() {
  const d = detail, el = $("compDetail");
  const board = autoPlace(d.board.map(u => ({ ...u })));
  const isMeta = d.source === "meta";
  let html = `<div class="detail-head">${tierBadge(d)}<div><h2>${esc(d.name)}</h2><div class="detail-sub">${esc(STYLE_LABEL[d.style] || d.style)}`
    + (isMeta && d.final_level ? ` · usually ends level ${d.final_level.most_common}` : "")
    + (!isMeta && d.base_name ? ` · edited from ${esc(d.base_name)}` : "") + `</div></div>`
    + `<div class="detail-actions"><button class="btn secondary" id="pinComp" title="Show this comp on the in-game overlay">📌 Pin to overlay</button><button class="btn secondary" id="askComp">Ask IRIS</button>`
    + (isMeta ? `<button class="btn" id="copyComp">Copy &amp; edit</button>` : `<button class="btn secondary" id="delComp">Delete</button><button class="btn" id="editComp">Edit</button>`)
    + `</div></div>`;
  if (isMeta) html += `<div class="stats-row"><div class="stat"><b>${d.avg_placement.toFixed(2)}</b><span>Avg place</span></div><div class="stat"><b>${pct(d.top4_rate)}</b><span>Top 4</span></div>`
    + `<div class="stat"><b>${pct(d.win_rate)}</b><span>Win</span></div><div class="stat"><b>${pct(d.play_rate)}</b><span>Play rate</span></div><div class="stat"><b>${Number(d.games).toLocaleString()}</b><span>Games</span></div></div>`;
  if (isMeta && d.plan_text) html += `<div class="callout">${esc(d.plan_text)}</div>`;
  if (!isMeta && d.notes) html += `<div class="callout" style="white-space:pre-wrap">${esc(d.notes)}</div>`;

  html += `<h3 class="sec">Final board</h3><div class="board-wrap">${boardHtml(board, false)}<div style="flex:1;min-width:240px">${traitsHtml(d.traits, false)}`
    + (isMeta ? `<p class="board-legend">Positions are a starting point (Riot's data has no positioning). Copy &amp; edit to set your own.</p>` : "")
    + (isMeta && d.flex.length ? `<h3 class="sec" style="margin-top:14px">Flex options</h3><div class="card-units">${d.flex.map(u => champ(u, { size: 36 })).join("")}</div>` : "")
    + `</div></div>`;
  html += `<h3 class="sec">When to buy</h3>${planHtml(d.plan)}`;

  if (isMeta) {
    const users = d.unit_stats.filter(u => u.is_item_holder || u.is_carry);
    if (users.length) html += `<h3 class="sec">Items</h3><div class="unit-items">` + users.map(u =>
      `<div class="ui-card"><div class="ui-head">${champ(u.unit, { size: 40, carry: u.is_carry })}<div><div class="n">${esc(u.name)}</div><div class="note">${u.is_carry ? "carry" : "item holder"} · ${pct(u.three_star_rate)} 3★</div></div></div>`
      + (u.best_builds.length ? u.best_builds.map(b => `<div class="build">${b.items.map(i => itemImg(i)).join("")}<span>${b.count} games</span><span class="pl">${b.avg_placement.toFixed(2)}</span></div>`).join("")
        : `<div class="build">${u.items.slice(0, 5).map(i => itemImg(i.item)).join("")}</div>`)
      + `</div>`).join("") + `</div>`;
    if (d.common_augments.length) html += `<h3 class="sec">Common augments</h3><div class="aug-list">${d.common_augments.map(a => `<div class="aug"><img src="${attr(a.icon || "")}" alt="">${esc(a.name)}</div>`).join("")}</div>`;
    if (d.augment_stats?.length) html += `<h3 class="sec">Augment stats <span class="note">(hidden while in game)</span></h3><table class="stats"><tr><th>Augment</th><th>Taken</th><th>Avg place</th></tr>`
      + d.augment_stats.map(a => `<tr><td>${esc(a.name)}</td><td>${pct(a.frequency)}</td><td>${a.avg_placement.toFixed(2)}</td></tr>`).join("") + `</table>`;
  }
  el.innerHTML = html;
  el.scrollTop = 0;
  $("pinComp").onclick = async () => {
    try { await api("/api/settings", { pinned_comp: d.id }); $("pinComp").textContent = "📌 Pinned"; }
    catch (e) { $("pinComp").textContent = "Couldn't pin"; }
  };
  $("askComp").onclick = () => {
    showView("chat");
    ask(isMeta ? `Break down ${d.name} for me: when it's the right call, how to play the early game into it, and the common mistakes.`
               : `Review my saved comp "${d.name}": what's weak about it, and what would you change?`);
  };
  if (isMeta) $("copyComp").onclick = () => startEdit({ name: d.name + " (mine)", base: d.id, style: d.style, notes: "", units: board });
  else {
    $("editComp").onclick = () => startEdit({ id: d.id, name: d.name, base: d.base, style: d.style, notes: d.notes || "", units: board });
    $("delComp").onclick = async () => {
      if (!confirm(`Delete "${d.name}"?`)) return;
      await api("/api/comps/delete", { id: d.id }); selected = null; detail = null;
      $("compDetail").innerHTML = emptyDetail(); LIST = await api("/api/comps"); renderList();
    };
  }
}
const emptyDetail = () => `<div class="empty-note" style="padding-top:80px">Pick a comp to see its board, items and when to buy each unit,<br>or press <b>+ New</b> to build your own.</div>`;

// ----------------------------------------------------------------- editor

// ------------------------------------------------------------ paste import

const norm = (x) => String(x || "").toLowerCase().normalize("NFD").replace(/[^a-z0-9]/g, "");
function finder(entries) {
  const byNorm = new Map(entries.map(([id, name]) => [norm(name), id]));
  return (text) => {
    const n = norm(text); if (n.length < 2) return null;
    if (byNorm.has(n)) return byNorm.get(n);
    const pre = [...byNorm.keys()].filter(k => k.startsWith(n));
    if (pre.length === 1) return byNorm.get(pre[0]);
    const inside = [...byNorm.keys()].filter(k => n.length >= 4 && k.includes(n));
    return inside.length === 1 ? byNorm.get(inside[0]) : null;
  };
}
// Champions separated by commas or lines; items in (), [] or after ":"/" - "; "3*" or "3 star" for stars;
// a line that's only an item goes to the champion before it; "carry" marks a carry.
const ITEM_ALIASES = { ie: "Infinity Edge", jg: "Jeweled Gauntlet", bt: "Bloodthirster", gs: "Giant Slayer", lw: "Last Whisper",
  hoj: "Hand of Justice", ga: "Guardian Angel", qss: "Quicksilver", rfc: "Red Buff", dcap: "Rabadon's Deathcap", rab: "Rabadon's Deathcap",
  shojin: "Spear of Shojin", nashors: "Nashor's Tooth", gargoyle: "Gargoyle Stoneplate", warmogs: "Warmog's Armor", dclaw: "Dragon's Claw",
  bramble: "Bramble Vest", sunfire: "Sunfire Cape", morello: "Morellonomicon", archangels: "Archangel's Staff", rageblade: "Guinsoo's Rageblade",
  guinsoo: "Guinsoo's Rageblade", ionic: "Ionic Spark", titans: "Titan's Resolve", steraks: "Sterak's Gage", ec: "Evenshroud", thiefs: "Thief's Gloves", tg: "Thief's Gloves" };
function parseComp(text, champs, items) {
  const findC = finder(champs), findName = finder(items);
  const byName = new Map(items.map(([id, n]) => [norm(n), id]));
  const findI = (t) => byName.get(norm(ITEM_ALIASES[norm(t)])) || findName(t);
  const units = [], unknown = []; let name = null;
  const parts = []; let depth = 0, cur = "";
  for (const ch of text) {
    if ("([{".includes(ch)) depth++;
    if (")]}".includes(ch)) depth = Math.max(0, depth - 1);
    if (depth === 0 && (ch === "\n" || ch === "," || ch === ";" || ch === "|")) { parts.push(cur); cur = ""; } else cur += ch;
  }
  parts.push(cur);
  for (let raw of parts) {
    raw = raw.replace(/^\s*(\d+[.)]|[-*•])\s+/, "").trim(); if (!raw) continue;
    let star = null, carry = false, itemText = [];
    raw = raw.replace(/[([{]([^)\]}]*)[)\]}]/g, (_, x) => { itemText.push(...x.split(/[,/+;]/)); return " "; });
    raw = raw.replace(/(\d)\s*(\*|★|-?\s*stars?)/i, (_, n) => { star = Number(n); return " "; }).replace(/★{2,4}/, (m) => { star = m.length; return " "; });
    if (/\bcarry\b/i.test(raw)) { carry = true; raw = raw.replace(/\bcarry\b/ig, " "); }
    const split = raw.split(/\s*(?::|\s-\s|\s–\s)\s*/);
    raw = split[0].trim(); if (split.length > 1) itemText.push(...split.slice(1).join(",").split(/[,/+]/));
    const cid = findC(raw);
    if (cid) {
      units.push({ unit: cid, items: itemText.map(findI).filter(Boolean).slice(0, 3), star: star || 2, pos: null, carry });
      itemText.map(t => t.trim()).filter(t => t && !findI(t)).forEach(t => unknown.push(t));
    } else if (findI(raw) && units.length) {
      const u = units[units.length - 1]; if (u.items.length < 3) u.items.push(findI(raw));
    } else if (!units.length && !name && raw.length <= 60) name = raw;
    else unknown.push(raw);
  }
  if (units.length && !units.some(u => u.carry)) {
    const most = Math.max(...units.map(u => u.items.length));
    if (most > 0) units.forEach(u => { if (u.items.length === most) u.carry = true; });
  }
  return { name, units: units.slice(0, 14), unknown };
}
window.irisParseComp = parseComp;

function openImport() {
  const el = $("edImport");
  el.innerHTML = `<div class="unit-panel"><b>Paste a comp</b>
    <small class="note">Champion names separated by commas or lines. Items in brackets, stars like 3*. A first line that isn't a champion becomes the name. e.g.<br><code>Ahri (Blue Buff, Jeweled Gauntlet, Spear of Shojin) 2*, Sett, Jinx 3* carry, ...</code></small>
    <textarea id="impText" rows="5" placeholder="Paste here"></textarea>
    <div class="ed-bar"><span class="err-text" id="impErr"></span><button class="btn secondary" id="impCancel">Close</button><button class="btn" id="impGo">Fill the board</button></div></div>`;
  $("impText").focus();
  $("impCancel").onclick = () => el.innerHTML = "";
  $("impGo").onclick = () => {
    const r = parseComp($("impText").value, GD.champions.map(c => [c.id, c.name]), GD.items.map(i => [i.id, i.name]));
    if (!r.units.length) { $("impErr").textContent = "No champions recognised."; return; }
    draft.units = autoPlace(r.units);
    if (r.name && (!draft.name || draft.name === "New comp")) { draft.name = r.name; $("edName").value = r.name; }
    el.innerHTML = r.unknown.length ? `<div class="note">Added ${r.units.length} champions. Didn't recognise: ${esc(r.unknown.join(", "))}</div>` : "";
    selHex = null; renderBoardEd(); renderPicker(); refreshPlan();
  };
}

function startEdit(d) {
  draft = { ...d, units: d.units.map(u => ({ unit: u.unit, items: [...(u.items || [])], star: u.star || 2, pos: u.pos ? [...u.pos] : null, carry: !!u.carry })) };
  autoPlace(draft.units);
  selHex = null; pickerMode = "champs"; draftPlan = null;
  renderEditor(); refreshPlan();
}

function renderEditor() {
  const el = $("compDetail");
  el.innerHTML = `<div class="detail-head"><div><h2>${draft.id ? "Edit comp" : "New comp"}</h2><div class="detail-sub">Click a champion to add it · drag to move · click a unit on the board to set items, stars and carry</div></div></div>
  <div class="editor" style="margin-top:16px"><div class="ed-main">
    <div class="ed-fields"><label class="ed-field">Name<input id="edName" maxlength="60" value="${attr(draft.name)}"></label>
      <label class="ed-field">Leveling<select id="edStyle">${Object.entries(STYLE_LABEL).map(([k, v]) => `<option value="${k}"${k === draft.style ? " selected" : ""}>${v}</option>`).join("")}</select></label></div>
    <div class="ed-bar"><button class="btn secondary" id="edImportBtn" type="button" style="padding:5px 10px">📋 Paste a comp</button></div>
    <div id="edImport"></div>
    <div id="edBoardWrap"></div>
    <div id="edUnit"></div>
    <div id="edTraits"></div>
    <label class="ed-field">Notes (IRIS can read these)<textarea id="edNotes" maxlength="4000" placeholder="Positioning vs. assassins, what to slam early, when to pivot…">${esc(draft.notes || "")}</textarea></label>
    <div class="ed-bar"><span class="err-text" id="edErr"></span><button class="btn secondary" id="edCancel">Cancel</button><button class="btn" id="edSave">Save comp</button></div>
    <h3 class="sec">When to buy</h3><div id="edPlan" class="note">…</div>
  </div><div class="picker" id="picker"></div></div>`;
  $("edName").oninput = (e) => draft.name = e.target.value;
  $("edNotes").oninput = (e) => draft.notes = e.target.value;
  $("edStyle").onchange = (e) => { draft.style = e.target.value; refreshPlan(); };
  $("edCancel").onclick = () => { draft = null; detail ? renderDetail() : ($("compDetail").innerHTML = emptyDetail()); };
  $("edSave").onclick = saveDraft;
  $("edImportBtn").onclick = openImport;
  renderBoardEd(); renderPicker();
}

function renderBoardEd() {
  $("edBoardWrap").innerHTML = boardHtml(draft.units, true) + `<div class="board-legend">Top row is your front line. ${draft.units.length} unit${draft.units.length === 1 ? "" : "s"} · ${draft.units.reduce((s, u) => s + (CH[u.unit]?.cost || 0), 0)} gold of 1-stars</div>`;
  const b = $("edBoard");
  b.querySelectorAll(".hex").forEach(h => {
    const pos = h.dataset.pos.split(",").map(Number);
    h.addEventListener("click", () => { if (h.dataset.idx !== undefined) { selHex = Number(h.dataset.idx); pickerMode = "items"; renderBoardEd(); renderPicker(); } });
    h.addEventListener("dragstart", (e) => e.dataTransfer.setData("text/plain", "idx:" + h.dataset.idx));
    h.addEventListener("dragover", (e) => { e.preventDefault(); h.classList.add("drop"); });
    h.addEventListener("dragleave", () => h.classList.remove("drop"));
    h.addEventListener("drop", (e) => {
      e.preventDefault(); h.classList.remove("drop");
      const data = e.dataTransfer.getData("text/plain");
      const other = draft.units.find(u => u.pos && u.pos[0] === pos[0] && u.pos[1] === pos[1]);
      if (data.startsWith("idx:")) {
        const u = draft.units[Number(data.slice(4))]; if (!u || u === other) return;
        if (other) other.pos = u.pos; u.pos = pos;
      } else if (data.startsWith("champ:")) {
        if (other) return;
        addUnit(data.slice(6), pos); return;
      }
      renderBoardEd();
    });
  });
  renderUnitPanel(); renderDraftTraits();
}

function addUnit(id, pos) {
  if (draft.units.length >= 14) { $("edErr").textContent = "That's a full board."; return; }
  draft.units.push({ unit: id, items: [], star: 2, pos: pos || null, carry: false });
  autoPlace(draft.units); renderBoardEd(); renderPicker(); refreshPlan();
}

function renderUnitPanel() {
  const el = $("edUnit");
  const u = draft.units[selHex];
  if (!u) { el.innerHTML = ""; return; }
  const c = CH[u.unit];
  el.innerHTML = `<div class="unit-panel"><div class="row"><div style="display:flex;gap:10px;align-items:center">${champ(u.unit, { size: 44, carry: u.carry })}<div><b>${esc(c.name)}</b><div class="note">${c.cost} gold · ${esc(c.traits.join(", "))}</div></div></div>
    <button class="btn secondary" id="unitRemove">Remove</button></div>
    <div class="row" style="justify-content:flex-start;gap:16px"><div class="seg" id="starSeg">${[1, 2, 3].map(s => `<button data-s="${s}" class="${u.star === s ? "on" : ""}">${"★".repeat(s)}</button>`).join("")}</div>
      <label class="check"><input type="checkbox" id="carryChk"${u.carry ? " checked" : ""}> Main carry</label></div>
    <div class="row" style="justify-content:flex-start"><div class="slots">${[0, 1, 2].map(i => u.items[i] ? `<div class="islot full" data-i="${i}" title="${attr(IT[u.items[i]]?.name)} (click to remove)" style="background-image:url('${attr(IT[u.items[i]]?.icon)}')"></div>` : `<div class="islot" title="Pick an item on the right"></div>`).join("")}</div>
      <span class="note">Items: pick from the list on the right.</span></div></div>`;
  $("unitRemove").onclick = () => { draft.units.splice(selHex, 1); selHex = null; pickerMode = "champs"; renderBoardEd(); renderPicker(); refreshPlan(); };
  el.querySelectorAll("#starSeg button").forEach(b => b.onclick = () => { u.star = Number(b.dataset.s); renderBoardEd(); });
  $("carryChk").onchange = (e) => { u.carry = e.target.checked; renderBoardEd(); refreshPlan(); };
  el.querySelectorAll(".islot.full").forEach(s => s.onclick = () => { u.items.splice(Number(s.dataset.i), 1); renderBoardEd(); refreshPlan(); });
}

function renderDraftTraits() {
  $("edTraits").innerHTML = draftPlan ? traitsHtml(draftPlan.traits) : "";
}

let pickerQuery = "", pickerKind = "completed";
function renderPicker() {
  const el = $("picker");
  const u = draft.units[selHex];
  const items = pickerMode === "items" && u;
  el.innerHTML = `<div class="seg"><button data-m="champs" class="${!items ? "on" : ""}">Champions</button><button data-m="items" class="${items ? "on" : ""}"${u ? "" : " disabled"}>Items${u ? " · " + esc(CH[u.unit].name) : ""}</button></div>
    <input type="search" id="pickQ" placeholder="${items ? "Search items…" : "Search champions or traits…"}" value="${attr(pickerQuery)}">
    ${items ? `<select id="pickKind">${[["completed", "Completed"], ["emblem", "Emblems"], ["artifact", "Artifacts"], ["radiant", "Radiant"]].map(([k, v]) => `<option value="${k}"${pickerKind === k ? " selected" : ""}>${v}</option>`).join("")}</select>` : ""}
    <div class="picker-grid" id="pickGrid"></div>`;
  el.querySelectorAll(".seg button").forEach(b => b.onclick = () => { if (b.disabled) return; pickerMode = b.dataset.m; pickerQuery = ""; renderPicker(); });
  $("pickQ").oninput = (e) => { pickerQuery = e.target.value; fillPicker(); };
  if (items) $("pickKind").onchange = (e) => { pickerKind = e.target.value; fillPicker(); };
  fillPicker();
}
function fillPicker() {
  const grid = $("pickGrid"), q = pickerQuery.toLowerCase();
  const u = draft.units[selHex];
  if (pickerMode === "items" && u) {
    const best = (CH[u.unit].best_items || []).filter(i => IT[i]);
    const list = GD.items.filter(i => (q ? i.kind !== "component" : i.kind === pickerKind) && (!q || i.name.toLowerCase().includes(q)));
    const tile = (i) => `<div class="pick" data-item="${attr(i.id)}" title="${attr(i.name)}">${itemImg(i.id, 38)}<span>${esc(i.name)}</span></div>`;
    grid.innerHTML = (best.length && !q ? `<div class="pick-h">Best on ${esc(CH[u.unit].name)} (ranked games)</div>` + best.map(i => tile(IT[i])).join("") + `<div class="pick-h">All</div>` : "")
      + (list.map(tile).join("") || `<div class="note">No items match.</div>`);
    grid.querySelectorAll(".pick").forEach(p => p.onclick = () => {
      if (u.items.length >= 3) { $("edErr").textContent = "Three items max: click an item slot to remove one."; return; }
      $("edErr").textContent = ""; u.items.push(p.dataset.item); renderBoardEd(); refreshPlan();
    });
    return;
  }
  const used = new Set(draft.units.map(x => x.unit));
  const list = GD.champions.filter(c => !q || c.name.toLowerCase().includes(q) || c.traits.some(t => t.toLowerCase().includes(q)));
  let html = "", lastCost = null;
  for (const c of list) {
    if (c.cost !== lastCost) { lastCost = c.cost; html += `<div class="pick-h">${c.cost} cost</div>`; }
    html += `<div class="pick${used.has(c.id) ? " used" : ""}" data-champ="${attr(c.id)}" draggable="true" title="${attr(c.name)}: ${attr(c.traits.join(", "))}">${champ(c.id, { size: 42 })}<span>${esc(c.name)}</span></div>`;
  }
  grid.innerHTML = html || `<div class="note">No champions match.</div>`;
  grid.querySelectorAll(".pick").forEach(p => {
    p.onclick = () => addUnit(p.dataset.champ);
    p.addEventListener("dragstart", (e) => e.dataTransfer.setData("text/plain", "champ:" + p.dataset.champ));
  });
}

function refreshPlan() {
  clearTimeout(planTimer);
  planTimer = setTimeout(async () => {
    if (!draft) return;
    if (!draft.units.length) { draftPlan = null; $("edPlan").innerHTML = `<span class="note">Add champions to see the plan.</span>`; renderDraftTraits(); return; }
    try {
      draftPlan = await api("/api/plan", { units: draft.units, style: draft.style });
      if (!draft) return;
      $("edPlan").innerHTML = planHtml(draftPlan); renderDraftTraits();
    } catch (e) { $("edPlan").textContent = e.message; }
  }, 150);
}

async function saveDraft() {
  $("edErr").textContent = "";
  try {
    const saved = await api("/api/comps/save", draft);
    draft = null; LIST = await api("/api/comps");
    await openComp(saved.id);
  } catch (e) { $("edErr").textContent = e.message; }
}

// ------------------------------------------------------------------- views

function showView(name) {
  document.querySelectorAll(".view").forEach(v => v.classList.toggle("active", v.id === name + "View"));
  document.querySelectorAll(".tabs button").forEach(b => b.classList.toggle("on", b.dataset.view === name));
  $("reset").style.display = name === "chat" ? "" : "none";
  if (name === "comps") { loadAll(); if (!selected && !draft) $("compDetail").innerHTML = emptyDetail(); }
  if (name === "games") window.gamesView?.open();
}
window.showView = showView;
// Shared with games.js.
window.irisUI = { champ, itemImg, api, pct, ensureGameData: async () => { if (!GD) await loadAll(); return !!GD; } };
window.compsModeChanged = () => { if (selected && !draft) openComp(selected); };

document.querySelectorAll(".tabs button").forEach(b => b.addEventListener("click", () => showView(b.dataset.view)));
$("compSearch").addEventListener("input", (e) => { filter.q = e.target.value; renderList(); });
document.querySelectorAll("#tierFilter .pill[data-tier]").forEach(p => p.addEventListener("click", () => {
  filter.tier = p.dataset.tier; filter.mine = false;
  document.querySelectorAll("#tierFilter .pill").forEach(x => x.classList.toggle("on", x === p)); renderList();
}));
$("mineFilter").addEventListener("click", (e) => {
  filter.mine = !filter.mine; filter.tier = "";
  document.querySelectorAll("#tierFilter .pill").forEach(x => x.classList.toggle("on", filter.mine ? x === e.target : x.dataset.tier === "")); renderList();
});
$("newComp").addEventListener("click", async () => {
  if (!GD) await loadAll(); if (!GD) return;
  selected = null; renderList(); startEdit({ name: "New comp", base: null, style: "standard", notes: "", units: [] });
});
})();
