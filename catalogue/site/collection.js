/* My collection: what you own (sets, singles, set checks) and the photo batches that add to it (upload, reading,
   the Review screen, a batch's cards). Uses common.js ($, esc, api). */
let S = null;                 // server state
let draft = {};               // code -> count (packs and prebuilts)
const saved = {};             // code -> count as on disk
let sdraft = [], ssaved = []; // copies manually added (negative: manually removed), a row per card and set ('': none yet):
                              // [{title, set, copies}]; sdraft's rows also have an id
let CARDLIST = null;          // every card, for the search on Cards → Manually added


function load(state) {
  const again = !!S;   // a save, a delete or a new reading changed the collection: the list showing reads it again
  S = state;
  for (const p of [...S.packs, ...S.prebuilts]) saved[p.code] = p.owned;
  draft = { ...saved };
  ssaved = (S.adjustments || []).map((r) => ({ title: r.title, set: r.set || "", copies: +r.copies }));
  sdraft = ssaved.map(srow);
  $("count").textContent = `${nCards(S.summary.titles)} · ${nCopies(S.summary.cards)}`;
  render(); renderSingles(); dirty();
  if (again) refreshLists();
}
function refreshLists() {   // the read-only list showing, if any
  if (view() === "sets" && setsSub() === "found") loadFound();
  if (view() === "cards" && cardsSub() === "missing") loadMissing();
  if (view() === "cards" && cardsSub() === "all") loadAll();
}

function changes() { return Object.keys(draft).filter((k) => draft[k] !== saved[k]); }
let SID = 0;   // the manually added draft rows' ids
const srow = (r) => ({ id: ++SID, title: r.title, set: r.set, copies: r.copies });
const skey = (r) => `${r.set}/${r.title}`;
const stable = (rows) => new Map(rows.filter((r) => r.copies).map((r) => [skey(r), r.copies]));
function schanges() {   // the card-and-set rows whose copies differ from what's saved
  const a = stable(sdraft), b = stable(ssaved);
  return [...new Set([...a.keys(), ...b.keys()])].filter((k) => a.get(k) !== b.get(k));
}
// a reload of the collection (after another save) keeps unsaved manually added changes; with none, it takes the new rows
const keepSingles = () => (schanges().length ? sdraft : null);
function putSingles(k) { if (k) sdraft = k; }
const allChanges = () => changes().length + schanges().length;

function evidenceText(e) {   // a manually added set's note, as stored, in words: nothing for "user (collection editor)"
  // (every set here is manually added) or for a note from before photos first ("11 unique seen": the photos counted
  // the set then); a note written with it ("user: …") as written
  return String(e || "").split(/;\s*/).filter(Boolean).map((part) => {
    let m;
    if (/^(\d+) (?:titles )?unique(?: to it)? seen$/.test(part) || /^user(?: \(collection editor\))?$/.test(part)) return "";
    if ((m = part.match(/^user: (.+)$/))) return m[1];
    return part;
  }).filter(Boolean).join("; ");
}
function row(p) {
  const n = draft[p.code], ev = evidenceText(p.evidence);
  return `<div class="pack${n ? " owned" : ""}${n !== saved[p.code] ? " changed" : ""}" data-code="${p.code}">
    <span><span class="name">${esc(p.name)}</span>${ev || saved[p.code] ? `<span class="ev">${esc(ev)}${saved[p.code] && p.to_check != null
      ? `${ev ? " · " : ""}<button class="linkish" data-open="1">${[p.to_check && `${p.to_check} card${p.to_check > 1 ? "s" : ""} to check`,
        p.missing && `${p.missing} missing`].filter(Boolean).join(" · ") || "all cards accounted for"} ›</button>` : ""}</span>` : ""}</span>
    <span class="yr">${(p.date || "").slice(0, 4)}</span>
    <span class="step"><button data-d="-1" ${n ? "" : "disabled"} aria-label="one fewer">−</button><b>${n}</b>
      <button data-d="1" aria-label="one more">+</button></span></div>`;
}

/* ---------- set dialog: how many of a manually added set's copies you have, checked by hand ---------- */
// Each card sits on one tab, by its saved state: To check (not checked yet), Have (you have every copy),
// Missing (checked, fewer than the set holds). A manually added set isn't in a binder: the photos check none of it.
let SET = null, ctab = "check";              // SET: {code, name, cards} while the dialog is open
let cdraft = {}, csaved = {};                // title -> [owned (null: not checked), note]
const cget = (t) => cdraft[t] || [null, ""];
const same = (a, b) => JSON.stringify(a || [null, ""]) === JSON.stringify(b || [null, ""]);
const cchanges = () => [...new Set([...Object.keys(cdraft), ...Object.keys(csaved)])].filter((t) => !same(cdraft[t], csaved[t]));
const tabOf = (c) => { const n = (csaved[c.title] || [null])[0];
  return n !== null ? (n < c.copies ? "missing" : "have") : "check"; };
const TABS = [["check", "To check"], ["have", "Have"], ["missing", "Missing"]];

async function openSet(code) {
  const p = [...S.packs, ...S.prebuilts].find((x) => x.code === code);
  SET = { code, name: p ? p.name : code, cards: null }; cdraft = {}; csaved = {}; ctab = "check";
  $("dmsg").textContent = ""; $("dmsg").className = "msg";
  $("setdlg").showModal(); renderSet();
  const j = await api(`api/products/${encodeURIComponent(code)}/cards`).catch((err) => ({ error: err.message }));
  if (!SET || SET.code !== code) return;
  if (j.error) { SET.error = j.error; return renderSet(); }
  setCards(j.cards);
  if (!SET.cards.some((c) => tabOf(c) === "check")) ctab = SET.cards.some((c) => tabOf(c) === "missing") ? "missing" : "have";
  renderSet();
}
function setCards(cards) {
  SET.cards = cards; cdraft = {}; csaved = {};
  for (const c of cards) { csaved[c.title] = [c.owned, c.note]; cdraft[c.title] = [c.owned, c.note]; }
}
function renderSet() {
  $("dtitle").textContent = SET.name;
  if (!SET.cards) { $("dbody").innerHTML = `<p class="hint">${SET.error ? esc(SET.error) : "Loading cards…"}</p>`; $("dtabs").innerHTML = ""; return; }
  const by = { check: [], have: [], missing: [] };
  for (const c of SET.cards) by[tabOf(c)].push(c);
  const copies = SET.cards.reduce((n, c) => n + c.copies, 0);
  $("dmeta").textContent = `${nCards(SET.cards.length)}, ${nCopies(copies)} in the set`;
  $("dtabs").innerHTML = TABS.map(([k, label]) => `<button data-tab="${k}" class="${k === ctab ? "on" : ""}">${label}<span class="n">${by[k].length}</span></button>`).join("");
  const list = by[ctab].sort((a, b) => a.title.localeCompare(b.title));
  const empty = { check: "Nothing to check: every card was manually checked.", have: "No cards here yet.", missing: "Nothing missing." }[ctab];
  $("dbody").innerHTML = list.length ? list.map(checkRow).join("") : `<p class="hint">${empty}</p>`;
  const unchecked = ctab === "check" && list.some((c) => cget(c.title)[0] === null);
  $("dall").hidden = !unchecked;
  const n = cchanges().length;
  $("dsave").disabled = !n;
  $("dclose").textContent = n ? "Discard & close" : "Close";
  if (!$("dmsg").classList.contains("ok") && !$("dmsg").classList.contains("err") || n)
    { $("dmsg").className = "msg"; $("dmsg").textContent = n ? `${n} card${n > 1 ? "s" : ""} changed` : ""; }
}
function checkRow(c) {
  const [n, note] = cget(c.title), checked = n !== null, own = checked ? n : c.copies;
  const status = !checked ? "not checked" : n < c.copies ? `you have ${n}: ${c.copies - n} missing` : "manually checked";
  return `<div class="ccard${same(cdraft[c.title], csaved[c.title]) ? "" : " changed"}" data-t="${esc(c.title)}">
    <span><span class="dotf" data-f="${esc(c.faction)}"></span><span class="name">${esc(c.title)}</span>
      <span class="ev">${esc([c.side, c.type, `${c.copies} in set`, status].filter(Boolean).join(" · "))}</span></span>
    <span class="cact">${checked ? `<button class="linkish" data-clear="1" title="Undo your check">clear</button>`
      : `<button class="btn" data-ok="1" title="I have all ${c.copies}">✓</button>`}</span>
    <span class="step"><span class="lbl">own</span><button data-d="-1" ${own > 0 ? "" : "disabled"} aria-label="one fewer">−</button>
      <b class="${checked ? (n < c.copies ? "neg" : "") : "assumed"}">${own}</b>
      <button data-d="1" ${own < c.copies ? "" : "disabled"} aria-label="one more">+</button></span>
    <input type="text" class="cnote" maxlength="200" placeholder="Note (optional)" value="${esc(note)}" ${checked ? "" : "hidden"}></div>`;
}
function closeSet() { SET = null; $("setdlg").close(); }

$("dtabs").addEventListener("click", (e) => { const b = e.target.closest("[data-tab]"); if (b) { ctab = b.dataset.tab; renderSet(); $("dbody").scrollTop = 0; } });
$("dbody").addEventListener("click", (e) => {
  const b = e.target.closest("button"), row = b && b.closest(".ccard"); if (!row || !SET) return;
  const t = row.dataset.t, c = SET.cards.find((x) => x.title === t), [n, note] = cget(t);
  if (b.dataset.clear) cdraft[t] = [null, ""];
  else if (b.dataset.ok) cdraft[t] = [c.copies, note];
  else if (b.dataset.d) cdraft[t] = [Math.max(0, Math.min(c.copies, (n === null ? c.copies : n) + +b.dataset.d)), note];
  renderSet();
});
$("dbody").addEventListener("input", (e) => {
  if (!e.target.classList.contains("cnote")) return;
  const t = e.target.closest(".ccard").dataset.t;
  cdraft[t] = [cget(t)[0], e.target.value];
  e.target.closest(".ccard").classList.toggle("changed", !same(cdraft[t], csaved[t]));
  const n = cchanges().length; $("dsave").disabled = !n; $("dclose").textContent = n ? "Discard & close" : "Close";
  $("dmsg").className = "msg"; $("dmsg").textContent = n ? `${n} card${n > 1 ? "s" : ""} changed` : "";
});
$("dall").onclick = () => { for (const c of SET.cards) if (tabOf(c) === "check" && cget(c.title)[0] === null) cdraft[c.title] = [c.copies, cget(c.title)[1]]; renderSet(); };
$("dclose").onclick = closeSet;
$("setdlg").addEventListener("cancel", (e) => {   // Esc: don't lose unsaved checks silently
  if (cchanges().length) { e.preventDefault(); $("dmsg").className = "msg err"; $("dmsg").textContent = "Unsaved changes: Save, or Discard & close."; }
});
$("setdlg").addEventListener("close", () => { SET = null; });
$("dsave").onclick = async () => {
  const code = SET.code, checks = { [code]: Object.fromEntries(cchanges().map((t) => [t, cdraft[t] || [null, ""]])) };
  $("dsave").disabled = true; $("dmsg").className = "msg"; $("dmsg").textContent = "Saving and rebuilding the deck list…";
  try {
    const j = await api("api/checks", { checks });
    const keep = { ...draft }, skeep = keepSingles();   // unsaved set and singles changes survive
    load(j.state); Object.assign(draft, keep); putSingles(skeep); render(); renderSingles(); dirty();
    CARDLIST = null; loadSwitch();   // the cards' copies have changed
    const c = await api(`api/products/${encodeURIComponent(code)}/cards`);
    if (SET && SET.code === code) { setCards(c.cards); $("dmsg").className = "msg ok";
      $("dmsg").textContent = `Saved ${nCards(j.titles)}. ${nCopies(j.state.summary.cards)} owned.`; renderSet(); }
  } catch (err) {
    $("dmsg").className = "msg err"; $("dmsg").textContent = "Save failed: " + err.message; $("dsave").disabled = !cchanges().length;
  }
};

function render() {
  const q = $("q").value.trim().toLowerCase(), only = $("ownedOnly").checked;
  const keep = (p, groupName) => (!only || draft[p.code]) && (!q || p.name.toLowerCase().includes(q) || groupName.toLowerCase().includes(q));
  const groups = [];
  for (const p of S.packs) {
    let g = groups[groups.length - 1];
    if (!g || g.code !== p.cycle) groups.push(g = { code: p.cycle, name: p.cycle_name, items: [] });
    g.items.push(p);
  }
  groups.push({ code: "prebuilts", name: "World Champion decks", items: S.prebuilts });
  $("sets").innerHTML = groups.map((g) => {
    const items = g.items.filter((p) => keep(p, g.name));
    if (!items.length) return "";
    const own = g.items.filter((p) => draft[p.code]).length;
    return `<section data-cycle="${g.code}"><h2>${esc(g.name)} <span class="n">${own}/${g.items.length} manually added</span>
      ${g.items.length > 1 ? `<span class="quick"><button data-all="1">Add all</button><button data-all="0">None</button></span>` : ""}</h2>
      ${items.map(row).join("")}</section>`;
  }).join("") || `<p class="nomatch">Nothing matches.</p>`;
}

let barTimer = null;
function dirty(msg, cls) {
  const n = allChanges(), ns = schanges().length, np = changes().length;
  const editing = (view() === "cards" && cardsSub() === "added") || (view() === "sets" && setsSub() === "added");   // the views with + and −
  clearTimeout(barTimer);   // on a view without + and −, the bar stays while it says something, then goes after a few seconds
  $("bar").hidden = view() === "batch" || (!editing && !n && !msg);
  if (!editing && !n && msg && view() !== "batch") barTimer = setTimeout(() => dirty(), 4000);
  for (const id of ["dirtydot", "setsdot"]) { $(id).hidden = !np; $(id).textContent = np; }   // on the sub-tab and its tab
  for (const id of ["sdirtydot", "cardsdot"]) { $(id).hidden = !ns; $(id).textContent = ns; }
  $("save").disabled = $("discard").disabled = !n;
  $("msg").className = "msg" + (cls ? " " + cls : "");
  $("msg").textContent = msg || (n ? `${n} unsaved change${n > 1 ? "s" : ""}` : "All changes saved.");
}

$("sets").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.open) return openSet(b.closest(".pack").dataset.code);
  if (b.dataset.all !== undefined) {
    const sec = b.closest("section");
    const items = sec.dataset.cycle === "prebuilts" ? S.prebuilts : S.packs.filter((p) => p.cycle === sec.dataset.cycle);
    for (const p of items) draft[p.code] = b.dataset.all === "1" ? Math.max(1, draft[p.code]) : 0;
  } else {
    const code = b.closest(".pack").dataset.code;
    draft[code] = Math.max(0, Math.min(9, draft[code] + +b.dataset.d));
  }
  render(); dirty();
});
$("q").oninput = render;
$("ownedOnly").onchange = render;
$("discard").onclick = () => { draft = { ...saved }; sdraft = ssaved.map(srow); render(); renderSingles(); dirty(); };
$("save").onclick = async () => {
  $("save").disabled = $("discard").disabled = true;
  dirty("Saving and rebuilding the deck list…");
  const packs = {}, prebuilts = {};
  for (const p of S.packs) packs[p.code] = draft[p.code];
  for (const p of S.prebuilts) prebuilts[p.code] = draft[p.code];
  try {
    const singles = sdraft.filter((r) => r.copies).map(({ title, set, copies }) => ({ title, set, copies }));   // the whole list
    const j = await api("api/products", { packs, prebuilts, singles });
    load(j.state);
    CARDLIST = null; loadCards();
    const decks = (j.log.match(/-> (\d+) distinct decks/) || [])[1];
    dirty(`Saved. ${nCopies(j.state.summary.cards)} owned${decks ? `; ${(+decks).toLocaleString()} decks in the browser` : ""}.`, "ok");
    loadSwitch();   // a set saved here may be one the notice lists, and the cards' copies have changed
  } catch (err) {
    dirty("Save failed: " + err.message, "err");
    $("save").disabled = $("discard").disabled = !allChanges();
  }
};

/* ---------- views ---------- */
/* The views and their sub-tabs, by address: Sets (#sets: Automatically discovered; #sets/added: Manually added),
   Cards (#cards: All; #cards/missing: Missing; #cards/added: Manually added), Binders (#binders, #binders/history) and a
   batch's Review screen (#batch/…). Anything else is Sets, Automatically discovered. Older addresses still land:
   #found, #singles, #sets/missing, #add, #add/history (OLD_HASH). */
const OLD_HASH = { "#found": "#sets", "#singles": "#cards/added", "#sets/missing": "#cards/missing", "#add": "#binders",
  "#add/history": "#binders/history" };
const view = () => (location.hash === "#binders" || location.hash === "#binders/history" ? "add" : location.hash.startsWith("#batch/") ? "batch"
  : location.hash === "#cards" || location.hash.startsWith("#cards/") || location.hash === "#singles" ? "cards" : "sets");
