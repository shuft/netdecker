/* The deck browser: All decks, Constructed and Most wanted, from window.CARDS, DECKS and BINDERS (api/decks.js,
   worked out from the collection when the page asks). Uses common.js ($, esc, api). */
if (!window.DECKS) {
  document.getElementById("offline").hidden = false;
  document.querySelector(".layout").hidden = true;
  if (location.protocol !== "file:") document.getElementById("offline").innerHTML =
    `<h2>The deck data didn't load</h2><p>The server couldn't build the deck data: <a href="api/decks.js">api/decks.js</a> says why.</p>`;
  throw new Error("no deck data");
}
const FACTION_NAMES = {
  anarch: "Anarch", criminal: "Criminal", shaper: "Shaper", adam: "Adam", apex: "Apex", "sunny-lebeau": "Sunny Lebeau",
  "neutral-runner": "Neutral", "haas-bioroid": "Haas-Bioroid", jinteki: "Jinteki", nbn: "NBN",
  "weyland-consortium": "Weyland", "neutral-corp": "Neutral",
};
const PAGE = 60;
const state = { freeAsm: localStorage.getItem("wantedFreeAssembled") === "1", side: "runner", miss: 0, factions: new Set(), identity: "", from: "", to: "", minscore: 0, q: "", sort: "score", shown: PAGE };
const factionOf = (d) => CARDS[d.identity] ? CARDS[d.identity].faction : "";

// d.far: a constructed deck too short for the lists, there for the Constructed tab only
function sideDecks() { return DECKS.filter((d) => d.side === state.side && !d.far); }
const oldHash = () => {   // the Constructed tab's old address
  if (location.hash === "#assembled") history.replaceState(history.state, "", "#constructed");
};
oldHash();
const modeOf = () => location.hash === "#wanted" ? "wanted" : location.hash === "#constructed" ? "assembled" : "decks";
let mode = modeOf();   // decks (All decks), assembled (Constructed: the decks built, the assembled table), or wanted
// In Most wanted, "Deconstruct" plans as if the constructed decks' cards were back in the binders.
const shortOf = (d) => mode === "wanted" && state.freeAsm ? d.shortOwned : d.short;
const inScope = (d) => mode === "wanted" ? shortOf(d) > 0 : d.short <= state.miss;

// The date pickers only offer days that have decks.
{
  const days = DECKS.map((d) => d.date.slice(0, 10)).sort();
  for (const k of ["from", "to"]) { $(k).min = days[0]; $(k).max = days[days.length - 1]; }
}

/* ---------- assembled decks: their cards are reserved, other decks are re-checked ---------- */
const DECK_BY_ID = new Map(DECKS.map((d) => [d.id, d]));
// The server's database is the record; localStorage keeps a copy for when the page has no server.
let assembled = JSON.parse(localStorage.getItem("assembled") || "[]").filter((id) => DECK_BY_ID.has(id));
let took = {};   // a constructed deck's id -> {title: copies}: the copies it took, which are in it (the server's)
// The server's list, in the order constructed, and the copies each took: what the page counts by from then on.
// A constructed deck the decklists no longer have is in DECKS still (a stub, from what was saved with it).
function useServer(j) {
  assembled = j.assembled.filter((id) => DECK_BY_ID.has(id));
  took = j.took || {};
  localStorage.setItem("assembled", JSON.stringify(assembled));
  recompute(); renderAssembled(); refresh(true);
}
async function syncAssembled() {
  try {
    let j = await api("api/assembled");
    const local = JSON.parse(localStorage.getItem("assembled") || "[]");
    if (!localStorage.getItem("assembledOnServer") && local.length) {   // once per browser: bring its old list over
      j = await postAssembled({ import: local });   // refused: tried again on the next visit
    }
    localStorage.setItem("assembledOnServer", "1");
    useServer(j);
  } catch { /* no server: keep the local copy */ }
}
const postAssembled = (body) => api("api/assembled", body).then((j) => {   // the server's answer: its list after the change
  if (j.rebuilt) reloadDecks().catch(() => {});   // a deck's cards count while it's constructed: the copies changed
  return j;
});
/* The deck data again, after the copies owned changed (a deck constructed or deconstructed): CARDS and DECKS replaced,
   the constructed decks' cards set aside again, and the page drawn again. */
function reloadDecks() {
  return new Promise((done, fail) => {
    const s = document.createElement("script");
    s.src = `api/decks.js?${Date.now()}`;
    s.onload = () => {
      s.remove();
      DECK_BY_ID.clear(); pulls.clear();
      for (const d of DECKS) DECK_BY_ID.set(d.id, d);
      assembled = assembled.filter((id) => DECK_BY_ID.has(id));
      recompute(); renderAssembled(); refresh(true);
      if (shown && !$("drawer").hidden) DECK_BY_ID.has(shown.id) ? openDeck(shown.id, shown.tab) : closeDeck();
      done();
    };
    s.onerror = () => { s.remove(); fail(new Error("The deck data didn't load. Reload the page.")); };
    document.head.append(s);
  });
}
/* The constructed decks take copies in the order they were constructed (assembled is in that order), as the Pull list
   does: a constructed deck can use what the decks constructed before it left, less the copies a later one took (they
   are in that deck). Other decks can use what all of them leave. */
