// Shared UI helpers (game data, icons, API calls) and tab switching. Uses $ and esc from index.html.
(() => {
let GD = null, CH = {}, IT = {}, TR = {};

const api = async (path, body) => {
  const res = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const out = await res.json();
  if (!res.ok) throw new Error(out.error || res.statusText);
  return out;
};
const pct = (x) => x == null ? "–" : Math.round(x * 100) + "%";
const attr = (s) => esc(String(s ?? ""));

async function ensureGameData(force) {
  if (GD && !force) return true;
  try { GD = await api("/api/gamedata"); } catch { return false; }
  CH = Object.fromEntries(GD.champions.map(c => [c.id, c]));
  IT = Object.fromEntries(GD.items.map(i => [i.id, i]));
  TR = Object.fromEntries(GD.traits.map(t => [t.id, t]));
  return true;
}

function champ(id, o = {}) {
  const c = CH[id]; if (!c) return "";
  const size = o.size || 40;
  const items = (o.items || []).map(i => IT[i] ? `<img src="${attr(IT[i].icon)}" title="${attr(IT[i].name)}" alt="">` : "").join("");
  const cls = ["champ", `cost-${Math.min(c.cost, 5)}`, o.carry ? "carry" : "", o.cls || ""].join(" ");
  return `<div class="${cls}" style="width:${size}px;height:${size}px;background-image:url('${attr(c.icon)}')" title="${attr(c.name)} · ${c.cost}g${o.carry ? " · carry" : ""}">`
    + (o.star >= 2 && o.showStars ? `<div class="stars">${"★".repeat(o.star)}</div>` : o.star >= 3 ? `<div class="stars">${"★".repeat(o.star)}</div>` : "")
    + (items ? `<div class="its">${items}</div>` : "") + `</div>`;
}
function itemImg(id, size = 24) {
  const i = IT[id]; if (!i) return "";
  return `<img class="item-ic" style="width:${size}px;height:${size}px" src="${attr(i.icon)}" title="${attr(i.name)}" alt="${attr(i.name)}">`;
}

function showView(name) {
  document.querySelectorAll(".view").forEach(v => v.classList.toggle("active", v.id === name + "View"));
  document.querySelectorAll(".tabs button").forEach(b => b.classList.toggle("on", b.dataset.view === name));
  $("reset").style.display = name === "chat" ? "" : "none";
  if (name === "stats") window.statsView?.open();
  if (name === "games") window.gamesView?.open();
}
document.querySelectorAll(".tabs button").forEach(b => b.addEventListener("click", () => showView(b.dataset.view)));

window.showView = showView;
window.irisUI = { api, pct, champ, itemImg, ensureGameData, attr, champs: () => CH, items: () => IT, traits: () => TR };
})();