const setsSub = () => (location.hash === "#sets/added" ? "added" : "found");
const cardsSub = () => (location.hash === "#cards/added" || location.hash === "#singles" ? "added" : location.hash === "#cards/missing" ? "missing" : "all");
function showView() {
  AFTER = null;   // a focus target from an add is for the list it was made in, drawn straight after
  if (OLD_HASH[location.hash]) { history.replaceState(history.state, "", OLD_HASH[location.hash]); shownHash = location.hash; }
  const v = view(), ssub = setsSub(), csub = cardsSub();
  $("view-sets").hidden = v !== "sets"; $("view-add").hidden = v !== "add"; $("view-cards").hidden = v !== "cards";
  $("sets-found").hidden = ssub !== "found"; $("sets-added").hidden = ssub !== "added";
  document.querySelectorAll("#settabs a").forEach((a) => a.classList.toggle("on", a.dataset.sub === ssub));
  $("cards-all").hidden = csub !== "all"; $("cards-missing").hidden = csub !== "missing"; $("cards-added").hidden = csub !== "added";
  document.querySelectorAll("#cardtabs a").forEach((a) => a.classList.toggle("on", a.dataset.sub === csub));
  $("view-batch").hidden = $("bbar").hidden = v !== "batch";
  document.querySelector("main").classList.toggle("wide", v === "batch");
  const sub = location.hash === "#binders/history" ? "history" : "new";   // Binders' tabs
  $("add-new").hidden = sub !== "new"; $("add-history").hidden = sub !== "history";
  document.querySelectorAll("#addtabs a").forEach((a) => a.classList.toggle("on", a.dataset.sub === sub));
  if (v === "cards" && csub === "added") loadCards();
  if (v === "cards" && csub === "all") loadAll();
  if (v === "sets" && ssub === "found") { FMSG = null; loadFound(); }   // a set's result line is for the add just made
  if (v === "sets" && ssub === "added") loadSwitch();
  if (v === "cards" && csub === "missing") loadMissing();
  if (v === "batch") { loadCards(); showReview(decodeURIComponent(location.hash.slice(7).split("/")[0])); }
  document.querySelectorAll("#views a").forEach((a) => a.classList.toggle("on", a.dataset.view === (v === "batch" ? "add" : v)));
  if (S) dirty();
  scrollTo(0, 0);
}
/* Leaving the Review screen with unsaved pocket changes is undone, not overwritten: each entry of the page's history
   carries its place (state.n), so a blocked Back goes forward one, a blocked Forward back one, and a blocked new
   address back one; the history stays as the browser has it. */
let shownHash = location.hash, hIdx = history.state && Number.isInteger(history.state.n) ? history.state.n : 0, undoing = false;
history.replaceState({ ...(history.state || {}), n: hIdx }, "");
window.addEventListener("hashchange", () => {
  if (undoing) { undoing = false; if (location.hash === shownHash) return; }   // back where it was
  const n = history.state && Number.isInteger(history.state.n) ? history.state.n : null;   // null: a new entry
  const stay = shownHash.startsWith("#batch/") && shownHash.split("/").slice(0, 2).join("/") === location.hash.split("/").slice(0, 2).join("/")
    && rtab() === "photos";
  if (!stay && pHold()) { undoing = true; history.go(n !== null && n < hIdx ? 1 : -1); return; }
  if (n === null) { hIdx += 1; history.replaceState({ ...(history.state || {}), n: hIdx }, ""); } else hIdx = n;
  shownHash = location.hash; showView();
});

/* ---------- add from photos ---------- */
let polling = null, file = null, upSide = "", confirming = null, B = [];
let HF = { factions: [], uses: [], own: [], narrow: false };   // what the hint fields need (from /api/batches)
let upHints = {};          // the upload pop-up's hints
let upCards = 1;           // and its cards in each pocket
let upDone = null;         // the zip's upload, when saving cards per pocket after it failed: {name, photos, skipped}
let sending = false;       // a zip is on its way to the server, or what follows it
let editing = null;        // the batch card whose hints are open: {name, side, hints, cards, savedCards}
const today = new Date().toISOString().slice(0, 10);
const SIDE_NAMES = { corp: "Corp", runner: "Runner", "": "Mixed" };
const nOf = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`, nPhotos = (n) => nOf(n, "photo");
const fmtSize = (n) => n > 1e9 ? (n / 1e9).toFixed(1) + " GB" : (n / 1e6).toFixed(1) + " MB";

function pickFile(f) {   // a zip chosen or dropped: the upload pop-up, with its name and the rows to fill in
  if (!f || upDone) return;   // a zip uploaded already, what follows it not saved: that one stays
  if (!/\.zip$/i.test(f.name)) { ($("updlg").open ? dlgMsg : upMsg)(`${f.name} isn't a .zip file.`, "err"); return; }
  file = f; upMsg(""); dlgMsg("");
  $("uptitle").textContent = `Import ${f.name}`; $("uptitle").title = f.name; $("fsize").textContent = fmtSize(f.size);
  const base = f.name.replace(/\.zip$/i, "").replace(/[^A-Za-z0-9 _-]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 60);
  $("zipname").value = /^[A-Za-z0-9]/.test(base) ? base : `New ${today}`;
  $("uprog").hidden = true;
  upHints = { narrow: HF.narrow }; keepSide(upHints, upSide); upCards = 1; upDone = null; drawUpHints();
  setUploading(false);
  if (!$("updlg").open) $("updlg").showModal();
  $("zipname").focus(); $("zipname").select();
}
function resetUpload() { file = null; $("zip").value = ""; if ($("updlg").open) $("updlg").close(); }
function upMsg(text, cls) { $("upmsg").className = "msgline" + (cls ? " " + cls : ""); $("upmsg").textContent = text; }
function histMsg(text, cls) { $("histmsg").className = "msgline lead" + (cls ? " " + cls : ""); $("histmsg").textContent = text; }   // Import history's line
function dlgMsg(text, cls) { $("umsg").className = "msg" + (cls ? " " + cls : ""); $("umsg").textContent = text; }
function setUploading(on) {
  sending = on;
  for (const id of ["cancel", "uponly", "upgo", "change", "zipname"]) $(id).disabled = on;
  $("uphints").querySelectorAll("input, button:not(.tip)").forEach((x) => { x.disabled = on; });
}

$("choose").onclick = $("change").onclick = () => $("zip").click();
$("zip").onchange = () => pickFile($("zip").files[0]);
$("cancel").onclick = () => { resetUpload(); upMsg(""); };
$("updlg").addEventListener("cancel", (e) => {   // Esc: not while the zip is on its way
  if (sending) { e.preventDefault(); dlgMsg("Still uploading: wait for it to finish.", "err"); }
});
$("updlg").addEventListener("close", () => {
  if (sending) $("updlg").showModal();   // a second Esc can close it without asking: the upload goes on, so it stays shown
  else {
    file = null; $("zip").value = "";
    if (upDone) {   // closed after a failed save: the photos stay
      upMsg(`${nPhotos(upDone.photos)} uploaded as “${upDone.name}”. The copies in each pocket, side and hints weren't saved: set them on the batch in Imported.`, "err");
      upDone = null; loadBatches();
    }
  }
});
// drag and drop anywhere on the Binders view; never let the browser open the file instead
for (const ev of ["dragover", "drop"]) window.addEventListener(ev, (e) => e.preventDefault());
$("view-add").addEventListener("dragover", () => {   // a zip dragged over Import history: show the drop zone
  if (location.hash === "#binders/history") location.hash = "#binders";
  $("drop").classList.add("over");
});
$("view-add").addEventListener("dragleave", (e) => { if (!e.relatedTarget || !$("view-add").contains(e.relatedTarget)) $("drop").classList.remove("over"); });
$("view-add").addEventListener("drop", (e) => { $("drop").classList.remove("over"); if (sending) return; pickFile(e.dataTransfer.files[0]); });

function upload(andProcess) {
  if (upDone) return afterUpload(andProcess);   // the photos are there already: only what follows the upload, again
  const name = $("zipname").value.trim();
  if (!/^[A-Za-z0-9][A-Za-z0-9 _-]{0,60}$/.test(name)) { dlgMsg("Batch name: start with a letter or number, then use only letters, numbers, spaces, - and _.", "err"); return; }
  if (B.some((b) => b.name.toLowerCase() === name.toLowerCase())) { dlgMsg(`There's already a batch called ${name}. Pick another name.`, "err"); return; }
  const xhr = new XMLHttpRequest();
  xhr.open("POST", `api/batches/upload?name=${encodeURIComponent(name)}`);
  xhr.setRequestHeader("Content-Type", "application/zip");
  setUploading(true); dlgMsg(""); $("uprog").hidden = false;
  xhr.upload.onprogress = (e) => { if (!e.lengthComputable) return; const pc = Math.round(100 * e.loaded / e.total);
    $("upbar").style.width = pc + "%"; $("uptext").textContent = pc < 100 ? `Uploading… ${pc}% of ${fmtSize(e.total)}` : "Unpacking photos…"; };
  xhr.onload = async () => {
    let j = {}; try { j = JSON.parse(xhr.responseText); } catch {}
    setUploading(false);
    if (xhr.status !== 200) { $("uprog").hidden = true; dlgMsg(j.error || `Upload failed (${xhr.status}).`, "err"); return; }
    upDone = { name: j.name, photos: j.photos, skipped: j.skipped };
    await afterUpload(andProcess);
  };
  xhr.onerror = () => { setUploading(false); $("uprog").hidden = true; dlgMsg("Upload failed: is the server still running?", "err"); };
  xhr.send(file);
}
async function afterUpload(andProcess) {   // the zip is in: cards per pocket (kept for the first reading), then the reading or the hints
  const { name, photos, skipped } = upDone;
  if (upCards !== 1) {
    setUploading(true); $("uptext").textContent = "Saving copies in each pocket…";
    const r = await savePocketCards(name, upCards);
    setUploading(false);
    if (!r.ok) {   // the pop-up stays, the reading not started; its buttons try again without uploading again
      $("uprog").hidden = true; $("zipname").disabled = $("change").disabled = true;   // the photos are in, under that name
      dlgMsg(`${nPhotos(photos)} uploaded as “${name}”, but the copies in each pocket weren't saved (${r.error}). Press Upload only or Upload & process to try again.`, "err");
      return;
    }
  }
  upDone = null; resetUpload();
  const more = skipped ? ` ${skipped} other file${skipped > 1 ? "s" : ""} skipped.` : "";
  if (andProcess) {
    const r = await startProcess(name, upSide, upHints);
    upMsg(r.ok ? `${nPhotos(photos)} uploaded as “${name}”. Processing has started: follow it in Imported.${more}` : `${nPhotos(photos)} uploaded as “${name}”, but processing didn't start: ${r.error}`, r.ok ? "ok" : "err");
  } else {
    const r = await saveHints(name, upSide, upHints);
    upMsg(r.ok ? `${nPhotos(photos)} uploaded as “${name}”.${more} To process them, find the batch in Imported.`
      : `${nPhotos(photos)} uploaded as “${name}”, but the factions, sets and note weren't saved: ${r.error}`, r.ok ? "ok" : "err");
  }
  await loadBatches();
}
$("uponly").onclick = () => upload(false);
$("upgo").onclick = () => upload(true);

async function startProcess(name, side, hints) {   // no hints: the ones saved for the batch
  try { await api(`api/batches/${encodeURIComponent(name)}/process`, hints ? { side, hints } : { side }); }
  catch (err) { return { ok: false, error: err.message }; }
  if (!polling) poll(name);
  return { ok: true };
}

/* ---------- a batch's hints: factions, sets, the prompt's text tokens, narrowing ---------- */
const PACKS = () => S ? S.packs : [];
let SETPICK = new Map();   // datalist value: pack codes (a pack, or a whole cycle)
function setList() {
  if (SETPICK.size || !S) return;   // pack names, and each cycle as a whole
  const cycles = new Map();
  for (const p of PACKS()) { SETPICK.set(p.name, [p.code]); cycles.set(p.cycle_name, [...(cycles.get(p.cycle_name) || []), p.code]); }
  for (const [n, codes] of cycles) if (codes.length > 1) SETPICK.set(`${n} (whole cycle, ${codes.length} sets)`, codes);
  $("setlist").innerHTML = [...SETPICK.keys()].map((k) => `<option value="${esc(k)}"></option>`).join("");
}
const packName = (c) => (PACKS().find((p) => p.code === c) || { name: c }).name;
const facName = (c, mixed) => { const f = HF.factions.find((x) => x.code === c) || { name: c, side: "" };
  return f.name === "Neutral" && mixed ? `Neutral ${SIDE_NAMES[f.side]}` : f.name; };
function keepSide(h, side) {   // a side picked: the other side's factions go
  if (side && h.factions) h.factions = h.factions.filter((c) => (HF.factions.find((f) => f.code === c) || {}).side === side);
}
function hintText(side, h, full) {   // the card's one-line summary (full: every set, for the tooltip)
  h = h || {}; const parts = [];
  if ((h.factions || []).length) parts.push(h.factions.map((c) => facName(c, !side)).join(", "));
  const sets = (h.sets || []).map(packName);
  if (sets.length) parts.push(full || sets.length <= 2 ? sets.join(", ") : `${sets.slice(0, 2).join(", ")} +${sets.length - 2} more`);
  for (const [k, v] of Object.entries(h)) if (typeof v === "string" && v) parts.push(k === "note" ? `“${v}”` : `{${k}}: ${v}`);
  if (!parts.length) return "No hints";
  return "Hints: " + parts.join(" · ") + (h.narrow ? " · nothing else recognised" : "");
}
// a row's label with its (?) help, and the help's popover (where: which pop-up, so the ids are its own)
const tipLabel = (where, key, label, about, forId) => `<span class="label">${forId ? `<label for="${forId}">${label}</label>` : label}<button type="button"
  class="tip" popovertarget="tip_${where}_${key}" aria-label="${about}">?</button></span>`;