let avail = {}, usedBy = {}, before = new Map();   // before: a constructed deck's id -> {title: [free, [deck names]]}
const deckCards = (d) => d.identity ? [[d.identity, 1], ...d.cards] : d.cards;   // a stub may not know its identity
const isAssembled = (d) => assembled.includes(d.id);
const freeFor = (d, t) => (before.get(d.id) || {})[t] || [avail[t] ?? 0, usedBy[t] || []];
const availFor = (d, t) => freeFor(d, t)[0];   // copies of t this deck can use
const inUse = (d, t) => [...new Set(freeFor(d, t)[1])];   // the constructed decks that have the copies it can't use
function recompute() {
  avail = {}; usedBy = {}; before = new Map();
  for (const [t, c] of Object.entries(CARDS)) avail[t] = c.owned;
  for (const id of assembled) {   // first constructed first
    const d = DECK_BY_ID.get(id);
    before.set(id, Object.fromEntries(deckCards(d).map(([t]) => [t, [avail[t] ?? 0, usedBy[t] || []]])));
    for (const [t, q] of deckCards(d)) { avail[t] = (avail[t] ?? 0) - q; usedBy[t] = [...(usedBy[t] || []), d.name]; }
  }
  const later = {};   // title -> [copies, [deck names]]: what the decks constructed after this one took
  for (const id of [...assembled].reverse()) {
    const mine = before.get(id);
    for (const [t, [n, by]] of Object.entries(later)) if (mine[t]) mine[t] = [mine[t][0] - n, [...mine[t][1], ...by]];
    for (const [t, q] of Object.entries(took[id] || {})) {
      if (q > 0) later[t] = [(later[t] || [0])[0] + q, [...(later[t] || [0, []])[1], DECK_BY_ID.get(id).name]];
    }
  }
  for (const d of DECKS) {
    d.short = deckCards(d).reduce((n, [t, q]) => n + Math.max(0, q - Math.max(0, availFor(d, t))), 0);
    d.shortOwned = deckCards(d).reduce((n, [t, q]) => n + Math.max(0, q - (CARDS[t] ? CARDS[t].owned : 0)), 0);
  }
}
function renderAssembled() {   // the tab's count, and Most wanted's choice (the list itself is the Assembled tab)
  $("asmcount").textContent = assembled.length || "";
  renderFree();
}
function renderAssembledTab() {
  const ds = assembled.map((id) => DECK_BY_ID.get(id));
  $("count").textContent = `${ds.length} constructed deck${ds.length === 1 ? "" : "s"}`;
  const groups = [["runner", "Runner"], ["corp", "Corp"]].map(([s, name]) => [name, ds.filter((d) => (d.side === "runner") === (s === "runner"))
    .sort((a, b) => a.name.localeCompare(b.name))]).filter(([, l]) => l.length);
  $("list").innerHTML = ds.length ? groups.map(([name, l]) => `<h3 class="lgroup">${name} (${l.length})</h3>`
      + `<div class="tiles">${l.map(deckTile).join("")}</div>`).join("")
    : `<div class="empty">No decks constructed yet. When you build a deck for real, open it and press “Construct”.
        The deck's cards are then set aside, and other decks are checked without them.</div>`;
  $("more").hidden = true;
}
function renderFree() {
  $("freebox").hidden = mode !== "wanted" || !assembled.length;
  for (const b of $("freeasm").children) b.classList.toggle("on", b.dataset.v === (state.freeAsm ? "1" : "0"));
  $("freehint").textContent = state.freeAsm
    ? "Most wanted treats your constructed decks as deconstructed, so their cards are free to use."
    : "Most wanted leaves your constructed decks as they are. A constructed deck's cards are in use, so Most wanted may suggest buying second copies.";
}
$("freeasm").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  state.freeAsm = b.dataset.v === "1";
  localStorage.setItem("wantedFreeAssembled", state.freeAsm ? "1" : "0");
  renderFree(); refresh(true);
});
function setAssembled(id, on) {
  pulls.clear();
  assembled = on ? [...new Set([...assembled, id])] : assembled.filter((x) => x !== id);
  localStorage.setItem("assembled", JSON.stringify(assembled));
  recompute(); renderAssembled(); refresh(true);
  postAssembled({ id, on }).then(useServer).catch(() => {});   // the server's order, and what each deck took
}