const tipBox = (where, key, text) => `<div popover id="tip_${where}_${key}" class="tipbox">${text}</div>`;
function hintFields(h, side, where) {   // label and control pairs: a two-column grid lays them out side by side
  const mixed = !side, fs = HF.factions.filter((f) => mixed || f.side === side);
  const chips = fs.map((f, i) => `${i && f.side !== fs[i - 1].side ? '<span class="fsep"></span>' : ""}<button type="button" class="fchip${(h.factions || []).includes(f.code) ? " on" : ""}" data-fac="${f.code}" aria-pressed="${(h.factions || []).includes(f.code)}">${esc(facName(f.code, mixed))}</button>`).join("");
  const sets = (h.sets || []).map((c) => `<span class="schip">${esc(packName(c))}<button type="button" data-unset="${c}" aria-label="Remove ${esc(packName(c))}">×</button></span>`).join("");
  const text = (k, label, ph) => `<label for="${where}-${k}">${label}</label><input type="text" id="${where}-${k}" data-tok="${k}" maxlength="500" value="${esc(h[k] || "")}" placeholder="${ph}">`;
  return `${tipLabel(where, "factions", "Factions", "About factions")}<span class="fchips">${chips}</span>
    ${tipBox(where, "factions", "Optional. Picking factions tells the AI what to expect, which helps the AI recognise the cards.")}
    ${tipLabel(where, "sets", "Sets", "About sets", `${where}-set`)}<span class="setchips">${sets}<input type="text" id="${where}-set" list="setlist" placeholder="Add a set or a whole cycle…" autocomplete="off"></span>
    ${tipBox(where, "sets", "Optional. Picking sets tells the AI what to expect, which helps the AI recognise the cards.")}
    ${HF.uses.includes("note") ? text("note", "Note", "Anything else the AI should know") : ""}
    ${HF.own.map((k) => text(k, `{${k}}`, "Fills in {" + k + "} in the prompt")).join("")}
    <span></span><span class="checkrow"><label class="check"><input type="checkbox" class="switch" role="switch" data-narrow ${h.narrow ? "checked" : ""}> Only recognise cards from the factions and sets picked above</label><button type="button"
      class="tip" popovertarget="tip_${where}_narrow" aria-label="About recognising only the factions and sets picked">?</button></span>
    ${tipBox(where, "narrow", "Only turn on if you're sure: cards from any other faction or set won't be recognised.")}`;
}
function batchRows(side, hints, where, cards) {   // the rows the upload and Edit pop-ups share
  return `${tipLabel(where, "side", "Cards are", "About the side")}<span class="seg" data-hside>${["corp", "runner", ""].map((s) => `<button type="button" data-side="${s}"${s === side ? ' class="on"' : ""}>${SIDE_NAMES[s]}</button>`).join("")}</span>
    ${tipBox(where, "side", "If the photos hold only Corp or only Runner cards, pick that side. Picking a side stops mix-ups with similar-looking cards from the other side.")}
    ${cards ? `${tipLabel(where, "per", "Copies in each pocket", "About copies in each pocket")}<span class="seg" data-hper>${[1, 2, 3, 4].map((n) => `<button type="button" data-per="${n}"${n === cards ? ' class="on"' : ""}>${n}</button>`).join("")}</span>
    ${tipBox(where, "per", "Count each pocket as this many copies of its card.")}` : ""}
    ${hintFields(hints, side, where)}`;
}
function drawUpHints() { $("uphints").innerHTML = batchRows(upSide, upHints, "up", upCards); }
function drawHintDlg(focus) {   // the batch's Edit pop-up: side, cards per pocket, factions, sets, note, filter
  const b = B.find((x) => x.name === editing.name) || {}, other = B.find((x) => x.running);
  $("htitle").textContent = `Edit ${editing.name}`;
  $("hbody").innerHTML = `<div class="hgrid">${batchRows(editing.side, editing.hints, "ed", editing.cards)}</div>`;
  $("hrun").textContent = b.processed ? "Save & run again" : "Save & process";
  $("hrun").disabled = !!other; $("hrun").title = other ? `${other.name} is being processed` : "";
  if (focus) { const el = $("hbody").querySelector(focus); if (el) el.focus(); }
}
async function hintDlgSave(run) {
  const btns = ["hcancel", "hsave", "hrun"].map($); btns.forEach((x) => { x.disabled = true; });
  let r = { ok: true };
  let marked = [];
  if (editing.cards !== editing.savedCards) {   // cards per pocket first, so a reading started next counts with it
    r = await savePocketCards(editing.name, editing.cards);
    if (r.ok) {   // saved, even if what follows fails: reopening shows it
      editing.savedCards = r.pocket_cards; marked = r.marked;
      const b = B.find((x) => x.name === editing.name); if (b) b.pocket_cards = r.pocket_cards;
    }
  }
  if (r.ok) r = run ? await startProcess(editing.name, editing.side, editing.hints) : await saveHints(editing.name, editing.side, editing.hints);
  btns.forEach((x) => { x.disabled = false; });
  if (!r.ok) { $("hmsg").className = "msg err"; $("hmsg").textContent = r.error; return; }
  if (marked.length) histMsg(`${marked.length} of your changes to ${editing.name} ${marked.length === 1 ? "needs" : "need"} checking: see Review.`);
  editing = null; $("hdlg").close(); loadBatches();
}
$("hsave").onclick = () => hintDlgSave(false);
$("hrun").onclick = () => hintDlgSave(true);
$("hcancel").onclick = () => $("hdlg").close();
$("hdlg").addEventListener("close", () => { editing = null; });
// the pop-ups' bodies scroll on their own: a (?) help left open would stay where its button was
document.querySelectorAll("dialog .dbody").forEach((d) => d.addEventListener("scroll", closeTips, { passive: true }));
function drawCards(focus) {
  $("batches").innerHTML = B.map((b) => batchCard(b, B.find((x) => x.running) ? B.find((x) => x.running).name : null)).join("");
  if (focus) { const el = $("batches").querySelector(focus); if (el) el.focus(); }
}
// one set of listeners each for the upload pop-up and the Edit pop-up
function hintEvents(box, state, redraw) {   // state(): {side, hints, cards} being edited, or null
  box.addEventListener("click", (e) => {
    const st = state(); if (!st) return;
    const f = e.target.closest("[data-fac]"), u = e.target.closest("[data-unset]"), s = e.target.closest("[data-hside] button");
    const per = e.target.closest("[data-per]");
    if (f) {
      const on = new Set(st.hints.factions || []); on.has(f.dataset.fac) ? on.delete(f.dataset.fac) : on.add(f.dataset.fac);
      st.hints.factions = HF.factions.map((x) => x.code).filter((c) => on.has(c));
      f.classList.toggle("on", on.has(f.dataset.fac)); f.setAttribute("aria-pressed", on.has(f.dataset.fac));
    } else if (u) { st.hints.sets = (st.hints.sets || []).filter((c) => c !== u.dataset.unset); redraw("[list=setlist]"); }
    else if (s) { st.side = s.dataset.side; keepSide(st.hints, st.side); redraw(); }
    else if (per) { st.cards = +per.dataset.per; per.parentNode.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === per)); }
  });
  const typed = (e) => {
    const st = state(), el = e.target; if (!st || !box.contains(el)) return;
    if (el.dataset.tok) st.hints[el.dataset.tok] = el.value;
    else if (el.hasAttribute("data-narrow")) st.hints.narrow = el.checked;
    else if (el.getAttribute("list") === "setlist" && SETPICK.has(el.value)) {
      const want = new Set([...(st.hints.sets || []), ...SETPICK.get(el.value)]);
      st.hints.sets = PACKS().map((p) => p.code).filter((c) => want.has(c));
      redraw("[list=setlist]");
    }
  };
  box.addEventListener("input", typed); box.addEventListener("change", typed);
}
hintEvents($("uphints"), () => ({ get side() { return upSide; }, set side(v) { upSide = v; }, hints: upHints,
  get cards() { return upCards; }, set cards(v) { upCards = v; } }), (focus) => {
  drawUpHints(); if (focus) $("uphints").querySelector(focus).focus(); });
hintEvents($("hbody"), () => editing, (focus) => drawHintDlg(focus));
async function saveHints(name, side, hints) {
  try { await api(`api/batches/${encodeURIComponent(name)}/hints`, { side, hints }); return { ok: true }; }
  catch (err) { return { ok: false, error: err.message }; }
}
async function savePocketCards(name, cards) {   // once read, the counts change: the page takes the rebuilt collection
  let j;
  try { j = await api(`api/batches/${encodeURIComponent(name)}/pocket-cards`, { cards }); }
  catch (err) { return { ok: false, error: err.message }; }
  if (j.state) {   // unsaved set and singles changes survive
    const keep = { ...draft }, skeep = keepSingles();
    load(j.state); Object.assign(draft, keep); putSingles(skeep); render(); renderSingles(); dirty();
    CARDLIST = null;
  }
  if (PH && PH.name === name) PH = null;   // the Review screen reads the batch again: its copies per pocket changed
  return { ok: true, pocket_cards: j.pocket_cards, marked: j.corrections_to_review || [] };   // marked: titles to check
}

const NO_PHOTOS = "This batch's photos were deleted, so it can't be processed again";
// a batch's cards not counted yet (pockets still to check): the cards in a pill, with a (?)
function uncheckedLine(b) {
  if (!b.unchecked_cards) return "";
  const key = `unchk_${encodeURIComponent(b.name)}`;   // the batch's own: no whitespace, so a valid id
  return `<div class="meta"><span class="pill warn">${nCopies(b.unchecked_cards)}</span> not counted yet<button type="button"
    class="tip" popovertarget="tip_b_${key}" aria-label="About cards not counted yet">?</button></div>
    ${tipBox("b", key, "Check these cards on Review to count them.")}`;
}
function batchCard(b, running) {
  const pill = b.cards_only ? '<span class="pill done">Cards kept</span>' : b.running ? '<span class="pill run">Processing</span>' : b.failed ? '<span class="pill err">Failed</span>'
    : b.processed ? '<span class="pill done">Processed</span>' : '<span class="pill">Not processed</span>';
  const sides = ["corp", "runner", ""].map((s) => `<option value="${s}"${s === b.side ? " selected" : ""}>${SIDE_NAMES[s]}</option>`).join("");
  return `<div class="bcard" data-name="${esc(b.name)}">
    <div class="ttl"><b title="${esc(b.name)}">${esc(b.name)}</b>${pill}</div>
    <div class="meta">${b.cards_only ? `photos missing · added ${b.added}` : `${b.photos} photo${b.photos === 1 ? "" : "s"} · added ${b.added}`}${b.processed
      ? ` · ${SIDE_NAMES[b.side] || "Mixed"} · ${nCopies(b.cards)} read` : ""}</div>
    ${uncheckedLine(b)}
    <div class="meta hsum"><span title="${esc(hintText(b.side, b.hints, true))}">${esc(hintText(b.side, b.hints))}</span>
      <button class="linkbtn" data-act="hints" ${b.running || b.cards_only || confirming === b.name ? "disabled" : ""}
        ${b.cards_only ? `title="${NO_PHOTOS}"` : ""}>${Object.keys(b.hints || {}).length ? "Edit" : "Add hints"}</button></div>
    ${b.running ? `<div><div class="prog"><i class="fill"></i></div><div class="log meta">Starting…</div></div>` : ""}
    ${confirming === b.name ? `<div class="confirm">${b.cards_only
        ? `<p>Remove the ${nCopies(b.cards)} read from <b>${esc(b.name)}</b> from your collection? Your decks are updated to match. This can't be undone.</p>
           <div class="row"><button class="btn" data-act="keep">Cancel</button><span class="grow"></span><button class="btn danger solid" data-act="drop-cards">Remove cards</button></div>`
        : b.processed
        ? `<p>Delete the ${nPhotos(b.photos)} in <b>${esc(b.name)}</b> for good. What about the ${nCopies(b.cards)} (${nCards(b.titles)}) read from them?</p>
           <div class="row"><button class="btn" data-act="keep">Cancel</button><span class="grow"></span>
             <button class="btn" data-act="keep-cards" title="Deletes the photos; the cards stay in your collection">Keep cards</button>
             <button class="btn danger solid" data-act="drop-cards" title="Deletes the photos and takes their cards out of your collection">Delete cards too</button></div>`
        : `<p>Delete the ${nPhotos(b.photos)} in <b>${esc(b.name)}</b> for good? This can't be undone.</p>
           <div class="row"><button class="btn" data-act="keep">Cancel</button><span class="grow"></span><button class="btn danger solid" data-act="drop-cards">Delete photos</button></div>`}</div>`
      : `<div class="row"><select aria-label="Side" ${b.running || b.cards_only ? "disabled" : ""} ${b.cards_only ? `title="${NO_PHOTOS}"` : ""}>${sides}</select>
        <button class="btn${b.processed ? "" : " primary"}" data-act="process" ${running || b.cards_only ? "disabled" : ""}
          title="${b.cards_only ? NO_PHOTOS : running && running !== b.name ? "Another batch is being processed" : ""}">${b.processed ? "Run again" : "Process"}</button></div>
      <div class="row dock"><button class="btn danger" data-act="delete" ${b.running ? "disabled" : ""}>Delete</button><span class="grow"></span>
        <button class="btn" data-act="fix" ${b.processed && !b.running ? "" : "disabled"}
          title="${b.processed ? "" : "Process the batch first"}">Review${b.to_check ? ` · ${b.to_check} to check` : ""}</button></div>`}
  </div>`;
}

async function loadBatches() {
  const j = await api("api/batches");
  HF = j.form; setList(); showUnchecked(j);
  const failed = new Set(B.filter((b) => b.failed).map((b) => b.name));
  B = j.batches.map((b) => ({ ...b, failed: failed.has(b.name) && !b.running }))
    .sort((a, b) => b.added.localeCompare(a.added) || a.name.localeCompare(b.name));
  $("bcount").textContent = B.length ? `${B.length} batch${B.length === 1 ? "" : "es"} · ${nPhotos(B.reduce((n, b) => n + b.photos, 0))}` : "No batches yet.";
  $("hcount").textContent = B.length || "";
  $("batches").innerHTML = B.map((b) => batchCard(b, j.running)).join("") || `<p class="aside">No photo batches yet.</p>`;
  if (j.running && !polling) poll(j.running);
}

function poll(name) {
  const tick = async () => {
    const s = await api(`api/batches/${encodeURIComponent(name)}/status`);
    const card = [...document.querySelectorAll(".bcard")].find((r) => r.dataset.name === name);
    if (s.running && card && card.querySelector(".fill")) {
      const runs = [s.reads.low, s.reads.medium, s.reads.xhigh], done = runs.reduce((a, b) => a + b, 0), total = 3 * s.photos || 1;
      const pass = runs.findIndex((n) => n < s.photos);   // the photos are read three times over
      card.querySelector(".fill").style.width = Math.min(100, 100 * done / total) + "%";
      const last = (s.log.filter((l) => l.trim()).pop() || "").slice(0, 300);
      card.querySelector(".log").textContent = pass >= 0 ? `Processing the photos, round ${pass + 1} of 3: ${runs[pass]} of ${s.photos} done`
        : "Processing each card, then counting";
      card.querySelector(".log").title = last;   // the last line of the processing log, for when something goes wrong
    } else if (s.running && !card) await loadBatches();
    if (!s.running) {
      clearInterval(polling); polling = null;
      await loadBatches();
      if (s.exit) { const b = B.find((x) => x.name === name); if (b) { b.failed = true; $("batches").innerHTML = B.map((x) => batchCard(x, null)).join(""); } }
    }
  };
  polling = setInterval(tick, 3000); tick();
}

$("batches").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-act]"); if (!btn) return;
  const card = btn.closest(".bcard"), name = card.dataset.name, act = btn.dataset.act;
  if (act === "fix") { location.hash = "#batch/" + encodeURIComponent(name); return; }
  if (act === "hints") { const b = B.find((x) => x.name === name);
    histMsg("");
    editing = { name, side: b.side, hints: JSON.parse(JSON.stringify(b.hints || {})), cards: b.pocket_cards || 1, savedCards: b.pocket_cards || 1 };
    $("hmsg").textContent = ""; drawHintDlg(); $("hdlg").showModal(); return; }
  if (act === "delete") { confirming = name; return loadBatches(); }
  if (act === "keep") { confirming = null; return loadBatches(); }
  if (act === "process") {
    document.querySelectorAll('[data-act="process"]').forEach((x) => { x.disabled = true; });
    const r = await startProcess(name, card.querySelector("select").value);
    if (!r.ok) upMsg(r.error, "err");
    return loadBatches();
  }
  if (act === "keep-cards" || act === "drop-cards") {
    const keepCards = act === "keep-cards", b = B.find((x) => x.name === name);
    card.querySelectorAll(".confirm button").forEach((x) => { x.disabled = true; });
    btn.textContent = "Deleting…";
    const j = await api(`api/batches/${encodeURIComponent(name)}/delete`, { keep_cards: keepCards }).catch((err) => ({ error: err.message }));
    confirming = null;
    if (j.error) upMsg(`Couldn't delete ${name}: ${j.error}`, "err");
    else {
      upMsg(b && b.cards_only ? `Cards from ${name} removed; collection and decks rebuilt.`
        : keepCards ? `Photos in ${name} deleted; its ${b ? nCopies(b.cards) : "cards"} stay in your collection.`
        : `${name} deleted${j.rebuilt ? "; collection and decks rebuilt" : ""}.`, "ok");
      if (j.state) { const keep = { ...draft }; load(j.state); for (const k in keep) if (k in draft) draft[k] = keep[k]; render(); dirty(); }
    }
    return loadBatches();
  }
});

window.addEventListener("beforeunload", (e) => { if (allChanges() || bchanges().length || (SET && cchanges().length) || pDirty()) e.preventDefault(); });

/* ---------- Cards → Manually added: a row per card and set, with its copies (below zero: manually removed). Edits
   are drafts, saved with the page's Save bar. Picking a set moves a row's copies there, joining a row the card already
   has in that set. ---------- */
const CARD_BY = {};
async function loadCards() {
  if (CARDLIST) return;
  CARDLIST = [];
  const j = await api("api/cards");
  CARDLIST = j.cards;
  for (const c of CARDLIST) CARD_BY[c.title] = c;
  renderSingles(); fillTitles(); if (view() === "batch") renderBatch();
}
const setOrder = (c) => { const i = PACKS().findIndex((p) => p.code === c); return c ? (i < 0 ? 999 : i) : -1; };   // release order
const setsOf = (t) => [...((CARD_BY[t] || {}).sets || [])].sort((a, b) => setOrder(a) - setOrder(b));
const signed = (n) => (n > 0 ? "+" + n : n < 0 ? "−" + -n : "0");
function singleRow(r) {
  const opts = (r.set ? "" : `<option value="" selected>Pick a set</option>`) +
    setsOf(r.title).map((c) => `<option value="${esc(c)}"${c === r.set ? " selected" : ""}>${esc(packName(c))}</option>`).join("");
  return `<tr data-id="${r.id}"><td><span class="dotf" data-f="${esc((CARD_BY[r.title] || {}).faction || "")}"></span>${esc(r.title)}</td>
    <td><select data-sset aria-label="Set">${opts}</select></td>
    <td class="num"><span class="step"><button type="button" data-d="-1" aria-label="one fewer">−</button><b></b><button type="button" data-d="1" aria-label="one more">+</button></span></td></tr>`;
}
const LIMIT = 99;   // copies manually added or removed, per card and set (the server's limit)
// the copies of a card you'd own with the drafts: its copies before any manually added (base), plus its rows
const ownedNow = (t) => ((CARD_BY[t] || {}).base || 0) + sdraft.filter((x) => x.title === t).reduce((n, x) => n + x.copies, 0);
function showSrow(tr, r) {   // a row's copies, its stepper's limits, its sort values and whether it differs from what's saved
  const b = tr.querySelector("b"), [minus, plus] = tr.querySelectorAll(".step button");
  b.textContent = signed(r.copies); b.className = r.copies < 0 ? "neg" : "";
  minus.disabled = r.copies <= -LIMIT || ownedNow(r.title) <= 0;   // never fewer than 0 copies of a card
  plus.disabled = r.copies >= LIMIT;
  tr.cells[1].dataset.v = r.set ? packName(r.set) : ""; tr.cells[2].dataset.v = r.copies;
  tr.classList.toggle("changed", (stable(ssaved).get(skey(r)) || 0) !== r.copies);
}
function singlesHead() {   // "3 cards, 7 copies manually added, 1 manually removed"
  const tip = `<button type="button" class="tip" popovertarget="tip_added" aria-label="About manually added cards">?</button>`;
  const live = sdraft.filter((r) => r.copies);
  if (!sdraft.length) return `<span>Manually added cards${tip}</span>`;
  const add = live.reduce((n, r) => n + Math.max(0, r.copies), 0), off = live.reduce((n, r) => n + Math.max(0, -r.copies), 0);
  return `<span>${nCards(new Set(live.map((r) => r.title)).size)}, ${nCopies(add)} manually added${off ? `, ${off.toLocaleString()} manually removed` : ""}${tip}</span>`;
}
function renderSingles() {
  const el = $("mysingles");
  if (!CARDLIST || !CARDLIST.length) { el.innerHTML = `<h2>Manually added cards</h2><div class="fset"><div class="pack"><span class="ev">Loading cards…</span></div></div>`; return; }
  const rows = [...sdraft].sort((a, b) => a.title.localeCompare(b.title) || setOrder(a.set) - setOrder(b.set));
  el.innerHTML = rows.length
    ? `<h2>${singlesHead()}<span class="n match"></span></h2>
      <div class="missw"><table class="miss"><thead><tr>${sortHead("Card", true)}${sortHead("Set")}${sortHead("Copies", false, true)}</tr></thead>
      <tbody>${rows.map(singleRow).join("")}</tbody></table><p class="nomatch" hidden></p></div>`
    : `<h2>${singlesHead()}</h2><div class="fset"><div class="pack"><span class="ev">None yet. Find a card above, or add from <a href="#cards/missing">Missing</a>.</span></div></div>`;
  for (const tr of el.querySelectorAll("tbody tr")) showSrow(tr, sdraft.find((r) => r.id === +tr.dataset.id));
  searchSingles();
}
function searchSingles() {   // the box filters the rows (the heading's counts stay the whole list's), and lists other cards that match, each with Add
  const el = $("mysingles"), q = $("sq").value.trim().toLowerCase();
  filterTable($("sq"), el);
  const none = el.querySelector(".nomatch");
  if (none && !none.hidden) none.textContent = `No manually added card matches “${$("sq").value.trim()}”.`;
  $("sresults").hidden = !q;
  if (!q || !CARDLIST || !CARDLIST.length) return;
  const hits = CARDLIST.filter((c) => c.title.toLowerCase().includes(q))   // listed ones too: Add gives a card another set
    .sort((a, b) => (b.title.toLowerCase().startsWith(q) - a.title.toLowerCase().startsWith(q)) || a.title.localeCompare(b.title));
  $("sresults").innerHTML = `<h2>Matches <span class="n">${hits.length > 30 ? `first 30 of ${hits.length}` : hits.length}</span></h2>` +
    (hits.length ? hits.slice(0, 30).map((c) => `<div class="pack" data-t="${esc(c.title)}"><span><span class="dotf" data-f="${esc(c.faction)}"></span><span class="name">${esc(c.title)}</span>
      <span class="ev">${esc([c.side, c.type, c.pack].filter(Boolean).join(" · "))}</span></span><span></span>
      <span class="act"><button type="button" class="btn" data-addcard>Add</button></span></div>`).join("")
      : `<div class="pack"><span class="ev">No other card matches “${esc(q)}”.</span></div>`);
}
$("sq").oninput = searchSingles;
const srowOf = (tr) => sdraft.find((r) => r.id === +tr.dataset.id);
const focusSet = (r) => { const tr = $("mysingles").querySelector(`tr[data-id="${r.id}"]`); if (tr) tr.querySelector("select").focus(); };
$("cards-added").addEventListener("click", (e) => {
  const sb = e.target.closest("button[data-sort]");
  if (sb) return sortBy(sb.parentElement);
  const add = e.target.closest("button[data-addcard]");
  if (add) {   // a card from the search: one more copy on its row with no set yet, else a new one; then pick its set
    const t = add.closest(".pack").dataset.t;
    let r = sdraft.find((x) => x.title === t && !x.set);
    if (r) r.copies = Math.min(LIMIT, r.copies + 1); else sdraft.push(r = { id: ++SID, title: t, set: "", copies: 1 });
    $("sq").value = ""; renderSingles(); dirty(); focusSet(r);
    return;
  }
  const b = e.target.closest(".step button"); if (!b) return;
  const tr = b.closest("tr"), r = srowOf(tr), d = +b.dataset.d;
  if (d < 0 && ownedNow(r.title) <= 0) return;
  r.copies = Math.max(-LIMIT, Math.min(LIMIT, r.copies + d));
  for (const x of $("mysingles").querySelectorAll("tbody tr")) {   // the card's other rows: their − follows its total
    const xr = srowOf(x); if (xr.title === r.title) showSrow(x, xr);
  }
  $("mysingles").querySelector("h2 > span").outerHTML = singlesHead(); dirty();
});
$("cards-added").addEventListener("change", (e) => {
  const sel = e.target.closest("select[data-sset]"); if (!sel) return;
  const tr = sel.closest("tr"), r = srowOf(tr), to = sel.value;
  const other = sdraft.find((x) => x !== r && x.title === r.title && x.set === to);
  if (other) {   // the card already has a row in that set: the two become one
    const n = other.copies + r.copies;
    if (n < -LIMIT || n > LIMIT) {
      sel.value = r.set;
      dirty(`Can't move: ${r.title} would have ${signed(n).replace("+", "")} copies in ${packName(to)}. Keep it within −${LIMIT} to ${LIMIT}.`, "err");
      return;
    }
    other.copies = n; sdraft = sdraft.filter((x) => x !== r);
    renderSingles(); dirty(); focusSet(other);
    return;
  }
  r.set = to;
  if (to) { const none = sel.querySelector('option[value=""]'); if (none) none.remove(); }   // a set picked: no going back to none
  showSrow(tr, r); dirty();
});

/* ---------- all cards: every card you own and where its copies came from (api/owned), read only ---------- */
async function loadAll() {
  const el = $("allcards");
  if (!el.innerHTML) el.innerHTML = `<h2>Your cards</h2><div class="fset"><div class="pack"><span class="ev">Loading…</span></div></div>`;
  const r = await api("api/owned").catch((err) => ({ error: err.message }));
  if (view() !== "cards" || cardsSub() !== "all") return;
  if (r.error) { el.innerHTML = `<h2>Your cards</h2><div class="fset"><div class="pack"><span class="ev err">Couldn't load your cards: ${esc(r.error)}</span></div></div>`; return; }
  if (!r.owned.length) { el.innerHTML = `<h2>Your cards</h2><div class="fset"><div class="pack"><span class="ev">No cards yet.</span></div></div>`; return; }
  el.innerHTML = `<h2><span>${nCards(r.titles)}, ${nCopies(r.cards)}</span><span class="n match"></span></h2>
    <div class="missw"><table class="miss"><thead><tr>${sortHead("Card", true)}${sortHead("Copies", false, true)}${sortHead("From")}</tr></thead>
    <tbody>${r.owned.map((c) => `<tr><td><span class="dotf" data-f="${esc(c.faction)}"></span>${esc(c.title)}</td>
      <td class="num" data-v="${c.copies}">${c.copies}</td><td>${esc(fromText(c.from))}</td></tr>`).join("")}</tbody></table>
    <p class="nomatch" hidden></p></div>`;
  filterTable($("aq"), el);
}
function fromText(from) {   // "Binder 1 ×2 · Core Set ×3 · manually added ×1": the copies only when there's more than one source;
  // a binder's correction: "(+1 manually added)" or "(−1 manually removed)"; a manually added set, or a constructed
  // deck: its name; copies taken off: "−1 manually removed"
  const many = from.length > 1, x = (n) => (many ? ` ×${n}` : "");
  return from.map((f) => f.set !== undefined || f.deck !== undefined ? `${f.name}${x(f.copies)}`
    : f.name !== undefined ? `${f.name}${x(f.copies)}${f.hand ? ` (${f.hand > 0 ? `+${f.hand} manually added` : `−${-f.hand} manually removed`})` : ""}`
    : f.added ? `manually added${x(f.added)}` : `−${-f.removed} manually removed`).join(" · ");
}
/* A filter box over a section's table: rows whose first cols cells contain what's typed; the matches in the heading
   (.match), and a line when none do (.nomatch). */
function filterTable(box, sec, cols = 1) {
  const q = box.value.trim().toLowerCase(), rows = [...sec.querySelectorAll("tbody tr")];
  let n = 0;
  for (const r of rows) { const hit = !q || [...r.cells].slice(0, cols).some((c) => c.textContent.toLowerCase().includes(q)); r.hidden = !hit; n += hit; }
  const match = sec.querySelector(".match"), none = sec.querySelector(".nomatch");
  if (!match) return;
  match.textContent = q && n ? `${n.toLocaleString()} match${n === 1 ? "" : "es"}` : "";
  none.hidden = !q || !!n; none.textContent = `No card matches “${box.value.trim()}”.`;
}
$("aq").oninput = () => filterTable($("aq"), $("allcards"));
$("mq").oninput = () => { filterTable($("mq"), $("missingcards"), 2); closeAsk(); missingShown(); };   // by card or set
for (const id of ["allcards", "missingcards"])
  $(id).addEventListener("click", (e) => { const sb = e.target.closest("button[data-sort]"); if (sb) sortBy(sb.parentElement); });

/* ---------- adding missing cards, on Cards → Missing and in each set's list on Sets → Automatically discovered: Add on
   a row opens a small form in it (copies, and any set the card comes in); Add all shown, or a set's Add all, adds every
   row after a confirmation in the page. Either saves straight away (api/missing/add), then the list is read again: its
   sets stay open, and focus goes to the same row's Add, else the next row's or the one before, else the set's header
   (Missing: the filter). ---------- */
let adding = null, ASK = null, AFTER = null;   // the open form {box, i}; the open confirmation {el, cards, code, from}; after an add: {box, keys, code, open}
let FMSG = null;                               // a discovered set's result line: {code, text, cls}
let SENDING = false, INFLIGHT = false;         // an add on its way: every Add waits until a list is drawn after its answer
const ADD_BUTTON = `<button type="button" class="btn" data-add>Add</button>`;
const rowsOf = (box) => (box.id === "fsets" ? FOUND : MISSING);
const codeOf = (box, i) => (box.id === "fsets" ? FOUND[i].code : null);   // where its result line goes: the set's, or Missing's (null)
const rowKey = (m) => `${m.code}/${m.title}`;
const fsetOf = (code) => [...$("fsets").querySelectorAll(".fset")].find((f) => f.dataset.code === code);
function say(code, text, cls) {   // the result line: under a discovered set's header (code), or Missing's (null)
  if (code === null) return mMsg(text, cls);
  FMSG = text ? { code, text, cls } : null;
  showFmsg();
}
function showFmsg() {
  $("fsets").querySelectorAll(".fmsg").forEach((x) => x.remove());
  const f = FMSG && fsetOf(FMSG.code);
  if (f) f.firstElementChild.insertAdjacentHTML("afterend", `<div class="msgline fmsg${FMSG.cls ? " " + FMSG.cls : ""}">${esc(FMSG.text)}</div>`);
}
const formMax = (m) => Math.min(LIMIT, m.copies);   // the most the form adds: the copies missing
// Add all's cards: each with its copies missing, but never more than its row in that set still takes
const roomIn = (t, code) => LIMIT - (((S && S.adjustments) || []).find((r) => r.title === t && r.set === code) || { copies: 0 }).copies;
const allOf = (rows) => rows.map((m) => ({ title: m.title, set: m.code, copies: Math.min(m.copies, roomIn(m.title, m.code)) })).filter((c) => c.copies > 0);
function addForm(m) {   // copies: the copies missing, 1 to that; set: every set the card comes in, starting at the row's
  return `<span class="addf"><label>Copies <input type="number" min="1" max="${formMax(m)}" step="1" value="${formMax(m)}" data-n></label>
    <label>Set <select data-set>${m.sets.map((c) => `<option value="${esc(c)}"${c === m.code ? " selected" : ""}>${esc(packName(c))}</option>`).join("")}</select></label>
    <button type="button" class="btn primary" data-go>Add</button><button type="button" class="btn" data-cancel>Cancel</button></span>`;
}
function closeAdd(refocus) {   // the open form back to its Add button
  const c = adding && adding.box.querySelector(`tr[data-i="${adding.i}"] td.act`);
  adding = null;
  if (!c) return;
  c.innerHTML = ADD_BUTTON;
  if (refocus) c.querySelector("button").focus();
}
// an add from Missing changes the manually added rows: with unsaved changes to them, it waits for Save or Discard
const ADD_WAITS = "Save or discard your changes to manually added cards first.";
function lockAdds(on) {   // every Add, Add all and Add all shown, while an add is on its way
  SENDING = on;
  for (const b of document.querySelectorAll("#fsets [data-add], #fsets [data-addall], #missingcards [data-add]")) b.disabled = on;
  $("maddall").disabled = on || !shownMissing().length;
}
// a list drawn again, or not drawn after all: adds go again, unless the answer hasn't come (then the new buttons wait too)
function doneAdding() { AFTER = null; if (SENDING) lockAdds(INFLIGHT); }
function openAdd(box, i) {   // one form open at a time
  if (SENDING) return;
  closeAdd(); closeAsk(); say(codeOf(box, i), "");
  if (schanges().length) return say(codeOf(box, i), ADD_WAITS, "err");
  adding = { box, i };
  const c = box.querySelector(`tr[data-i="${i}"] td.act`);
  c.innerHTML = addForm(rowsOf(box)[i]);
  c.querySelector("[data-n]").select();
}
function askAdd(el, cards, code, from) {   // the confirmation (el: its .mconfirm) before adding cards; from: the button that asked
  if (SENDING || !cards.length) return;
  closeAdd(); closeAsk(); say(code, "");
  if (schanges().length) return say(code, ADD_WAITS, "err");
  ASK = { el, cards, code, from };
  el.querySelector("p").textContent = `Add ${nCopies(cards.reduce((n, c) => n + c.copies, 0))} of ${nCards(new Set(cards.map((c) => c.title)).size)}?`;
  el.hidden = false;
  const go = el.querySelector("[data-askgo]"); go.disabled = false; go.focus();
}
function closeAsk(refocus) {
  if (!ASK) return;
  ASK.el.hidden = true;
  if (refocus) ASK.from.focus();
  ASK = null;
}
async function addMissing(cards, buttons, box, code, keys) {   // saved straight away; the list is read again, so a row shrinks or goes
  if (SENDING) return;
  if (schanges().length) return say(code, ADD_WAITS, "err");
  buttons.forEach((b) => { b.disabled = true; }); lockAdds(true); INFLIGHT = true;
  const j = await api("api/missing/add", { cards }).catch((err) => ({ error: err.message }));
  INFLIGHT = false;
  if (j.error) { buttons.forEach((b) => { b.disabled = false; }); lockAdds(false); say(code, `Couldn't add: ${j.error}`, "err"); return; }
  const one = cards.length === 1 ? cards[0] : null;
  say(code, one ? `Manually added ${nCopies(j.copies)} of ${one.title} (${packName(one.set)}).` : `Manually added ${nCopies(j.copies)}.`, "ok");
  AFTER = { box: box.id, keys, code, open: [...$("fsets").querySelectorAll('button.pack[aria-expanded="true"]')].map((b) => b.closest(".fset").dataset.code) };
  const keep = { ...draft }, skeep = keepSingles();   // unsaved set and singles changes survive
  CARDLIST = null; adding = null; closeAsk();
  load(j.state); Object.assign(draft, keep); putSingles(skeep); render(); renderSingles(); dirty();
}
function focusAfter(box) {   // once a list is drawn again: after an add made in it, focus near where it was
  const after = AFTER; doneAdding();
  if (!after || after.box !== box.id) return;
  const { keys, code } = after;
  const rows = [...box.querySelectorAll("tbody tr")].filter((r) => !r.hidden);
  const r = keys.map((k) => rows.find((x) => x.dataset.key === k)).find(Boolean);
  if (r) return r.querySelector("[data-add]").focus();
  if (code === null) return $("mq").focus();
  const f = fsetOf(code);
  if (!f) return;
  const h = f.querySelector(".pack");
  if (h.tagName !== "BUTTON") h.tabIndex = -1;   // a set now complete: its line, which doesn't open
  h.focus();
}
const listOf = (el) => (el.id === "fsets" ? el : $("missingcards"));
for (const id of ["cards-missing", "fsets"]) {
  $(id).addEventListener("click", (e) => {
    const box = listOf(e.currentTarget), a = e.target.closest("button[data-askcancel], button[data-askgo]");
    if (a) { if (!ASK) return; if (a.dataset.askcancel !== undefined) return closeAsk(true); return addMissing(ASK.cards, [a], box, ASK.code, []); }
    const all = e.target.closest("button[data-addall]");   // a set's Add all: every card it misses, to that set
    if (all) { const code = all.closest(".fset").dataset.code;
      return askAdd(all.closest(".missw").querySelector(".mconfirm"), allOf(FOUND.filter((m) => m.code === code)), code, all); }
    const b = e.target.closest("button[data-add], button[data-go], button[data-cancel]"); if (!b) return;
    const tr = b.closest("tr"), i = +tr.dataset.i, m = rowsOf(box)[i], code = codeOf(box, i);
    if (b.dataset.add !== undefined) return openAdd(box, i);
    if (b.dataset.cancel !== undefined) return closeAdd(true);
    const n = +tr.querySelector("[data-n]").value;
    if (!(Number.isInteger(n) && n >= 1 && n <= formMax(m))) { say(code, `Copies: 1 to ${formMax(m)}.`, "err"); return; }
    const near = (dir) => { let r = tr[dir]; while (r && r.hidden) r = r[dir]; return r; };   // the rows to put focus on after, in turn
    const keys = [tr, near("nextElementSibling"), near("previousElementSibling")].filter(Boolean).map((r) => r.dataset.key);
    addMissing([{ title: m.title, set: tr.querySelector("[data-set]").value, copies: n }], [...tr.querySelectorAll("button")], box, code, keys);
  });
  $(id).addEventListener("keydown", (e) => {   // in a form: Enter adds, Esc cancels; in a confirmation, Esc cancels
    if (e.target.closest(".addf")) {
      if (e.key === "Enter" && e.target.matches("input[data-n], select[data-set]")) {   // not on the buttons: they do their own
        e.preventDefault(); e.target.closest(".addf").querySelector("[data-go]").click();
      }
      if (e.key === "Escape") closeAdd(true);
    } else if (e.target.closest(".mconfirm") && e.key === "Escape") closeAsk(true);
  });
}