function buildFactionFilters() {
  const counts = {};
  for (const d of sideDecks()) if (inScope(d)) counts[factionOf(d)] = (counts[factionOf(d)] || 0) + 1;
  const fs = Object.keys(counts).sort((a, b) => counts[b] - counts[a]);
  $("factions").innerHTML = fs.map((f) => `
    <label class="chip${state.factions.has(f) ? " on" : ""}"><input type="checkbox" value="${esc(f)}" ${state.factions.has(f) ? "checked" : ""}>
      <span class="dot" data-f="${esc(f)}"></span>${esc(FACTION_NAMES[f] || f)}
      <span class="fnum">${counts[f]}</span></label>`).join("");
}

function buildIdentityFilter() {
  const counts = {};
  for (const d of sideDecks()) {
    if (!inScope(d)) continue;
    if (state.factions.size && !state.factions.has(factionOf(d))) continue;
    counts[d.identity] = (counts[d.identity] || 0) + 1;
  }
  const ids = Object.keys(counts).sort((a, b) => counts[b] - counts[a]);
  if (state.identity && !counts[state.identity]) state.identity = "";
  $("identity").innerHTML = `<option value="">All identities</option>` +
    ids.map((i) => `<option value="${esc(i)}" ${i === state.identity ? "selected" : ""}>${esc(i)} (${counts[i]})</option>`).join("");
}

function matches(d) { // every sidebar filter except "Can I build it?"
  const q = state.q.trim().toLowerCase();
  {
    if (state.factions.size && !state.factions.has(factionOf(d))) return false;
    if (state.identity && d.identity !== state.identity) return false;
    const day = d.date.slice(0, 10);   // ISO YYYY-MM-DD, same format as the date inputs
    if (state.from && day < state.from) return false;
    if (state.to && day > state.to) return false;
    if (d.score < state.minscore) return false;
    if (q && !d.name.toLowerCase().includes(q) && !d.cards.some(([t]) => t.toLowerCase().includes(q))) return false;
    return true;
  }
}
function filtered() {
  const out = sideDecks().filter((d) => d.short <= state.miss && matches(d));
  const by = { score: (a, b) => b.score - a.score || b.date.localeCompare(a.date),
               new: (a, b) => b.date.localeCompare(a.date) || b.score - a.score,
               old: (a, b) => a.date.localeCompare(b.date) || b.score - a.score }[state.sort];
  return out.sort(by);
}

function missingCards(d) {
  return deckCards(d).filter(([t, q]) => q > availFor(d, t))
    .map(([t, q]) => `${esc(t)} ×${q - Math.max(0, availFor(d, t))}${CARDS[t] && CARDS[t].owned >= q ? " (in a constructed deck)" : ""}`).join(", ");
}
// own: without "constructed", where the page says so already (the drawer's Deconstruct button, the Constructed tab)
function statusBadge(d, own = false) {
  if (isAssembled(d)) {   // short: copies an earlier constructed deck has, then those not owned
    const held = d.short - d.shortOwned;
    return (own ? "" : '<span class="badge asmd">constructed</span>') + (held ? `<span class="badge warn">${nCopies(held)} also in another constructed deck</span>` : "")
      + (d.shortOwned ? `<span class="badge warn">${d.shortOwned} missing</span>` : "");
  }
  return d.short ? `<span class="badge warn">${d.short} missing</span>` : '<span class="badge ok">buildable</span>';
}

// The Constructed tab's tile: a stack of cards (the identity on top of the deck's two cards with most copies, ties
// by title), then the deck's name, identity and status. An image that doesn't load leaves its card-shaped place.
function stackOf(d) {
  return [...d.cards].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, 2).map(([t]) => t).reverse()
    .concat([d.identity]);   // bottom to top
}
function deckTile(d) {
  const card = (t, i) => `<span class="scard s${i}">${CARDS[t] ? `<img src="${IMG(CARDS[t])}" alt="" loading="lazy">` : ""}</span>`;
  const cards = stackOf(d);
  return `
    <div class="deck tile" tabindex="0" data-id="${d.id}" data-f="${esc(factionOf(d))}">
      <div class="stack">${cards.map((t, i) => card(t, cards.length - 1 - i)).join("")}</div>
      <div class="tinfo">
        <div class="name">${esc(d.name)}${d.tourney ? '<span class="badge">tournament</span>' : ""}</div>
        <div class="meta">${esc(d.identity)}</div>
        <div class="tstat">${statusBadge(d, true)}<button class="takeapart" data-release="${d.id}"
          title="Deconstruct frees this deck's cards for other decks.">Deconstruct</button></div>
      </div>
    </div>`;
}
function noImage(e) {   // a card image that didn't load: its place stays, with no broken-image icon
  if (e.target.tagName === "IMG" && e.target.closest(".scard")) e.target.remove();
}