/* ---------- missing cards: every automatically discovered set's missing cards (api/sets/recognised) ---------- */
let MISSING = [];   // the rows listed
async function loadMissing() {
  const el = $("missingcards"), line = (text, cls = "") => `<h2>Missing cards</h2><div class="fset"><div class="pack"><span class="ev ${cls}">${text}</span></div></div>`;
  if (!el.innerHTML) el.innerHTML = line("Loading…");
  const r = await api("api/sets/recognised").catch((err) => ({ error: err.message }));
  if (view() !== "cards" || cardsSub() !== "missing") return doneAdding();
  MISSING = []; if (adding && adding.box === el) adding = null; closeAsk();
  if (r.error) { el.innerHTML = line(`Couldn't load the missing cards: ${esc(r.error)}`, "err"); doneAdding(); return missingShown(); }
  MISSING = r.sets.flatMap((s, i) => s.missing.map((m) => ({ ...m, code: s.code, set: s.name, order: i })));   // release order, then card A–Z
  if (!MISSING.length) { el.innerHTML = line(r.sets.length ? "Nothing missing." : "No sets discovered in your photos yet."); missingShown(); return focusAfter(el); }
  const cards = new Set(MISSING.map((m) => m.title)).size, copies = MISSING.reduce((n, m) => n + m.copies, 0);
  el.innerHTML = `<h2><span>${nCards(cards)}, ${nCopies(copies)} missing</span><span class="n match"></span></h2>
    <div class="missw"><table class="miss"><thead><tr>${sortHead("Card")}${sortHead("Set", true)}${sortHead("Missing", false, true)}<th></th></tr></thead>
    <tbody>${MISSING.map((m, i) => `<tr data-i="${i}" data-key="${esc(rowKey(m))}"><td><span class="dotf" data-f="${esc(m.faction || "")}"></span>${esc(m.title)}</td>
      <td data-v="${String(m.order).padStart(4, "0")}">${esc(m.set)}</td><td class="num" data-v="${m.copies}">${m.copies}</td>
      <td class="act">${ADD_BUTTON}</td></tr>`).join("")}</tbody></table>
    <p class="nomatch" hidden></p></div>`;
  filterTable($("mq"), el, 2);
  missingShown();
  focusAfter(el);
}
const shownMissing = () => [...$("missingcards").querySelectorAll("tbody tr")].filter((r) => !r.hidden).map((r) => MISSING[+r.dataset.i]);
function missingShown() { $("maddall").disabled = !shownMissing().length; }   // after the list or the filter changes
function mMsg(text, cls) { $("mmsg").className = "msgline lead" + (cls ? " " + cls : ""); $("mmsg").textContent = text; }
$("maddall").onclick = () => {
  const cards = allOf(shownMissing());
  if (cards.length) askAdd($("mconfirm"), cards, null, $("maddall"));
};

/* ---------- sets in your photos: the sets worked out from the counted cards (api/sets/recognised); a set's missing
   cards can be added (above) ---------- */
let FOUND = [];   // every set's missing cards, as its lists show them
async function loadFound() {
  const el = $("fsets");
  if (!el.innerHTML) el.innerHTML = `<h2>Sets in your photos</h2><div class="fset"><div class="pack"><span class="ev">Loading…</span></div></div>`;
  const r = await api("api/sets/recognised").catch((err) => ({ error: err.message }));
  if (view() !== "sets" || setsSub() !== "found") return doneAdding();
  FOUND = []; if (adding && adding.box === el) adding = null; closeAsk();
  if (r.error) { el.innerHTML = `<h2>Sets in your photos</h2><div class="fset"><div class="pack"><span class="ev err">Couldn't load the sets: ${esc(r.error)}</span></div></div>`; return doneAdding(); }
  FOUND = r.sets.flatMap((s) => s.missing.map((m) => ({ ...m, code: s.code, set: s.name })));
  const tip = `<button type="button" class="tip" popovertarget="tip_found" aria-label="About sets in your photos">?</button>`;
  const empty = !r.pockets ? "No cards from your photos are counted yet." : !r.sets.length ? "No sets in your photos yet." : "";
  el.innerHTML = `<h2><span>${r.sets.length ? `${nOf(r.sets.length, "set")} in your photos` : "Sets in your photos"}${tip}</span></h2>` +
    (empty ? `<div class="fset"><div class="pack"><span class="ev">${empty}</span></div></div>` : r.sets.map(foundRow).join(""));
  if (AFTER && AFTER.box === "fsets") for (const code of AFTER.open) {   // after an add: the sets that were open stay open
    const b = fsetOf(code) && fsetOf(code).querySelector("button.pack");
    if (b) openSetList(b, true);
  }
  showFmsg();
  focusAfter(el);
}
// a sortable column's header: the table opens sorted by the first column, A–Z
const sortHead = (label, on = false, num = false) =>
  `<th aria-sort="${on ? "ascending" : "none"}"${num ? " data-num" : ""}><button type="button" data-sort>${label}</button></th>`;
function foundRow(s) {
  const head = `<span><span class="name">${esc(s.name)}</span>${s.count > 1 ? `<span class="boxes">×${s.count}</span>` : ""}
      <span class="ev">${(s.copies_seen + s.copies_added).toLocaleString()} of ${nCopies(s.copies_full)}${s.copies_added ? `, ${s.copies_added.toLocaleString()} manually added` : ""}</span></span>
    <span class="yr">${(s.date || "").slice(0, 4)}</span>`;
  if (!s.missing_copies) return `<div class="fset" data-code="${esc(s.code)}"><div class="pack">${head}<span class="state"><span class="pill done">complete</span></span></div></div>`;
  const rows = FOUND.map((m, i) => [m, i]).filter(([m]) => m.code === s.code).sort(([a], [b]) => a.title.localeCompare(b.title));
  return `<div class="fset" data-code="${esc(s.code)}"><button type="button" class="pack" aria-expanded="false">${head}
    <span class="state"><span class="pill warn">${s.missing_copies} missing</span><span class="chev" aria-hidden="true">›</span></span></button>
    <div class="missw" hidden><div class="fadd"><button type="button" class="btn" data-addall>Add all</button></div>
      <div class="mconfirm" hidden><p></p><div class="row"><button type="button" class="btn" data-askcancel>Cancel</button><span class="grow"></span><button type="button" class="btn primary" data-askgo>Add</button></div></div>
      <table class="miss"><thead><tr>
      ${sortHead("Card", true)}${sortHead("Missing", false, true)}<th></th></tr></thead>
      <tbody>${rows.map(([m, i]) => `<tr data-i="${i}" data-key="${esc(rowKey(m))}"><td>${esc(m.title)}</td>
        <td class="num" data-v="${m.copies}">${m.copies}</td><td class="act">${ADD_BUTTON}</td></tr>`).join("")}</tbody></table></div></div>`;
}
function openSetList(b, open) {   // a set's header: its list of missing cards opens or shuts under it
  b.setAttribute("aria-expanded", open); b.parentElement.querySelector(".missw").hidden = !open;
}
function sortBy(th) {   // a column header clicked: sort by it; again flips the order. Numbers start with the most;
  const table = th.closest("table"), i = th.cellIndex, num = th.hasAttribute("data-num");   // ties go A–Z by card
  const was = th.getAttribute("aria-sort"), dir = was === "none" ? (num ? -1 : 1) : was === "ascending" ? -1 : 1;
  table.querySelectorAll("th").forEach((h) => h.setAttribute("aria-sort", "none"));
  th.setAttribute("aria-sort", dir > 0 ? "ascending" : "descending");
  const val = (r) => { const c = r.cells[i]; return c.dataset.v ?? c.textContent; }, name = (r) => r.cells[0].textContent;
  const body = table.tBodies[0];
  [...body.rows].sort((a, b) => (num ? (val(a) - val(b)) * dir : val(a).localeCompare(val(b)) * dir)
    || name(a).localeCompare(name(b))).forEach((r) => body.appendChild(r));
}
$("fsets").addEventListener("click", (e) => {
  const sb = e.target.closest("button[data-sort]");
  if (sb) { sortBy(sb.parentElement); return; }
  const b = e.target.closest("button.pack"); if (!b) return;   // a set with missing cards: its list opens under it
  openSetList(b, b.getAttribute("aria-expanded") !== "true");
});

/* ---------- the switch to photos first (api/switch): on Sets → Manually added, until hidden, the sets that were
   manually added before it, each with Add back (api/switch/restore, one set), and the cards that now have fewer
   copies, under a header that opens like a set's missing cards. Hide asks first, in the page (api/switch/dismiss).
   After Add back, focus goes to the next set's Add back, else to Hide; after Hide, to the filter. The notice is read
   again after Add back, and after a save here, so its sets and figures are the collection's now. ---------- */
let SW = null, SWBUSY = false;   // the switch as api/switch gives it; an Add back or Hide on its way
async function loadSwitch() {
  const j = await api("api/switch").catch(() => null);
  if (j && view() === "sets" && setsSub() === "added" && !SWBUSY) { SW = j; redrawSwitch(); }
}
function redrawSwitch() {   // drawn again with new figures: the cards list stays open, and sorted, as it was
  const el = $("switchnote"), b = el.querySelector("button.pack"), open = !!b && b.getAttribute("aria-expanded") === "true";
  const th = [...el.querySelectorAll(".miss th")].find((h) => h.getAttribute("aria-sort") !== "none");
  const sort = th && { i: th.cellIndex, dir: th.getAttribute("aria-sort") };
  renderSwitch();
  const nb = el.querySelector("button.pack");
  if (nb && open) openSetList(nb, true);
  const h = sort && el.querySelectorAll(".miss th")[sort.i];
  if (h) { sortBy(h); if (h.getAttribute("aria-sort") !== sort.dir) sortBy(h); }
}
function renderSwitch() {
  const el = $("switchnote");
  el.hidden = !(SW && SW.at && !SW.dismissed);
  if (el.hidden) { el.innerHTML = ""; return; }
  const checks = (s) => s.checks.map((c) => `${c.title}: you have ${c.owned}`).join(" · ");
  const sets = SW.sets.map((s) => `<div class="fset" data-code="${esc(s.code)}"><div class="pack">
      <span><span class="name">${esc(s.name)}</span><span class="boxes">×${s.count}</span>${s.checks.length ? `<span class="ev">${esc(checks(s))}</span>` : ""}</span>
      <span></span><span class="state">${s.restored ? ADDED_BACK : `<button type="button" class="btn" data-restore>Add back</button>`}</span></div></div>`).join("");
  const d = SW.drops, fewer = d.reduce((n, x) => n + x.before - x.after, 0);   // biggest drop first, as the server sends them
  const drops = d.length ? `<div class="fset"><button type="button" class="pack" aria-expanded="false">
      <span><span class="name">${nCards(d.length)}, ${nCopies(fewer)} fewer</span></span><span></span>
      <span class="state"><span class="chev" aria-hidden="true">›</span></span></button>
    <div class="missw" hidden><table class="miss"><thead><tr>${sortHead("Card")}${sortHead("Before", false, true)}${sortHead("Now", false, true)}</tr></thead>
      <tbody>${d.map((x) => `<tr><td>${esc(x.title)}</td><td class="num" data-v="${x.before}">${x.before}</td>
        <td class="num" data-v="${x.after}">${x.after}</td></tr>`).join("")}</tbody></table></div></div>` : "";
  el.innerHTML = `<div class="swlead"><p>Your sets are now counted from your photos. These were manually added before: add back any that aren't in a binder.</p>
      <button type="button" class="btn" data-hide>Hide</button></div>
    <div class="mconfirm" hidden><p>Hide this? The sets stay listed in the change log.</p>
      <div class="row"><button type="button" class="btn" data-askcancel>Cancel</button><span class="grow"></span><button type="button" class="btn primary" data-hidego>Hide</button></div></div>
    <div class="msgline" id="swmsg"></div>${sets}${drops}`;
}
const ADDED_BACK = `<span class="pill done">Added back</span>`;
function swMsg(text, cls) { const m = $("swmsg"); if (m) { m.className = "msgline" + (cls ? " " + cls : ""); m.textContent = text; } }
function swLock(on) {   // every Add back and Hide, while one is on its way
  SWBUSY = on;
  $("switchnote").querySelectorAll("[data-restore], [data-hide], [data-hidego]").forEach((b) => { b.disabled = on; });
}
function closeHide(refocus) {
  $("switchnote").querySelector(".mconfirm").hidden = true;
  if (refocus) $("switchnote").querySelector("[data-hide]").focus();
}
async function addBack(row) {   // one set back as manually added; the collection and its counts are read again
  const code = row.dataset.code, s = SW.sets.find((x) => x.code === code);
  closeHide(); swMsg(""); swLock(true);
  const j = await api("api/switch/restore", { codes: [code] }).catch((err) => ({ error: err.message }));
  swLock(false);
  if (j.error) { swMsg(`Couldn't add back: ${j.error}`, "err"); row.querySelector("[data-restore]").focus(); return; }
  const keep = Object.fromEntries(changes().map((k) => [k, draft[k]])), skeep = keepSingles();   // unsaved changes survive
  CARDLIST = null;
  load(j.state); Object.assign(draft, keep); putSingles(skeep); render(); renderSingles(); dirty();
  SW = j.switch; redrawSwitch();   // the answer's: the set added back, and the cards' copies now
  swMsg(`Added back ${s ? s.name : code}.`, "ok");
  const rows = [...$("switchnote").querySelectorAll(".fset[data-code]")], at = rows.findIndex((r) => r.dataset.code === code);
  const next = rows.slice(at + 1).map((r) => r.querySelector("[data-restore]")).find(Boolean);
  (next || $("switchnote").querySelector("[data-hide]")).focus();
}
async function hideSwitch() {
  swMsg(""); swLock(true);
  const j = await api("api/switch/dismiss", {}).catch((err) => ({ error: err.message }));
  swLock(false);
  if (j.error) { closeHide(true); swMsg(`Couldn't hide: ${j.error}`, "err"); return; }
  SW.dismissed = true; renderSwitch(); $("q").focus();
}
$("switchnote").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.sort !== undefined) return sortBy(b.parentElement);
  if (b.classList.contains("pack")) return openSetList(b, b.getAttribute("aria-expanded") !== "true");
  if (SWBUSY) return;
  if (b.dataset.restore !== undefined) return addBack(b.closest(".fset"));
  if (b.dataset.hide !== undefined) { swMsg(""); const ask = $("switchnote").querySelector(".mconfirm"); ask.hidden = false; return ask.querySelector("[data-hidego]").focus(); }
  if (b.dataset.askcancel !== undefined) return closeHide(true);
  if (b.dataset.hidego !== undefined) return hideSwitch();
});
$("switchnote").addEventListener("keydown", (e) => { if (e.key === "Escape" && e.target.closest(".mconfirm")) closeHide(true); });

/* ---------- the Review screen: Photos (each photo with what was read on it) and Cards (the counts) ---------- */
const rtab = () => (location.hash.split("/")[2] === "cards" ? "cards" : "photos");
function showReview(name) {
  const tab = rtab(), enc = encodeURIComponent(name);
  $("rtitle").textContent = `Review: ${name}`;
  document.querySelectorAll("#rtabs a").forEach((a) => {
    a.href = `#batch/${enc}${a.dataset.rtab === "cards" ? "/cards" : ""}`; a.classList.toggle("on", a.dataset.rtab === tab); });
  $("rphotos").hidden = tab !== "photos"; $("rcards").hidden = tab !== "cards"; $("bbar").hidden = tab !== "cards";
  if (tab === "photos") openPhotos(name); else openBatch(name);
}

let PH = null, pIdx = 0, pSel = null;   // the open batch's /photos; the photo shown; the chosen pocket
const SETTLED = "settled by the close-up read";   // a pocket the close-up decided: nothing to check
const POSRE = /^(?:([LR])-)?r(\d+)c(\d+)$/;
const photoUrl = (ph, w, turn) => `api/batches/${encodeURIComponent(PH.name)}/photo/${encodeURIComponent(ph.photo)}.jpg?${w ? `w=${w}&` : ""}${turn ? `t=${turn}&` : ""}v=${ph.v || 0}`;
const needsCheck = (k) => k.state === "review" || (k.state === "voted" && !!k.flag && k.flag !== SETTLED);
const pickSet = (k) => !!k.pick_set && !needsCheck(k);   // counted, but its set wasn't read: one to check, to pick its set
const toCheck = (k) => needsCheck(k) || pickSet(k);
function posWords(pos) {
  const m = POSRE.exec(pos);
  return m ? `${m[1] ? (m[1] === "L" ? "Left page, " : "Right page, ") : ""}row ${m[2]}, column ${m[3]}` : "Not placed on the photo";
}
function guess(k) {   // a pocket to check: the card read on its own, else what most whole-photo reads matched
  const crop = (k.reads || []).find((r) => r.run === "crop" && r.title);
  if (crop) return crop.title;
  const n = {}; for (const r of k.reads || []) if (r.title) n[r.title] = (n[r.title] || 0) + 1;
  return Object.keys(n).sort((a, b) => n[b] - n[a])[0] || k.read_title || "";
}
function printingOf(title, code) { return ((PH.printings || {})[title] || []).find((x) => x.code === code); }
const cropTitle = (k) => ((k.reads || []).find((r) => r.run === "crop" && r.title) || {}).title || "";
function flagWords(f, k) {
  if (f === SETTLED) return "Recognised from the close-up.";
  if (f.startsWith("close-up read: ")) return `The close-up recognised ${(k && cropTitle(k)) || f.slice(15)}. Check which is right.`;
  if (f === "the photo shows an empty sleeve here") return "The photo shows an empty sleeve, but a card was recognised.";
  if (f.startsWith("accepted, but")) return "Recognised, but not placed on the photo.";
  return f;
}
function todoReason(k) {   // why a pocket is in To check, in a few words: from the first part of its flag that says (flags join with "; ")
  if (k.state === "review") return "unsure which card";
  for (const f of (k.flag || "").split("; ")) {
    if (f === "close-up read: no card") return "close-up shows no card";
    if (f.startsWith("close-up read: ")) return "close-up shows another card";
    if (f === "the photo shows an empty sleeve here") return "photo shows an empty sleeve";
    if (f === "accepted, but which pocket it's in isn't clear") return "not placed on the photo";
  }
  return "needs verification";
}
function fillTitles() {   // every card title, for the pocket editor's Card box
  if ($("alltitles").options.length || !CARDLIST || !CARDLIST.length) return;
  $("alltitles").innerHTML = CARDLIST.map((c) => `<option value="${esc(c.title)}"></option>`).join("");
}

async function openPhotos(name) {
  if (PH && PH.name === name) return renderPhotos();
  PH = null; pIdx = 0; pSel = null; GED = null; pMsg("", "");
  $("pframe").innerHTML = `<div class="gone">Loading photos…</div>`; $("pstrip").innerHTML = ""; $("ppanel").innerHTML = ""; $("rmeta").textContent = "";
  const j = await api(`api/batches/${encodeURIComponent(name)}/photos`).catch((err) => ({ error: err.message }));
  if (j.error) { $("pframe").innerHTML = `<div class="gone">${esc(j.error)}</div>`; return; }
  PH = j;
  if (PH.reading && !GWATCH) { GWATCH = PH.reading; showReading(0); watchReading(name); }
  renderPhotos();
}
async function reloadPhotos() {   // after a change: the same photo and pocket, fresh from the server
  const j = await api(`api/batches/${encodeURIComponent(PH.name)}/photos`).catch(() => null);
  if (j) { PH = j; if (pIdx >= PH.photos.length) pIdx = 0; renderPhotos(); }
}

function pocketLabel(k) {
  if (k.title) {
    const p = printingOf(k.title, k.printing);
    return `<span class="lbl"><b>${esc(k.title)}</b><span>${p ? `${esc(p.pack)} · #${p.number}` : "Set not known"}</span></span>`;
  }
  if (k.state === "review") return `<span class="lbl"><b>${esc(guess(k) || "Not recognised")}?</b><span>To check</span></span>`;
  if (k.state === "fixed") return `<span class="lbl"><b>No card</b><span>Manually changed</span></span>`;
  return "";
}
function renderPhotos() {
  if (!PH) return;
  const photos = PH.photos, all = photos.flatMap((x) => x.pockets);
  const per = PH.pocket_cards || 1;   // counted pockets (a card voted or fixed in them), and the copies they hold:
  const counted = all.filter((k) => k.counted), cards = counted.reduce((n, k) => n + (k.cards || per), 0);   // each its own number, else the batch's
  const todo = all.filter(toCheck).length + Object.values(PH.corrections || {}).filter((c) => c.review).length;
  $("rmeta").innerHTML = (cards !== counted.length ? `${nOf(counted.length, "pocket")} on ${nPhotos(photos.length)} (${nCopies(cards)})`
    : `${nCopies(cards)} on ${nPhotos(photos.length)}`) + " · "
    + (todo ? `<button class="linkbtn" id="rtodo" aria-haspopup="dialog">${todo} to check ▾</button>` : "nothing to check");
  if (!photos.length) { $("pframe").innerHTML = `<div class="gone">No photos were processed in this batch.</div>`; $("ppanel").innerHTML = ""; return; }
  const ph = photos[pIdx];
  $("pstrip").innerHTML = photos.map((x, i) => {
    const n = x.pockets.filter(toCheck).length;
    return `<button class="pthumb${i === pIdx ? " on" : ""}" data-i="${i}" title="${esc(x.photo)}${n ? `: ${n} to check` : ""}">`
      + `${x.image ? `<img src="${photoUrl(x, 160)}" alt="" loading="lazy">` : `<img alt="">`}${n ? `<span class="n">${n}</span>` : ""}${esc(x.photo)}</button>`;
  }).join("");
  const editing = !!GED && GED.photo === ph.photo;
  if (GED && !editing) GED = null;
  const again = !!GWATCH && GWATCH.whole && GWATCH.photo === ph.photo;   // being read from the start: its old outlines don't fit
  const boxed = again ? [] : ph.pockets.filter((k) => k.box), loose = again ? [] : ph.pockets.filter((k) => !k.box);
  $("pframe").classList.toggle("gedit", editing); document.querySelector("#rphotos .pv").classList.toggle("gedit", editing);
  $("gbar").hidden = !editing; $("pdmain").hidden = editing;
  $("pdgrid").hidden = $("pdturn").hidden = !ph.image; $("gedit").disabled = !!GWATCH;
  $("pdturn").querySelectorAll("button").forEach((b) => { b.disabled = !!GWATCH; b.title = GWATCH ? "Wait for processing to finish" : ""; });
  $("gedit").title = GWATCH ? "Wait for processing to finish" : "Move the grid onto the cards in this photo";
  putHTML($("pframe"), (ph.image ? `<img id="pimg" src="${photoUrl(ph, 1200, editing ? GED.turn : 0)}" alt="${esc(ph.photo)}">`
      : `<div class="gone">This photo was deleted.<br>Recognised cards remain.</div>`)
    + (editing ? `<svg class="gsvg" id="gsvg" viewBox="0 0 1000 1000" preserveAspectRatio="none" aria-hidden="true"></svg>`
      + GED.pages.flatMap((pg, p) => pg.corners.map((_, c) => `<span class="gh" data-page="${p}" data-corner="${c}"></span>`)).join("") : "")
    + (editing ? [] : boxed).map((k) => { const [x1, y1, x2, y2] = k.box;
      return `<button class="pk ${k.state}${k.state !== "review" && toCheck(k) ? " flag" : ""}${pSel === k.pos ? " on" : ""}" data-pos="${esc(k.pos)}"
        data-style="left:${x1 * 100}%;top:${y1 * 100}%;width:${(x2 - x1) * 100}%;height:${(y2 - y1) * 100}%"
        title="${esc(posWords(k.pos))}${k.title ? ": " + esc(k.title) : ""}">${k.counted ? `<span class="ncopies${k.cards ? " own" : ""}">×${k.cards || per}</span>` : ""}${pocketLabel(k)}</button>`; }).join(""));
  $("punplaced").hidden = !loose.length;
  $("punplaced").innerHTML = loose.length ? `<h4>Not placed on the photo</h4><p class="hint">${loose.length === 1 ? "This card was" : "These cards were"} recognised on this photo, but not which pocket ${loose.length === 1 ? "it's" : "they're"} in. Click one to see what was recognised.</p>` + loose.map((k) =>
    `<button class="btn${pSel === k.pos ? " primary" : ""}" data-pos="${esc(k.pos)}">${esc(k.title || guess(k) || "Not recognised")}</button>`).join("") : "";
  $("pwhere").textContent = ph.photo; $("pcount").textContent = `Photo ${pIdx + 1} of ${photos.length}`;
  $("pprev").disabled = editing || pIdx === 0; $("pnext").disabled = editing || pIdx === photos.length - 1;
  if (editing) { drawGrid(); renderGbar(); }
  fitPhoto();
  const img = $("pimg"); if (img && !img.complete) img.onload = () => { if (pSel) { if (pDirty()) placePanel(); else renderPanel(); } };   // unsaved changes stay
  renderPanel();
}

/* The close-up: the full-size photo in a window that starts on the card (a little larger) and can be zoomed and moved.
   PZ: {photo, pos, w, z, cx, cy}: the window's width as a fraction of the photo at zoom 1, the zoom, and the point
   of the photo at the window's centre (fractions of its width and height). */