function deckRow(d, extra = "") {
  return `
    <div class="deck" data-id="${d.id}" data-f="${esc(factionOf(d))}">
      <div>
        <div class="name">${esc(d.name)}${d.tourney ? '<span class="badge">tournament</span>' : ""}
          ${statusBadge(d, mode === "assembled")}${extra}</div>
        <div class="meta">${esc(d.identity)} · ${d.date} · ${esc(d.user)}${d.dupes ? ` · published ${d.dupes} more time${d.dupes > 1 ? "s" : ""} by others` : ""}</div>
      </div>
      <div class="score"><b>${d.score}</b><div class="meta">♥ ${d.favs} · ▲ ${d.votes}</div></div>
      ${d.short ? `<div class="missing">Missing: ${missingCards(d)}</div>` : ""}
    </div>`;
}
function render() {
  if (mode === "wanted") return renderWanted();
  if (mode === "assembled") return renderAssembledTab();
  const rows = filtered();
  $("count").textContent = `${rows.length.toLocaleString()} ${state.side} decks`;
  $("list").innerHTML = rows.length ? rows.slice(0, state.shown).map((d) => deckRow(d)).join("")
    : `<div class="empty">No decks match these filters.</div>`;
  $("more").hidden = rows.length <= state.shown;
}

function refresh(rebuild) {
  state.shown = mode === "wanted" ? WANT_PAGE : PAGE;
  if (rebuild) { buildFactionFilters(); buildIdentityFilter(); }
  render();
}

function seg(id, key, cast, rebuildAll) {
  $(id).addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    for (const x of $(id).children) x.classList.toggle("on", x === b);
    state[key] = cast(b.dataset.v);
    if (rebuildAll) state.factions.clear();
    refresh(true);
  });
}
seg("side", "side", String, true);
seg("miss", "miss", Number, false);
$("factions").addEventListener("change", (e) => {
  e.target.checked ? state.factions.add(e.target.value) : state.factions.delete(e.target.value);
  e.target.closest("label").classList.toggle("on", e.target.checked);   // the chip's look, where :has() isn't supported
  buildIdentityFilter(); refresh(false);
});
$("identity").addEventListener("change", (e) => { state.identity = e.target.value; refresh(false); });
for (const k of ["from", "to", "minscore", "q", "sort"])
  $(k).addEventListener("input", (e) => { state[k] = k === "minscore" ? +e.target.value || 0 : e.target.value; refresh(false); });
$("more").addEventListener("click", () => { state.shown += mode === "wanted" ? WANT_PAGE : PAGE; render(); });

/* ---------- most wanted: which copies to pick up to unlock the most decks ----------
   Greedy over the near-miss decks the filters allow. Each step takes the one copy that completes the
   most decks right now; ties (and steps where no single copy completes anything) go to the copy that
   brings the most decks closer, a deck short n cards counting 1/n. Repeat, with that copy now owned. */