let PZ = null;
function cropHtml(ph, k) {
  const img = $("pimg"), RW = img && img.naturalWidth, RH = img && img.naturalHeight;   // the shown copy: for the shape
  if (!ph.image || !k.box || !RW) return "";
  const g = 0.08, [a, b, c, d] = k.box, w0 = c - a, h0 = d - b;
  const x1 = Math.max(0, a - g * w0), y1 = Math.max(0, b - g * h0), x2 = Math.min(1, c + g * w0), y2 = Math.min(1, d + g * h0);
  if (!PZ || PZ.photo !== ph.photo || PZ.pos !== k.pos)
    PZ = { photo: ph.photo, pos: k.pos, w: x2 - x1, z: 1, cx: (x1 + x2) / 2, cy: (y1 + y2) / 2, home: [(x1 + x2) / 2, (y1 + y2) / 2] };
  return `<div class="pcrop zoom" id="pzoom" data-style="aspect-ratio:${(x2 - x1) * RW} / ${(y2 - y1) * RH}" role="img" aria-label="Close-up of the card">
      <img src="${photoUrl(ph)}" alt="" draggable="false">
      <div class="zbtn"><button type="button" data-z="in" title="Zoom in">+</button><button type="button" data-z="out" title="Zoom out">−</button><button type="button" data-z="fit" title="Back to the whole card">Fit</button></div></div>
    <div class="zhint">Scroll or pinch to zoom, drag to move around. Double-click to zoom in.</div>`;
}
function applyZoom() {
  const box = $("pzoom"), img = box && box.querySelector("img");
  if (!img || !img.naturalWidth || !PZ) return;
  const NW = img.naturalWidth, NH = img.naturalHeight, s = box.clientWidth / (PZ.w * NW) * PZ.z;   // screen px per photo px
  img.style.transform = `translate(${box.clientWidth / 2 - PZ.cx * NW * s}px, ${box.clientHeight / 2 - PZ.cy * NH * s}px) scale(${s})`;
  img.style.visibility = "visible";
}
function zoomAt(z, px, py) {   // to zoom z, keeping the photo's point under (px, py) in the window where it is
  const box = $("pzoom"), img = box && box.querySelector("img"); if (!img || !img.naturalWidth) return;
  const NW = img.naturalWidth, NH = img.naturalHeight, Cw = box.clientWidth, Ch = box.clientHeight;
  if (px === undefined) { px = Cw / 2; py = Ch / 2; }
  z = Math.max(0.5, Math.min(12, z));
  const s = Cw / (PZ.w * NW) * PZ.z, s2 = Cw / (PZ.w * NW) * z;
  const ix = PZ.cx + (px - Cw / 2) / (NW * s), iy = PZ.cy + (py - Ch / 2) / (NH * s);
  PZ.z = z; PZ.cx = Math.max(0, Math.min(1, ix - (px - Cw / 2) / (NW * s2))); PZ.cy = Math.max(0, Math.min(1, iy - (py - Ch / 2) / (NH * s2)));
  applyZoom();
}
$("ppanel").addEventListener("wheel", (e) => {
  const box = e.target.closest("#pzoom"); if (!box) return;
  e.preventDefault();
  const r = box.getBoundingClientRect();
  zoomAt(PZ.z * Math.pow(1.0018, -e.deltaY * (e.deltaMode === 1 ? 16 : 1)), e.clientX - r.left, e.clientY - r.top);
}, { passive: false });
$("ppanel").addEventListener("dblclick", (e) => {
  const box = e.target.closest("#pzoom"); if (!box || e.target.closest(".zbtn")) return;
  const r = box.getBoundingClientRect(); zoomAt(PZ.z >= 8 ? 1 : PZ.z * 2, e.clientX - r.left, e.clientY - r.top);
});
let PDRAG = null;
$("ppanel").addEventListener("pointerdown", (e) => {
  const box = e.target.closest("#pzoom"); if (!box || e.target.closest(".zbtn") || e.button !== 0) return;
  PDRAG = { x: e.clientX, y: e.clientY, cx: PZ.cx, cy: PZ.cy }; box.setPointerCapture(e.pointerId); box.classList.add("drag");
});
$("ppanel").addEventListener("pointermove", (e) => {
  const box = $("pzoom"), img = box && box.querySelector("img"); if (!PDRAG || !img || !img.naturalWidth) return;
  const s = box.clientWidth / (PZ.w * img.naturalWidth) * PZ.z;
  PZ.cx = Math.max(0, Math.min(1, PDRAG.cx - (e.clientX - PDRAG.x) / (img.naturalWidth * s)));
  PZ.cy = Math.max(0, Math.min(1, PDRAG.cy - (e.clientY - PDRAG.y) / (img.naturalHeight * s)));
  applyZoom();
});
for (const ev of ["pointerup", "pointercancel"]) $("ppanel").addEventListener(ev, () => { PDRAG = null; const b = $("pzoom"); if (b) b.classList.remove("drag"); });
function printingOptions(title, chosen) {
  const list = (PH.printings || {})[title] || [];
  return `<option value="">${title ? (list.length ? "Not known" : "Looking up the sets…") : "No card"}</option>` + list.map((p) =>
    `<option value="${p.code}"${p.code === chosen ? " selected" : ""}>${esc(p.pack)} · #${p.number} · ${p.year}</option>`).join("");
}
let pTodo = false, PF = null;   // the to-check list is open (in the same pop-over); the pocket form as saved
function pformNow() {   // the pocket form as it is: Card, Set, Note and the cards chosen (null: the batch's)
  const on = $("pp-cards") && $("pp-cards").querySelector(".on");
  return { title: $("pp-title").value.trim(), printing: $("pp-print").value, note: $("pp-note").value.trim(), cards: on ? +on.dataset.pcards || null : null };
}
const pChanged = (keys) => !!PF && !!$("pp-title") && !$("ppanel").hidden && keys.some((x) => pformNow()[x] !== PF[x]);
const pDirty = () => pChanged(["title", "printing", "note", "cards"]);
function pformState() {   // after a change in the form: Save, Discard & close and the message follow what differs from what's saved
  const d = pDirty();
  $("pp-save").disabled = !d && !PF.confirm; $("pp-discard").hidden = !d;
  $("pp-msg").className = "msgline"; $("pp-msg").textContent = d ? "Unsaved changes" : "";
}
function pHold() {   // unsaved changes in the pocket form: stay on it, and say how to go on
  if (!pDirty()) return false;
  $("pp-msg").className = "msgline err"; $("pp-msg").textContent = "Unsaved changes: Save, or Discard & close.";
  return true;
}
function renderPanel() {
  const ph = PH.photos[pIdx], k = pSel && ph.pockets.find((x) => x.pos === pSel);
  if (!k) { if (pTodo) return renderTodo(); $("ppanel").hidden = true; return; }
  pTodo = false; PF = null; $("ppanel").classList.remove("todo");
  const flag = k.flag && k.flag !== SETTLED;
  const state = k.state === "review" ? ["review", "Unsure which card this is, so not counted yet. Check the name, then press Confirm."]
    : pickSet(k) ? ["flag", "Counted. Set not recognised: pick it below."]
    : k.state === "fixed" ? ["fixed", k.title ? "Manually changed. Counted as shown." : "Manually changed: no card here."]
    : k.state === "empty" ? ["empty", "An empty sleeve. If there's a card here, type its name and press Save."]
    : flag ? ["flag", `${flagWords(k.flag, k)} Counted as shown until you change it.`]
    : ["voted", k.flag === SETTLED ? `${flagWords(SETTLED)} Counted.` : "Recognised and counted."];
  const title = k.title || (k.state === "review" ? guess(k) : "");
  const fix = title && (PH.corrections || {})[title];
  const crop = cropHtml(ph, k);
  const other = flag && cropTitle(k) && cropTitle(k) !== k.title ? cropTitle(k) : "";   // a dispute: one click to take the close-up's card
  const where = posWords(k.pos);
  putHTML($("ppanel"), `<button class="x" data-pp="close" aria-label="Close">×</button>
    <div class="pgrid">
    <div>${crop || `<div class="pcrop none">No close-up:<br>the photo isn't here</div>`}</div>
    <div>
    <h3>${esc(where[0].toUpperCase() + where.slice(1))}</h3>
    <div class="sub">${esc(ph.photo)}<button class="linkbtn" data-pp="todo">All to check</button></div>
    <div class="pstate ${state[0]}">${esc(state[1])}${other ? `<div class="usecrop"><button class="btn" data-pp="usecrop" data-title="${esc(other)}">Change to ${esc(other)}</button></div>` : ""}</div>
    ${fix ? `<p class="hint fixnote">You've also changed the count of ${esc(title)} by ${fix.change > 0 ? "+" : ""}${fix.change} on the Cards tab. That's added on top of the photos.</p>` : ""}
    <div class="pform">
      <label for="pp-title">Card</label><input id="pp-title" list="alltitles" value="${esc(title)}" placeholder="No card: an empty sleeve" autocomplete="off">
      <label for="pp-print">Set</label><select id="pp-print">${printingOptions(title, k.title === title ? k.printing : "")}</select>
      <label for="pp-note">Note (optional)</label><input id="pp-note" maxlength="200" value="${esc(k.note || "")}" placeholder="e.g. two copies in this sleeve">
      ${k.counted ? `${tipLabel("pp", "cards", "Copies in this pocket", "About copies in this pocket")}<span class="seg" id="pp-cards">${[null, 1, 2, 3, 4].map((n) =>
        `<button type="button" data-pcards="${n || ""}"${(k.cards || null) === n ? ' class="on"' : ""}>${n || `Batch (${PH.pocket_cards || 1})`}</button>`).join("")}</span>
      ${tipBox("pp", "cards", "How many copies this pocket holds. Batch uses the number set for the whole batch.")}` : ""}
    </div>
    <div class="pact"><button class="btn" data-pp="empty">No card here</button>${k.state === "fixed" ? `<button class="btn" data-pp="revert" title="Go back to what was recognised">Undo my change</button>` : ""}
      <span class="grow"></span><button class="btn" data-pp="discard" id="pp-discard" hidden>Discard &amp; close</button><button class="btn primary" data-pp="save" id="pp-save"${needsCheck(k) ? "" : " disabled"}>${k.state === "review" ? "Confirm" : "Save"}</button></div>
    <div class="msgline" id="pp-msg"></div>
    </div></div>
    <details class="readsbox"${k.state === "voted" && !flag ? "" : " open"}><summary>Recognised</summary><ul class="preads">${(k.reads || []).map((r) =>
      `<li><span class="who">${{ low: "Whole photo, 1st", medium: "Whole photo, 2nd", xhigh: "Whole photo, 3rd", crop: "Close-up" }[r.run] || esc(r.run)}</span>
        “${esc(r.read || "nothing")}”${r.title ? ` → ${esc(r.title)}` : r.read ? " → not recognised as a card" : ""}</li>`).join("") || "<li>Nothing recognised.</li>"}</ul></details>`);
  const zoomed = document.querySelector("#pzoom img"); if (zoomed) zoomed.onload = () => applyZoom();
  $("ppanel").hidden = false; placePanel();
  PF = { ...pformNow(), confirm: needsCheck(k) };   // to check: Confirm (or Save) accepts it as shown, with nothing changed
  if (title && !(PH.printings || {})[title]) lookUpPrintings(title);
}
function placePanel() {   // beside the photo, level with the card (the to-check list: under its button), inside the window
  const pop = $("ppanel"); if (pop.hidden) return;
  const m = 12, W = pop.offsetWidth, H = pop.offsetHeight, frame = $("pframe").getBoundingClientRect();
  const sel = pSel && [...document.querySelectorAll("#pframe [data-pos], #punplaced [data-pos]")].find((el) => el.dataset.pos === pSel);
  const a = pTodo ? ($("rtodo") || $("rmeta")).getBoundingClientRect() : (sel || $("pframe")).getBoundingClientRect();
  let left, top;
  if (pTodo) { left = a.left; top = a.bottom + 6; }
  else {
    left = frame.right + m + W <= innerWidth - m ? frame.right + m        // the photo stays in view
      : frame.left - m - W >= m ? frame.left - m - W
      : a.right + m + W <= innerWidth - m ? a.right + m : a.left - m - W;  // no room beside it: beside the card
    top = a.top;
  }
  pop.style.left = Math.max(m, Math.min(left, innerWidth - W - m)) + "px";
  pop.style.top = Math.max(m, Math.min(top, innerHeight - H - m)) + "px";
}
addEventListener("resize", placePanel);
addEventListener("scroll", placePanel, { passive: true });
async function lookUpPrintings(title) {
  const j = await api(`api/printings?title=${encodeURIComponent(title)}`);
  PH.printings[title] = j.printings || [];
  const box = $("pp-title");
  if (box && box.value.trim() === title) {
    const k = pSel && PH.photos[pIdx].pockets.find((x) => x.pos === pSel), saved = k && k.title === title ? k.printing : "";
    $("pp-print").innerHTML = printingOptions(title, saved || (j.printings.length === 1 ? j.printings[0].code : ""));
    if (PF && PF.title === title && PF.printing === "") PF.printing = $("pp-print").value;   // the list came in: not a change of yours
  }
}
function renderTodo() {   // the header's "N to check": what this batch still needs looking at
  $("ppanel").classList.add("todo");
  const items = PH.photos.flatMap((x, i) => x.pockets.filter(toCheck).map((k) => ({ i, photo: x.photo, k })));
  const rechecks = Object.entries(PH.corrections || {}).filter(([, c]) => c.review);
  $("ppanel").innerHTML = `<button class="x" data-pp="close" aria-label="Close">×</button><h3>To check</h3><div class="sub">Click one to go to it. Click any card on the photo to see what was recognised, or to change it.</div>`
    + (items.length ? `<div class="ptodo">${items.map(({ i, photo, k }) => `<button class="item" data-goto="${i}" data-pos="${esc(k.pos)}">
        ${pickSet(k) ? `<b>${esc(k.title)}: pick its set</b><span>${esc(photo)} · ${esc(posWords(k.pos))}</span>`
          : `<b>${esc(k.title || guess(k) || "Not recognised")}${k.state === "review" ? "?" : ""}</b>
        <span>${esc(photo)} · ${esc(posWords(k.pos))} · ${todoReason(k)}</span>`}</button>`).join("")}</div>` : "")
    // each change's own note says why it's marked: the batch read again, or its cards per pocket changed (or both)
    + (rechecks.length ? `<h3 class="later">Your earlier changes</h3><div class="ptodo">${rechecks.map(([t, c]) => `<div class="precheck"><b>${esc(t)}</b>
        <p>${esc(c.review)}</p>
        <div class="pact"><button class="btn" data-keep="${esc(t)}">Keep my change</button><button class="btn" data-undo="${esc(t)}">Undo it</button></div></div>`).join("")}</div>` : "")
    + (items.length || rechecks.length ? "" : `<p class="hint">Nothing to check in this batch.</p>`);
  $("ppanel").hidden = false; placePanel();
}

async function savePocket(body) {
  const ph = PH.photos[pIdx], btns = $("ppanel").querySelectorAll("button, input, select");
  btns.forEach((x) => { x.disabled = true; }); $("pp-msg").className = "msgline"; $("pp-msg").textContent = "Saving…";
  const j = await api(`api/batches/${encodeURIComponent(PH.name)}/pockets`, { photo: ph.photo, pos: pSel, ...body })
    .catch((err) => ({ error: err.message }));
  btns.forEach((x) => { x.disabled = false; });
  if (j.error) {   // the form keeps what's unsaved, and Save follows it again
    if (PF) $("pp-save").disabled = !pDirty() && !PF.confirm;
    $("pp-msg").className = "msgline err"; $("pp-msg").textContent = j.error; return;
  }
  ph.pockets[ph.pockets.findIndex((x) => x.pos === j.pocket.pos)] = j.pocket;
  PH.corrections = j.corrections || PH.corrections;   // a pocket's cards changed: a correction may be marked to check
  if (j.state) {   // the counts changed: the collection and decks were rebuilt
    const keep = { ...draft }, skeep = keepSingles(); load(j.state); Object.assign(draft, keep); putSingles(skeep); render(); renderSingles(); dirty();
  }
  if (BATCH && BATCH.name === PH.name && !bchanges().length) BATCH = null;   // the Cards tab reads its counts again
  loadBatches();
  renderPhotos();
  $("pp-msg").className = "msgline ok"; $("pp-msg").textContent = j.rebuilt ? "Saved. The batch's counts and your decks are updated." : "Saved.";
}
async function recheck(title, keep) {   // an earlier change on the Cards tab: keep it as it is, or undo it
  const j = await api(`api/batches/${encodeURIComponent(PH.name)}/corrections`,
    keep ? { keep: [title] } : { changes: { [title]: 0 }, note: "undone after the batch was processed again" }).catch((err) => ({ error: err.message }));
  if (j.error) { alertPanel(j.error); return; }
  if (!keep && j.state) { const k = { ...draft }, s = keepSingles(); load(j.state); Object.assign(draft, k); putSingles(s); render(); renderSingles(); dirty(); }
  if (BATCH && BATCH.name === PH.name && !bchanges().length) BATCH = null;
  loadBatches(); reloadPhotos();
}
function alertPanel(text) { $("ppanel").insertAdjacentHTML("afterbegin", `<p class="msgline err lead">${esc(text)}</p>`); }

function choose(i, pos) { if ((i !== pIdx || pos !== pSel) && pHold()) return; pIdx = i; pSel = pos; if (pos) pTodo = false; renderPhotos(); }
function closePanel() { pTodo = false; choose(pIdx, null); }
$("rmeta").addEventListener("click", (e) => { if (!e.target.closest("#rtodo") || pHold()) return; pTodo = !pTodo || !!pSel; pSel = null; renderPhotos(); });
document.addEventListener("mousedown", (e) => {   // a click away from the pop-over closes it (cards, photos and the list open their own)
  if ($("ppanel").hidden || e.target.closest("#ppanel, #pframe [data-pos], #punplaced [data-pos], #rtodo, #pstrip, #pdrawer")) return;
  if (!e.target.closest("#rphotos, #view-batch")) return;
  closePanel();
});
$("pstrip").addEventListener("click", (e) => { const b = e.target.closest("[data-i]"); if (b) choose(+b.dataset.i, null); });
$("pframe").addEventListener("click", (e) => { const b = e.target.closest("[data-pos]"); if (b) choose(pIdx, b.dataset.pos === pSel ? null : b.dataset.pos); });
$("punplaced").addEventListener("click", (e) => { const b = e.target.closest("[data-pos]"); if (b) choose(pIdx, b.dataset.pos); });
$("pprev").onclick = () => choose(Math.max(0, pIdx - 1), null);
$("pnext").onclick = () => choose(Math.min(PH.photos.length - 1, pIdx + 1), null);
$("ppanel").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.goto) return choose(+b.dataset.goto, b.dataset.pos);
  if (b.dataset.keep) return recheck(b.dataset.keep, true);
  if (b.dataset.undo) return recheck(b.dataset.undo, false);
  const act = b.dataset.pp;
  if (b.dataset.z) {   // + / − / Fit (the form keeps what's typed in it)
    if (b.dataset.z === "fit") { PZ.z = 1; [PZ.cx, PZ.cy] = PZ.home; return applyZoom(); }
    return zoomAt(PZ.z * (b.dataset.z === "in" ? 1.6 : 1 / 1.6));
  }
  if (act === "close") return closePanel();
  if (act === "todo") { if (pHold()) return; pTodo = true; return choose(pIdx, null); }
  if (act === "usecrop") {   // fill in the close-up's card; Save keeps it
    $("pp-title").value = b.dataset.title; $("pp-title").dispatchEvent(new Event("input", { bubbles: true }));
    $("pp-msg").textContent = "Unsaved changes: press Save to keep it."; return;
  }
  if (b.dataset.pcards !== undefined) {   // cards in this pocket: part of the form, sent by Save
    $("pp-cards").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); return pformState();
  }
  if (act === "discard") { PF = null; return closePanel(); }
  if (act === "revert") return savePocket({ revert: true });
  if (act === "empty") return savePocket({ title: "", printing: "", note: $("pp-note").value });
  if (act === "save") {
    const title = $("pp-title").value.trim();
    if (title && CARDLIST && CARDLIST.length && !CARD_BY[title]) { $("pp-msg").className = "msgline err"; $("pp-msg").textContent = `There's no card called “${title}”. Pick one from the list as you type.`; return; }
    // cards changed alone: only they go, so the pocket's card stays the reading's (not a hand fix); a pocket to check
    // is confirmed as shown too. An emptied pocket has no cards to send.
    const cards = pformNow().cards, newCards = pChanged(["cards"]) && !!title;
    if (newCards && !PF.confirm && !pChanged(["title", "printing", "note"])) return savePocket({ cards });
    return savePocket({ title, printing: $("pp-print").value, note: $("pp-note").value, ...(newCards ? { cards } : {}) });
  }
});
$("ppanel").addEventListener("change", (e) => { if (e.target.id === "pp-print") pformState(); });
$("ppanel").addEventListener("input", (e) => {   // a different card typed: its printings; then what's unsaved
  if (!["pp-title", "pp-note"].includes(e.target.id)) return;
  const t = e.target.value.trim();
  if (e.target.id === "pp-title" && CARD_BY[t]) {
    $("pp-print").innerHTML = printingOptions(t, "");
    if (!(PH.printings || {})[t]) lookUpPrintings(t);
    else if (PH.printings[t].length === 1) $("pp-print").value = PH.printings[t][0].code;
  }
  pformState();
});
document.addEventListener("keydown", (e) => {   // arrows: the next pocket; Page Up / Page Down: the next photo; Esc: back to the list
  if (view() !== "batch" || rtab() !== "photos" || !PH || !PH.photos.length || document.querySelector("dialog[open]")) return;
  if (GED) { if (e.key === "Escape") { e.preventDefault(); GED = null; renderPhotos(); } return; }
  if (e.key === "Escape" && !$("ppanel").hidden) { e.preventDefault(); return closePanel(); }
  if (e.target.closest && e.target.closest("input, select, textarea")) return;
  const ph = PH.photos[pIdx], ks = ph.pockets.filter((k) => k.box);
  if (e.key === "PageDown" || e.key === "PageUp") { e.preventDefault(); return choose(Math.max(0, Math.min(PH.photos.length - 1, pIdx + (e.key === "PageDown" ? 1 : -1))), null); }
  if (!e.key.startsWith("Arrow") || !ks.length) return;
  e.preventDefault();
  const cur = ks.find((k) => k.pos === pSel), at = (k) => { const m = POSRE.exec(k.pos) || []; return { side: m[1] || "", r: +m[2], c: +m[3] }; };
  if (!cur) return choose(pIdx, ks[0].pos);
  const p = at(cur), d = { ArrowLeft: [0, -1], ArrowRight: [0, 1], ArrowUp: [-1, 0], ArrowDown: [1, 0] }[e.key];
  const next = ks.find((k) => { const q = at(k); return q.side === p.side && q.r === p.r + d[0] && q.c === p.c + d[1]; })
    || (d[1] ? ks[Math.max(0, Math.min(ks.length - 1, ks.indexOf(cur) + d[1]))] : null);
  if (next) choose(pIdx, next.pos);
});

/* ---------- the grid editor: where a photo's pockets are, drawn by hand ----------
   GED: {photo, hand (a grid drawn before), turn (degrees clockwise, shown but not saved yet), touched (the grid moved),
   pages: [{corners: [[x, y] top left, top right, bottom right, bottom left], rows, cols}]}, corners as fractions of the
   photo as shown, turned (they may go past its edge, for a row it cuts off). */