const WANT_PAGE = 25;
function wanted(limit) {
  const ds = sideDecks().filter((d) => shortOf(d) > 0 && matches(d));
  const have = (d, t) => state.freeAsm ? (CARDS[t] ? CARDS[t].owned : 0) : Math.max(0, availFor(d, t));
  const rem = ds.map((d) => {
    const m = new Map();
    for (const [t, q] of deckCards(d)) { const s = q - have(d, t); if (s > 0) m.set(t, (m.get(t) || 0) + s); }
    return m;
  });
  const left = rem.map((m) => [...m.values()].reduce((a, b) => a + b, 0));
  const idx = new Map();
  rem.forEach((m, i) => { for (const t of m.keys()) { if (!idx.has(t)) idx.set(t, []); idx.get(t).push(i); } });
  const nth = {}, picks = [];
  while (picks.length < limit) {
    let best = null, bc = -1, bp = 0;
    for (const [t, is] of idx) {
      let c = 0, p = 0;
      for (const i of is) if (rem[i].has(t)) { if (left[i] === 1) c++; p += 1 / left[i]; }
      if (p && (c > bc || (c === bc && p > bp))) { best = t; bc = c; bp = p; }
    }
    if (!best) break;
    const unlocked = [];
    for (const i of idx.get(best)) {
      if (!rem[i].has(best)) continue;
      const s = rem[i].get(best) - 1;
      s ? rem[i].set(best, s) : rem[i].delete(best);
      if (--left[i] === 0) unlocked.push(ds[i]);
    }
    nth[best] = (nth[best] || 0) + 1;
    picks.push({ t: best, nth: nth[best], unlocked: unlocked.sort((a, b) => b.score - a.score) });
  }
  return { picks, near: ds.length };
}
const ORD = (n) => n + (["th", "st", "nd", "rd"][n % 100 > 10 && n % 100 < 14 ? 0 : n % 10] || "th");
function renderWanted() {
  const { picks, near } = wanted(state.shown);
  const now = sideDecks().filter((d) => shortOf(d) === 0 && matches(d)).length;
  $("count").textContent = `${near.toLocaleString()} ${state.side} decks you're a few cards short of`;
  const top = Math.max(1, ...picks.map((p) => p.unlocked.length));
  let total = 0;
  putHTML($("list"), picks.length ? `<p class="wsum">You can build <b>${now.toLocaleString()}</b> of the ${state.side} decks shown now.
      Get the cards below in this order: each card shows how many more decks it lets you build, counting the cards above it.</p>` +
    picks.map((p, i) => {
      total += p.unlocked.length;
      const c = CARDS[p.t] || { faction: "", owned: 0, printed: [] };
      const copy = c.owned + p.nth - 1 ? `${ORD(c.owned + p.nth)} copy · you own ${c.owned}` : "you own none";
      const pr = c.printed || [];
      return `<div class="want" data-i="${i}" data-f="${esc(c.faction)}">
        <span class="rank">${i + 1}</span>
        <div><div class="name">${esc(p.t)}</div>
          <div class="meta">${copy} · ${esc(pr.slice(0, 3).join(", "))}${pr.length > 3 ? ` +${pr.length - 3} more` : ""}</div></div>
        <div class="gain"><b>+${p.unlocked.length}</b> decks<div class="meta">${(now + total).toLocaleString()} buildable</div>
          <div class="gbar" data-style="width:${Math.round(100 * p.unlocked.length / top)}%"></div></div>
      </div>`;
    }).join("") : `<div class="empty">No decks a few cards short match the filters.</div>`);
  $("list").onclick = (e) => {
    const a = e.target.closest("[data-deck]");
    if (a) { e.preventDefault(); openDeck(+a.dataset.deck); return; }
    const el = e.target.closest(".want"); if (!el) return;
    const open = el.querySelector(".unlocks");
    if (open) { open.remove(); return; }
    const p = picks[+el.dataset.i], c = CARDS[p.t];
    const list = p.unlocked.slice(0, 12).map((d) => `<a href="#" data-deck="${d.id}">${esc(d.name)} <span class="meta">· ${esc(d.identity)} · ♥▲ ${d.score}</span></a>`).join("");
    el.insertAdjacentHTML("beforeend", `<div class="unlocks">${c ? `<img src="${IMG(c)}" alt="">` : "<span></span>"}<div>
      ${c && c.printed ? `<div class="meta">Printed in ${esc(c.printed.join(", "))}</div>` : ""}
      ${p.unlocked.length ? `<div class="meta wlead">Completes:</div>${list}${p.unlocked.length > 12 ? `<div class="meta">and ${p.unlocked.length - 12} more</div>` : ""}`
        : `<div class="meta wnone">This card completes no deck on its own yet, but brings several decks one card closer.</div>`}</div></div>`);
  };
  $("more").hidden = picks.length < state.shown;
}

function setMode(m) {
  mode = m; state.shown = m === "wanted" ? WANT_PAGE : PAGE;
  for (const a of $("nav").children) a.classList.toggle("on", a.dataset.mode === (mode === "assembled" ? "decks" : mode));
  for (const a of $("dtabs").children) a.classList.toggle("on", a.dataset.mode === mode);
  $("dtabs").hidden = mode === "wanted";
  document.querySelector("aside").hidden = mode === "assembled";   // the filters don't apply to your own decks
  document.querySelector(".layout").classList.toggle("noside", mode === "assembled");
  $("missbox").hidden = $("sortbox").hidden = mode === "wanted";
  renderFree();
  $("list").onclick = null;
  document.title = { wanted: "Netdecker · Most wanted", assembled: "Netdecker · Constructed decks" }[mode] || "Netdecker · Decks";
  refresh(true);
}
addEventListener("hashchange", () => { oldHash(); setMode(modeOf()); });

/* ---------- deck view ---------- */
const TYPE_ORDER = ["agenda", "asset", "upgrade", "operation", "ice", "event", "hardware", "resource", "program"];
const TYPE_NAMES = { agenda: "Agendas", asset: "Assets", upgrade: "Upgrades", operation: "Operations", ice: "ICE",
  event: "Events", hardware: "Hardware", resource: "Resources", program: "Programs" };
const SYMBOLS = { "[credit]": "¢", "[click]": "⏱", "[subroutine]": "↳", "[recurring-credit]": "¢↻", "[trash]": "🗑",
  "[mu]": "MU", "[link]": "link", "[interrupt]": "⚡" };
// a game symbol or faction as text, by its name (credit, click, anarch…): the card text's [credit], a description's
// <span class="icon icon-credit">; undefined for a name not known
const symbolText = (k) => SYMBOLS[`[${k}]`] ?? FACTION_NAMES[k];
const BINDER = (b) => (window.BINDERS || {})[b] || b;   // a binder's name (its batch's), by its slug
const IMG = (c) => `img/${c.code}.jpg`;

function cardText(c) {
  let s = esc(c.text || "");
  s = s.replace(/&lt;(\/?)(strong|em|trace|errata)&gt;/g, (m, slash, tag) =>
    tag === "strong" ? `<${slash}b>` : tag === "em" || tag === "errata" ? `<${slash}i>` : slash ? "" : "Trace ");
  s = s.replace(/\[([a-z-]+)\]/g, (m, k) => symbolText(k) ?? m);
  const bits = [c.type.toUpperCase() + (c.kw ? ": " + esc(c.kw) : ""),
    c.cost != null ? `cost ${c.cost}` : "", c.strength != null ? `str ${c.strength}` : "",
    c.memory_cost != null ? `${c.memory_cost} MU` : "", c.advancement_cost != null ? `adv ${c.advancement_cost}` : "",
    c.agenda_points != null ? `${c.agenda_points} pts` : "", c.trash_cost != null ? `trash ${c.trash_cost}` : "",
    c.inf ? `inf ${c.inf}` : ""].filter(Boolean).join(" · ");
  return `<span class="kw">${bits}</span>\n${s}\n<i>${esc(c.pack)}</i>`;
}

function influenceUsed(d) {
  const f = factionOf(d);
  return d.cards.reduce((n, [t, q]) => n + (CARDS[t] && CARDS[t].faction !== f && !CARDS[t].faction.startsWith("neutral") ? CARDS[t].inf * q : 0), 0);
}

function where(t, q, d) {
  const c = CARDS[t];
  if (!c || c.owned < q) return { key: "zz-short", label: `${q - (c ? c.owned : 0)} missing`, short: true };
  if (availFor(d, t) < q) return { key: "zz-short", short: true,
    label: `in use: ${inUse(d, t).join(", ")}` };
  if (c.binders) {
    const first = c.binders.split(" ")[0].split(":")[0];
    return { key: first, label: c.binders.split(" ").map((x) => BINDER(x.split(":")[0])).join(", ") };
  }
  return { key: "zx-elsewhere", label: "not in your binders" };   // owned: in a manually added set, or manually added
}

function line(t, q, d, w = where(t, q, d)) {   // w: what the right says ({label, short}): its binders, by default
  const c = CARDS[t] || { faction: "", inf: 0, owned: 0 };
  const off = c.faction !== factionOf(d) && !String(c.faction).startsWith("neutral") ? c.inf * q : 0;
  return `<div class="line${w.short ? " short" : ""}" data-t="${esc(t)}">
    <span class="q">${q}×</span>
    <span>${esc(t)}${off ? `<span class="pips">${"●".repeat(Math.min(off, 15))}</span>` : ""}</span>
    <span class="where">${esc(w.label)}</span></div>`;
}

function cardsTab(d) {
  const groups = {};
  for (const [t, q] of d.cards) (groups[CARDS[t] ? CARDS[t].type : "other"] ||= []).push([t, q]);
  return TYPE_ORDER.concat(Object.keys(groups).filter((k) => !TYPE_ORDER.includes(k)))
    .filter((k) => groups[k]).map((k) => `<div class="group"><h3>${TYPE_NAMES[k] || k} (${groups[k].reduce((n, [, q]) => n + q, 0)})</h3>
      ${groups[k].sort((a, b) => a[0].localeCompare(b[0])).map(([t, q]) => line(t, q, d)).join("")}</div>`).join("");
}

// The Pull list, as the server works it out (api/pull): the route through the binders, one place to take each copy
// from (binder, then page), then the copies not in your binders, then those missing. The page only draws it.
const pulls = new Map();   // deck id -> its Pull list, {asked} while it's on its way, or {error}
function pullOf(d) {
  if (!pulls.has(d.id)) {
    const asked = {};   // this request: an answer to an older one (the data changed since) is dropped
    pulls.set(d.id, { asked });
    api(`api/pull/${d.id}`).then((r) => r, (e) => ({ error: e.message })).then((r) => {
      if ((pulls.get(d.id) || {}).asked !== asked) return;
      pulls.set(d.id, r);
      if (shown && shown.id === d.id && shown.tab === "pull" && !$("drawer").hidden) openDeck(d.id, "pull");
    });
  }
  return pulls.get(d.id);
}