let GED = null, GDRAG = null, GWATCH = null;   // the grid being edited; a drag under way; the photo being read again: {photo, whole}
const gcopy = (pages) => JSON.parse(JSON.stringify(pages));
function pageMap(corners) {   // pockets.py page_map: a page's point at u across and v down (0 to 1), in perspective,
  // so the rows and columns further from the camera come out narrower; split evenly if the corners aren't convex
  const [[x0, y0], [x1, y1], [x2, y2], [x3, y3]] = corners;
  const turn = (p, q, r) => (q[0] - p[0]) * (r[1] - q[1]) - (q[1] - p[1]) * (r[0] - q[0]);
  const turns = corners.map((p, i) => turn(p, corners[(i + 1) % 4], corners[(i + 2) % 4]));
  if (turns.every((t) => t > 0) || turns.every((t) => t < 0)) {
    const dx1 = x1 - x2, dx2 = x3 - x2, dx3 = x0 - x1 + x2 - x3, dy1 = y1 - y2, dy2 = y3 - y2, dy3 = y0 - y1 + y2 - y3;
    const den = dx1 * dy2 - dx2 * dy1, g = (dx3 * dy2 - dx2 * dy3) / den, h = (dx1 * dy3 - dx3 * dy1) / den;
    const a = x1 - x0 + g * x1, b = x3 - x0 + h * x3, d = y1 - y0 + g * y1, e = y3 - y0 + h * y3;
    return (u, v) => { const w = g * u + h * v + 1; return [(a * u + b * v + x0) / w, (d * u + e * v + y0) / w]; };
  }
  return (u, v) => {
    const tx = x0 + (x1 - x0) * u, ty = y0 + (y1 - y0) * u, bx = x3 + (x2 - x3) * u, by = y3 + (y2 - y3) * u;
    return [tx + (bx - tx) * v, ty + (by - ty) * v];
  };
}
const gridAt = (pg, u, v) => pageMap(pg.corners)(u, v);   // a point of a page, u across and v down (0 to 1)
function fitPhoto() {   // the photo, the strip and the panel as tall as the window below the tabs: no scrolling
  const box = $("rphotos"); if (box.hidden) return;
  box.style.setProperty("--fit", `${Math.max(360, Math.floor(innerHeight - (box.getBoundingClientRect().top + scrollY) - 16))}px`);
}
addEventListener("resize", fitPhoto);
function startGrid() {
  const ph = PH.photos[pIdx];
  if (!ph.image || GWATCH || pHold()) return;
  const g = ph.grid || { pages: [{ corners: [[0, 0], [1, 0], [1, 1], [0, 1]], rows: 3, cols: 3 }] };
  GED = { photo: ph.photo, hand: !!ph.frame, turn: 0, touched: false, pages: gcopy(g.pages).sort((p, q) => p.corners[0][0] - q.corners[0][0]) };
  pSel = null; pTodo = false; $("gmsg").textContent = ""; renderPhotos();
}
function drawGrid() {
  const P = ([x, y]) => `${(x * 1000).toFixed(1)},${(y * 1000).toFixed(1)}`;
  const line = (a, b) => `<line x1="${(a[0] * 1000).toFixed(1)}" y1="${(a[1] * 1000).toFixed(1)}" x2="${(b[0] * 1000).toFixed(1)}" y2="${(b[1] * 1000).toFixed(1)}"></line>`;
  $("gsvg").innerHTML = GED.pages.map((pg, p) => {
    let s = `<polygon class="gpage" data-page="${p}" points="${pg.corners.map(P).join(" ")}"></polygon>`;
    for (let j = 1; j < pg.cols; j++) s += line(gridAt(pg, j / pg.cols, 0), gridAt(pg, j / pg.cols, 1));
    for (let i = 1; i < pg.rows; i++) s += line(gridAt(pg, 0, i / pg.rows), gridAt(pg, 1, i / pg.rows));
    return s;
  }).join("");
  document.querySelectorAll("#pframe .gh").forEach((h) => {
    const [x, y] = GED.pages[+h.dataset.page].corners[+h.dataset.corner];
    h.style.left = `${x * 100}%`; h.style.top = `${y * 100}%`;
  });
}
function turnGrid(deg) {   // the photo shown turned deg clockwise, and its grid with it
  for (let k = 0; k < deg / 90; k++) GED.pages = GED.pages.map((pg) => {
    const [a, b, c, d] = pg.corners.map(([x, y]) => [1 - y, x]);   // a quarter turn: the left edge goes to the top
    return { corners: [d, a, b, c], rows: pg.cols, cols: pg.rows };
  }).sort((p, q) => p.corners[0][0] - q.corners[0][0]);
  GED.turn = (GED.turn + deg) % 360; renderPhotos();
}
$("pdrawer").addEventListener("click", (e) => {   // Turn left / Turn right, in the editor or opening it
  const b = e.target.closest("[data-turn]"); if (!b) return;
  if (!GED) startGrid();
  if (GED) turnGrid(+b.dataset.turn);
});
function renderGbar() {
  const two = GED.pages.length === 2, turned = !!GED.turn;
  $("gread").textContent = turned ? "Save and process this photo again" : "Save and process these cards again";
  $("greadhint").textContent = turned ? "Processes the photo again, then each card: about 2 minutes."
    + (GED.touched || GED.hand ? "" : " Leave the grid as it is and processing finds the pockets again.") : "Processes each card in the grid: about 10 seconds a card.";
  $("gsave").hidden = turned; $("gacts").classList.toggle("one", turned);   // a turned photo has to be read again
  $("gpages").querySelectorAll("button").forEach((b) => b.classList.toggle("on", +b.dataset.pages === GED.pages.length));
  const sel = (p, k) => `<select data-page="${p}" data-k="${k}">${[1, 2, 3].map((n) => `<option${GED.pages[p][k] === n ? " selected" : ""}>${n}</option>`).join("")}</select>`;
  $("gsize").innerHTML = GED.pages.map((pg, p) => `<div class="gpg">${two ? `<b>${p ? "Right page" : "Left page"}</b>` : ""}`
    + `<label>Rows${sel(p, "rows")}</label><label>Columns${sel(p, "cols")}</label></div>`).join("");
  $("gauto").hidden = !GED.hand || turned;
}
$("gedit").onclick = startGrid;
$("gcancel").onclick = () => { GED = null; renderPhotos(); };
$("gpages").addEventListener("click", (e) => {
  const b = e.target.closest("[data-pages]"); if (!b || +b.dataset.pages === GED.pages.length) return;
  if (GED.pages.length === 1) {   // split the page down the middle
    const pg = GED.pages[0], [a, , , d] = pg.corners, mt = gridAt(pg, 0.5, 0), mb = gridAt(pg, 0.5, 1);
    GED.pages = [{ corners: [a, mt, mb, d], rows: pg.rows, cols: 3 }, { corners: [mt, pg.corners[1], pg.corners[2], mb], rows: pg.rows, cols: 3 }];
  } else {   // one page round both
    const [l, r] = GED.pages;
    GED.pages = [{ corners: [l.corners[0], r.corners[1], r.corners[2], l.corners[3]], rows: Math.max(l.rows, r.rows), cols: Math.min(3, l.cols + r.cols) }];
  }
  GED.touched = true; renderPhotos();
});
$("gsize").addEventListener("change", (e) => {
  const s = e.target.closest("select"); if (!s) return;
  GED.pages[+s.dataset.page][s.dataset.k] = +s.value; GED.touched = true; drawGrid(); renderGbar();
});
$("pframe").addEventListener("pointerdown", (e) => {   // a corner, or a whole page by its middle
  if (!GED || e.button !== 0) return;
  const h = e.target.closest(".gh"), pg = e.target.closest(".gpage");
  if (!h && !pg) return;
  e.preventDefault();
  const r = $("pimg").getBoundingClientRect();
  GDRAG = { page: +(h || pg).dataset.page, corner: h ? +h.dataset.corner : -1, x: e.clientX, y: e.clientY, w: r.width, h: r.height,
    start: gcopy(GED.pages), el: h };
  if (h) h.classList.add("drag");
  $("pframe").setPointerCapture(e.pointerId);
});
$("pframe").addEventListener("pointermove", (e) => {
  if (!GDRAG) return;
  const was = GDRAG.start[GDRAG.page].corners, now = GED.pages[GDRAG.page].corners, moving = was.filter((_, c) => GDRAG.corner < 0 || GDRAG.corner === c);
  const limit = (d, i) => Math.max(-0.5 - Math.min(...moving.map((q) => q[i])), Math.min(1.5 - Math.max(...moving.map((q) => q[i])), d));  // half a photo past its edge at most, the page keeping its shape
  const dx = limit((e.clientX - GDRAG.x) / GDRAG.w, 0), dy = limit((e.clientY - GDRAG.y) / GDRAG.h, 1);
  for (let c = 0; c < 4; c++) if (GDRAG.corner < 0 || GDRAG.corner === c) now[c] = [was[c][0] + dx, was[c][1] + dy];
  GED.touched = true; drawGrid();
});
for (const ev of ["pointerup", "pointercancel"]) $("pframe").addEventListener(ev, () => {
  if (!GDRAG) return;
  if (GDRAG.el) GDRAG.el.classList.remove("drag");
  GDRAG = null; renderGbar();
});

async function saveGrid(read, automatic) {
  const name = PH.name, photo = GED.photo, btns = $("gbar").querySelectorAll("button, select");
  btns.forEach((x) => { x.disabled = true; }); $("gmsg").className = "msgline"; $("gmsg").textContent = "Saving…";
  const turn = GED.turn, keep = !turn || GED.touched || GED.hand;   // turned: a grid nobody drew is left to the new reads
  const body = { photo, turn, read: read || !!turn, frame: automatic || !keep ? null
    : { pages: GED.pages.map((pg) => ({ corners: pg.corners.map(([x, y]) => [+x.toFixed(4), +y.toFixed(4)]), rows: pg.rows, cols: pg.cols })) } };
  const j = await api(`api/batches/${encodeURIComponent(name)}/grid`, body).catch((err) => ({ error: err.message }));
  btns.forEach((x) => { x.disabled = false; });
  if (j.error) { $("gmsg").className = "msgline err"; $("gmsg").textContent = j.error; return; }
  if (j.state) { const k = { ...draft }, s = keepSingles(); load(j.state); Object.assign(draft, k); putSingles(s); render(); renderSingles(); dirty(); }
  if (BATCH && BATCH.name === name && !bchanges().length) BATCH = null;
  GED = null;
  if (body.read) { GWATCH = { photo, whole: !!turn }; showReading(0); }
  else pMsg("ok", automatic ? `${photo} is back on its automatic grid.` : `Saved. The cards on ${photo} are placed on the new grid.`);
  await reloadPhotos(); loadBatches();
  if (body.read) watchReading(name);
}
$("gsave").onclick = () => saveGrid(false, false);
$("gread").onclick = () => saveGrid(true, false);
$("gauto").onclick = () => saveGrid(false, true);
function pMsg(kind, text) { $("pmsg").hidden = !text; $("pmsg").className = `msgline${kind ? " " + kind : ""}`; $("pmsg").textContent = text || ""; }
function showReading(secs) {
  const { photo, whole } = GWATCH, t = secs ? ` ${secs} s` : "";
  pMsg("", whole ? `Processing ${photo} again from the start…${t}. This takes about 2 minutes.` : `Processing the cards on ${photo}…${t}`);
}
async function watchReading(name) {   // a photo read again: wait, then show what changed
  const { photo, whole } = GWATCH, t0 = Date.now(), here = () => PH && PH.name === name;
  let s = { running: true };
  while (s.running) {
    await new Promise((ok) => setTimeout(ok, 3000));
    try { s = await api(`api/batches/${encodeURIComponent(name)}/status`); } catch { continue; }
    if (s.running && here()) showReading(Math.round((Date.now() - t0) / 1000));
  }
  GWATCH = null;
  const last = (s.log || []).filter((l) => l.trim()).pop() || "";
  if (s.exit) { if (here()) pMsg("err", `${whole ? `Processing ${photo} again` : `Processing the cards on ${photo}`} stopped: ${last}`); }
  else {
    const st = await api("api/state"), k = { ...draft }, sd = keepSingles();
    load(st); Object.assign(draft, k); putSingles(sd); render(); renderSingles(); dirty();
    if (BATCH && BATCH.name === name && !bchanges().length) BATCH = null;
    if (here()) pMsg("ok", `${whole ? `${photo} was processed again` : `The cards on ${photo} were processed again`}. The batch's counts and your decks are updated.`);
  }
  loadBatches();
  if (PH && PH.name === name) await reloadPhotos();
}

/* ---------- batch corrections ---------- */
let BATCH = null, bdraft = {}, bsaved = {};   // title -> net pocket change in this batch
const bchanges = () => BATCH ? [...new Set([...Object.keys(bdraft), ...Object.keys(bsaved)])].filter((t) => (bdraft[t] || 0) !== (bsaved[t] || 0)) : [];

function setBatch(j) {
  BATCH = { name: j.name, cards: j.cards, by: Object.fromEntries(j.cards.map((c) => [c.title, c])) };
  bsaved = Object.fromEntries(j.cards.filter((c) => c.change).map((c) => [c.title, c.change]));
  bdraft = { ...bsaved };
}
async function openBatch(name) {
  if (BATCH && BATCH.name === name) return renderBatch();   // keep unsaved changes
  BATCH = null; bdirty(); $("bnote").value = "";
  $("bcards").innerHTML = `<h2>Cards in this batch</h2><div class="pack"><span class="ev">Loading…</span></div>`;
  const j = await api(`api/batches/${encodeURIComponent(name)}/cards`).catch((err) => ({ error: err.message }));
  if (j.error) { $("bcards").innerHTML = `<h2>Cards in this batch</h2><div class="pack"><span class="ev">${esc(j.error)}</span></div>`; return; }
  setBatch(j); renderBatch();
}
function batchRow(t) {
  const c = BATCH.by[t] || { read: 0, notes: [], check: "", ...(CARD_BY[t] || {}) };
  const n = bdraft[t] || 0, now = c.read + n;
  const info = [c.side, c.type, c.read ? `recognised on the photos: ${c.read}` : "not found in the photos", ...(c.notes || []), c.check && "check: " + c.check];
  return `<div class="pack${n ? " owned" : ""}${n !== (bsaved[t] || 0) ? " changed" : ""}" data-t="${esc(t)}">
    <span><span class="dotf" data-f="${esc(c.faction)}"></span><span class="name">${esc(t)}</span>
      <span class="ev">${esc(info.filter(Boolean).join(" · "))}</span></span>
    <span class="own">${n ? (n > 0 ? "+" + n : n) : ""}</span>
    <span class="step"><button data-d="-1" ${now <= 0 ? "disabled" : ""} aria-label="one fewer">−</button>
      <b class="${n ? "fixd" : ""}" title="copies in this batch">${now}</b><button data-d="1" ${n >= 99 ? "disabled" : ""} aria-label="one more">+</button></span></div>`;
}
function renderBatch() {
  if (!BATCH) return;
  const q = $("bq").value.trim().toLowerCase(), only = $("bfixed").checked;
  const mine = [...new Set([...BATCH.cards.map((c) => c.title), ...Object.keys(bdraft).filter((t) => bdraft[t])])].sort();
  const shown = mine.filter((t) => (!q || t.toLowerCase().includes(q)) && (!only || bdraft[t] || bsaved[t]));
  const pockets = mine.reduce((a, t) => a + ((BATCH.by[t] || { read: 0 }).read + (bdraft[t] || 0)), 0);
  const fixed = mine.filter((t) => bdraft[t]).length;
  $("bcards").innerHTML = `<h2>Cards in this batch <span class="n">${nCards(mine.length)} · ${nCopies(pockets)}${fixed ? ` · ${fixed} manually changed` : ""}</span></h2>` +
    (shown.length ? shown.map(batchRow).join("") : `<div class="pack"><span class="ev">${q || only ? "Nothing in this batch matches." : "No cards recognised."}</span></div>`);
  const other = q && CARDLIST && CARDLIST.length
    ? CARDLIST.filter((c) => !mine.includes(c.title) && c.title.toLowerCase().includes(q))
      .sort((a, b) => (b.title.toLowerCase().startsWith(q) - a.title.toLowerCase().startsWith(q)) || a.title.localeCompare(b.title)) : [];
  $("bother").hidden = !q;
  if (q) $("bother").innerHTML = `<h2>Not in this batch <span class="n">${other.length > 20 ? `first 20 of ${other.length}` : other.length}</span></h2>` +
    (other.length ? other.slice(0, 20).map((c) => batchRow(c.title)).join("") : `<div class="pack"><span class="ev">No other card matches “${esc(q)}”.</span></div>`);
}
function bdirty(msg, cls) {
  const n = bchanges().length;
  $("bsave").disabled = $("bdiscard").disabled = !n;
  $("bmsg").className = "msg" + (cls ? " " + cls : "");
  $("bmsg").textContent = msg || (n ? `${n} card${n > 1 ? "s" : ""} changed` : "No unsaved changes.");
}
$("bq").oninput = $("bfixed").onchange = renderBatch;
$("view-batch").addEventListener("click", (e) => {
  const b = e.target.closest(".step button"); if (!b || !BATCH) return;
  const t = b.closest(".pack").dataset.t, read = (BATCH.by[t] || { read: 0 }).read;
  bdraft[t] = Math.max(-read, Math.min(99, (bdraft[t] || 0) + +b.dataset.d));
  renderBatch(); bdirty();
});
$("bdiscard").onclick = () => { bdraft = { ...bsaved }; renderBatch(); bdirty(); };
$("bsave").onclick = async () => {
  $("bsave").disabled = $("bdiscard").disabled = true;
  bdirty("Saving and rebuilding the deck list…");
  const changes = Object.fromEntries(bchanges().map((t) => [t, bdraft[t] || 0]));
  try {
    const j = await api(`api/batches/${encodeURIComponent(BATCH.name)}/corrections`, { changes, note: $("bnote").value });
    setBatch(j); $("bnote").value = "";
    const keep = { ...draft }, skeep = keepSingles();   // unsaved set and singles changes survive
    load(j.state); Object.assign(draft, keep); putSingles(skeep); render(); renderSingles(); dirty();
    CARDLIST = null; loadCards(); renderBatch();
    bdirty(`Saved changes to ${j.titles} card${j.titles === 1 ? "" : "s"}. Your collection and decks are updated.`, "ok");
  } catch (err) {
    bdirty("Save failed: " + err.message, "err");
    $("bsave").disabled = $("bdiscard").disabled = !bchanges().length;
  }
};

api("api/state").then((s) => { $("main").hidden = $("views").hidden = false; load(s); showView(); loadBatches(); })
  .catch(() => { $("offline").hidden = false; });