function pullTab(d) {
  const r = pullOf(d);
  if (r.asked) return '<p class="pwait">Working out the Pull list…</p>';
  if (r.error) { pulls.delete(d.id); return `<div class="missing">${esc(r.error)}</div>`; }   // shown once: asked again next time
  const copies = (xs) => xs.reduce((n, [, q]) => n + q, 0);
  const group = (h, xs, lines) => xs.length ? `<div class="group"><h3>${esc(h)} (${copies(xs)})</h3>${lines}</div>` : "";
  const missing = r.missing.map((m) => [m.title, m.copies, m]);
  return r.binders.map((b) => group(b.name, b.pages.flatMap((p) => p.cards),
    b.pages.map((p) => `<div class="pline"><span class="pg">Page ${p.page}</span><span>${p.cards
      .map(([t, n]) => `<span data-t="${esc(t)}">${esc(t)} ×${n}</span>`).join(" · ")}</span></div>`).join(""))).join("")
    + group("Not in your binders", r.elsewhere, r.elsewhere.map(([t, q]) => line(t, q, d, { label: `own ${(CARDS[t] || {}).owned || 0}` })).join(""))
    + group("Missing, or in a constructed deck", missing, missing.map(([t, q, m]) => line(t, q, d, { short: true,
      label: [m.unowned ? `${m.unowned} missing` : "", m.in_use.length ? `in use: ${[...new Set(m.in_use)].join(", ")}` : ""]
        .filter(Boolean).join(" · ") })).join(""));
}

/* A deck's description: NetrunnerDB's HTML (its markdown, made into HTML), cut at 2000 characters by the server.
   Parsed where nothing runs or loads (DOMParser), then built again from a few elements only: their text, and a link's
   href when it's http or https (NetrunnerDB's own /en/card/… made whole), and the game symbols as the card text shows
   them. Any other element gives its text (a table's cells a space apart, a line break after a row or block), but
   script, style and the like give nothing. Never the description's own markup. */
const DESC_KEEP = new Set(["p", "br", "strong", "b", "em", "i", "ul", "ol", "li", "blockquote", "code", "pre", "hr"]);
const DESC_HEAD = { h1: "h4", h2: "h4", h3: "h4", h4: "h5", h5: "h5", h6: "h5" };   // small headings, under the deck's
const DESC_DROP = new Set(["script", "style", "template", "noscript", "iframe", "object", "embed", "textarea", "title"]);
const DESC_LINE = new Set(["div", "tr", "table", "center", "section", "article", "header", "footer", "aside", "nav", "main",
  "figure", "figcaption", "caption", "dl", "dt", "dd", "form", "fieldset", "details", "summary", "address"]);
const DESC_ENDS = /(<br>|<hr>|<\/(p|ul|ol|li|blockquote|pre|h4|h5)>)$/;   // a line ends here already
function descIcon(n) {   // <span class="icon icon-credit">: the symbol, if it's one known
  const k = ((n.getAttribute("class") || "").match(/(?:^|\s)icon-([a-z-]+)(?=\s|$)/) || [])[1];
  return (k && symbolText(k)) || "";
}
function descLink(href) {
  href = (href || "").trim();
  if (!href) return "";
  if (/^\d{5}$/.test(href)) href = `/en/card/${href}`;   // a card's code alone
  try {
    const u = new URL(href, "https://netrunnerdb.com/");
    return u.protocol === "https:" || u.protocol === "http:" ? u.href : "";
  } catch { return ""; }
}
function descNodes(nodes) {
  let out = "";
  for (const n of nodes) {
    if (n.nodeType === 3) { out += esc(n.nodeValue); continue; }
    if (n.nodeType !== 1) continue;   // a comment
    const tag = n.nodeName.toLowerCase();
    if (DESC_DROP.has(tag)) continue;
    const icon = tag === "span" ? descIcon(n) : "";
    if (icon) { out += esc(icon); continue; }
    const inner = descNodes(n.childNodes), href = tag === "a" ? descLink(n.getAttribute("href")) : "";
    if (href) out += `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer">${inner}</a>`;
    else if (tag === "br" || tag === "hr") out += `<${tag}>`;
    else if (DESC_KEEP.has(tag) || DESC_HEAD[tag]) out += `<${DESC_HEAD[tag] || tag}>${inner}</${DESC_HEAD[tag] || tag}>`;
    else if (tag === "td" || tag === "th") out += inner.trim() ? inner.trim() + " " : "";
    else if (DESC_LINE.has(tag)) {
      const line = inner.trimEnd(), lead = line && out.trim() && !DESC_ENDS.test(out.trimEnd());   // on a line of its own
      out += (lead ? "<br>" : "") + (line && !DESC_ENDS.test(line) ? line + "<br>" : line);
    } else out += inner;
  }
  return out;
}
function descHTML(s) {
  s = s.replace(/<[^>]*$/, "").replace(/&#?\w*$/, "");   // a tag or entity cut in half at the end: gone
  return descNodes(new DOMParser().parseFromString(s, "text/html").body.childNodes);
}

let shown = null;   // the deck in the drawer: {id, tab}
function openDeck(id, tab = "cards") {
  const d = DECKS.find((x) => x.id === id); if (!d) return;
  shown = { id, tab };
  const idc = CARDS[d.identity] || {};
  const total = d.cards.reduce((n, [, q]) => n + q, 0);
  const pts = d.cards.reduce((n, [t, q]) => n + ((CARDS[t] && CARDS[t].agenda_points) || 0) * q, 0);
  const desc = d.desc ? descHTML(d.desc) : "";
  $("drawer").innerHTML = `
    <header>
      <button class="close" id="close" title="Close (Esc)">×</button>
      <h2>${esc(d.name)}</h2>
      <div class="meta">${d.stub ? esc(d.identity) : `${esc(d.identity)} · ${d.date} · ${esc(d.user)} · ♥ ${d.favs} ▲ ${d.votes}`}</div>
      <div class="stats">
        <span><b>${total}</b> cards (min ${idc.minimum_deck_size ?? "?"})</span>
        <span><b>${influenceUsed(d)}</b> / ${idc.influence_limit ?? "?"} influence</span>
        ${d.side === "corp" ? `<span><b>${pts}</b> agenda points</span>` : ""}
        ${statusBadge(d, true)}
        <span><button class="asmbtn${isAssembled(d) ? " on" : ""}" id="asmbtn">${isAssembled(d) ? "Deconstruct" : "Construct"}</button>${isAssembled(d) ? `<button
          type="button" class="tip" popovertarget="tip_built" aria-label="About constructed decks">?</button></span>
        <div popover id="tip_built" class="tipbox">A constructed deck's cards keep counting while they're out of your binders.</div>` : "</span>"}
        ${d.uuid ? `<a href="https://netrunnerdb.com/en/decklist/${d.uuid}" target="_blank" rel="noopener">NetrunnerDB ↗</a>` : ""}
      </div>
      ${d.identity && availFor(d, d.identity) < 1 ? `<div class="missing">Identity ${CARDS[d.identity] && CARDS[d.identity].owned ? `in use: ${esc(inUse(d, d.identity).join(", "))}` : "not owned"}</div>` : ""}
      <div class="tabs" id="tabs">
        <button data-tab="cards" class="${tab === "cards" ? "on" : ""}">Cards</button>
        <button data-tab="pull" class="${tab === "pull" ? "on" : ""}">Pull list</button>
      </div>
    </header>
    <div class="body">${tab === "cards" ? cardsTab(d) : pullTab(d)}
      ${desc.trim() ? `<div class="desc">${desc}</div>` : ""}</div>`;
  $("drawer").hidden = $("shade").hidden = false;
  $("close").onclick = closeDeck;
  $("asmbtn").onclick = () => { setAssembled(id, !isAssembled(d)); openDeck(id, tab); };
  $("tabs").onclick = (e) => { const b = e.target.closest("button"); if (b) openDeck(id, b.dataset.tab); };
  $("drawer").querySelector(".body").onclick = (e) => {
    const l = e.target.closest(".line"); if (!l) return;
    const open = l.querySelector(".ctext");
    if (open) { open.remove(); return; }
    const c = CARDS[l.dataset.t]; if (!c) return;
    l.insertAdjacentHTML("beforeend", `<div class="ctext"><img src="${IMG(c)}" alt="${esc(l.dataset.t)}"><div>${cardText(c)}</div></div>`);
  };
  // hover preview: large image to the left of the drawer, near the pointer
  const body = $("drawer").querySelector(".body");
  body.onmouseover = (e) => {
    const l = e.target.closest("[data-t]"); const c = l && CARDS[l.dataset.t];
    if (!c) return;
    const p = $("preview");
    p.src = IMG(c);
    p.style.right = ($("drawer").offsetWidth + 16) + "px";
    p.style.top = Math.max(12, Math.min(e.clientY - 120, innerHeight - 430)) + "px";
    p.hidden = false;
  };
  body.onmouseleave = () => { $("preview").hidden = true; };
}
function closeDeck() { $("drawer").hidden = $("shade").hidden = $("preview").hidden = true; }
$("list").addEventListener("click", (e) => {   // All decks and Constructed
  const rel = e.target.closest("[data-release]");
  if (rel) { setAssembled(+rel.dataset.release, false); return; }
  const el = e.target.closest(".deck"); if (el) openDeck(+el.dataset.id);
});
$("list").addEventListener("keydown", (e) => {   // a tile, as a click
  if (e.key === "Enter" && e.target.classList.contains("tile")) openDeck(+e.target.dataset.id);
});
$("list").addEventListener("error", noImage, true);   // error events don't bubble: caught on the way down
$("shade").addEventListener("click", closeDeck);
recompute(); renderAssembled(); syncAssembled();
api("api/unchecked").then(showUnchecked).catch(() => {});   // cards not counted yet: nothing shown if it fails
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDeck(); });

setMode(mode);
