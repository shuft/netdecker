/* The Settings page: batch management, the AI, NetrunnerDB and storage, saved together from the bar at the bottom.
   Uses common.js ($, esc, api). */
/* ---------- (?) help: the longer text in a popover by its button; scrolling closes it ---------- */
document.addEventListener("beforetoggle", (e) => {   // caught on the way down: Storage's popovers are drawn later
  const tip = e.target;
  if (!tip.classList || !tip.classList.contains("tipbox") || e.newState !== "open") return;
  const b = document.querySelector(`[popovertarget="${tip.id}"]`).getBoundingClientRect(), below = b.bottom < innerHeight * 0.6;
  tip.style.left = Math.max(8, Math.min(b.left - 10, innerWidth - 328)) + "px";
  tip.style.top = below ? b.bottom + 6 + "px" : "auto";
  tip.style.bottom = below ? "auto" : innerHeight - b.top + 6 + "px";
}, true);
const closeTips = () => document.querySelectorAll(".tipbox:popover-open").forEach((t) => t.hidePopover());
window.addEventListener("scroll", closeTips, { passive: true });
window.addEventListener("resize", closeTips);

/* ---------- photo reading ---------- */
const OKEYS = ["base_url", "model", "thinking_style", "max_tokens", "image_side", "parallel", "timeout", "extra"];
const OSWITCHES = ["crops", "narrow"];   // on / off, as checkboxes
const STYLE_NAMES = { chat_template_kwargs: "llama.cpp or Qwen (chat_template_kwargs)",
  reasoning_effort: "OpenAI style (reasoning_effort)", none: "None: don't ask" };
let OSET = null, okeyClear = false;   // OSET: /api/settings as saved
const NKEYS = ["nrdb_api", "nrdb_images", "nrdb_recount_days"];   // the NetrunnerDB section (OSET.nrdb)
let NPOLL = null;   // the next look at a running refresh
let SSET = null;    // /api/storage: the places, loaded when the Storage section is first shown
const SHOLDS = {   // Storage's (?) popovers: what each place holds
  db: "Everything Netdecker knows about your collection: sets, singles, checks, batches and settings. Beside it, "
    + "Netdecker keeps a backup copy made after every change, and in a backups folder the collection as it was at the "
    + "end of each of the last 14 days with changes. The size shown includes them.",
  photos: "The photos you upload, a folder per batch. Deleting a batch deletes its folder.",
  runs: "What the AI read from each photo, and the thumbnails the Review screen shows. Deleting a batch deletes them too.",
  nrdb: "The cards, sets and decklists downloaded from NetrunnerDB. Refresh now, in the NetrunnerDB section, downloads them again.",
  images: "Card pictures for the deck browser, downloaded from NetrunnerDB when new cards arrive." };
const efforts = (s) => s.split(",").map((x) => x.trim()).join(",");
// Effort levels: servers don't report the ones they accept, so these are the usual names for each way of asking,
// lowest first. Any other name you add, or have saved, goes after them.
const LEVELS = { chat_template_kwargs: ["low", "medium", "high", "xhigh"], reasoning_effort: ["minimal", "low", "medium", "high", "xhigh"], none: [] };
let levelsOn = [], levelsOwn = [];   // ticked; added by you
const levelList = () => [...new Set([...(LEVELS[$("o_thinking_style").value] || []), ...levelsOwn])];
const levelsInOrder = () => levelList().filter((l) => levelsOn.includes(l));
function drawLevels() {
  const none = $("o_thinking_style").value === "none", n = levelsOn.length;
  $("o_levels").innerHTML = levelList().map((l) => `<button type="button" class="lvl${levelsOn.includes(l) ? " on" : ""}" data-level="${esc(l)}"
      aria-pressed="${levelsOn.includes(l)}" ${none ? "disabled" : ""}>${esc(l)}</button>`).join("")
    + `<input type="text" id="o_addlevel" placeholder="Add a level" maxlength="20" aria-label="Add an effort level" ${none ? "disabled" : ""}>`
    + (none ? "" : `<span class="count${n === 3 ? "" : " bad"}">${n} of 3 ticked</span>`);
  $("o_levelhint").textContent = none ? "Not sent while Thinking is None." : "";
}
$("o_levels").addEventListener("click", (e) => {
  const b = e.target.closest("[data-level]"); if (!b) return;
  const l = b.dataset.level;
  levelsOn = levelsOn.includes(l) ? levelsOn.filter((x) => x !== l) : [...levelsOn, l];
  drawLevels(); odirty();
});
$("o_levels").addEventListener("keydown", (e) => {   // Enter in "Add a level": add it, ticked
  if (e.target.id !== "o_addlevel" || e.key !== "Enter") return;
  e.preventDefault();
  const l = e.target.value.trim().toLowerCase();
  if (!/^[a-z0-9_-]{1,20}$/.test(l)) { omsg("A level name is letters, numbers, - and _ only.", "err"); return; }
  if (!levelList().includes(l)) levelsOwn.push(l);
  if (!levelsOn.includes(l)) levelsOn.push(l);
  drawLevels(); odirty(); $("o_addlevel").focus();
});

function oform() {   // the form's values, as the API takes them
  const settings = Object.fromEntries(OKEYS.map((k) => [k, $("o_" + k).value.trim()]));
  for (const k of OSWITCHES) settings[k] = $("o_" + k).checked ? "on" : "off";
  settings.efforts = levelsInOrder().join(",");
  const body = { settings, prompt: $("o_prompt").value, nrdb: nform() };
  const places = sform(); if (places) body.storage = places;
  if ($("o_api_key").value.trim()) body.api_key = $("o_api_key").value.trim();
  else if (okeyClear) body.clear_api_key = true;
  return body;
}
function ofill(s, prompt) {
  for (const k of OKEYS) $("o_" + k).value = s[k];
  for (const k of OSWITCHES) $("o_" + k).checked = s[k] === "on";
  if (prompt !== undefined) { $("o_prompt").value = prompt; ptokens(); }
  levelsOn = s.efforts.split(",").map((x) => x.trim()).filter(Boolean);
  levelsOwn = levelsOn.filter((l) => !(LEVELS[s.thinking_style] || []).includes(l));
  drawLevels();
}
function nform() { return Object.fromEntries(NKEYS.map((k) => [k, $("n_" + k).value.trim()])); }
function nfill(s) { for (const k of NKEYS) $("n_" + k).value = s[k]; }
function ndirty() { const f = nform(); return !!OSET && NKEYS.some((k) => f[k] !== OSET.nrdb.settings[k]); }
function aidirty() {
  const f = oform().settings, s = OSET.settings;
  return [...OKEYS, ...OSWITCHES].some((k) => f[k] !== String(s[k])) || f.efforts !== efforts(s.efforts)
    || !!$("o_api_key").value.trim() || okeyClear || $("o_prompt").value !== OSET.prompt;
}
function sform() {   // the places this page may change: {key: path, or "" for the usual place}
  if (!SSET) return null;
  const mine = SSET.places.filter((p) => !p.env);
  return mine.length ? Object.fromEntries(mine.map((p) => [p.key, $("s_" + p.key).value.trim()])) : null;
}
function sdirty() { return !!SSET && SSET.places.some((p) => !p.env && $("s_" + p.key).value.trim() !== p.saved); }
function odirty() {
  if (!OSET) return false;
  const n = aidirty() || ndirty() || sdirty();
  $("o_pstate").textContent = $("o_prompt").value === OSET.default_prompt ? "This is the default prompt."
    : $("o_prompt").value !== OSET.prompt ? "Changed, not saved yet." : "Your own version, saved.";
  $("o_reset").disabled = $("o_prompt").value === OSET.default_prompt;
  $("osave").disabled = $("odiscard").disabled = !n;
  return n;
}
function okeyHint() {
  const set = OSET.api_key_set && !okeyClear;
  $("o_api_key").placeholder = set ? "•••••••• (saved)" : "Only if the AI server needs one";   // the key itself never comes back
  $("o_clearkey").hidden = !set;
  $("o_keyhint").textContent = okeyClear ? "The saved key is deleted when you press Save." : "";
}
function omsg(text, cls) { $("omsg").className = "msg" + (cls ? " " + cls : ""); $("omsg").textContent = text; }

async function load() {
  const [settings, b] = await Promise.all([api("/api/settings"), api("/api/batches")]);
  OSET = settings;
  const batches = b.batches;
  $("o_thinking_style").innerHTML = OSET.styles.map((s) => `<option value="${s}">${esc(STYLE_NAMES[s] || s)}</option>`).join("");
  ofill(OSET.settings, OSET.prompt); nfill(OSET.nrdb.settings); okeyHint(); odirty(); nstatus(OSET.nrdb.status);
  $("o_reply").textContent = OSET.reply_format;
  $("o_pbatch").innerHTML = `<option value="">a batch with nothing picked</option>` + batches.map((x) =>
    `<option value="${esc(x.name)}">${esc(x.name)}${Object.keys(x.hints || {}).length || x.side ? "" : " (nothing picked)"}</option>`).join("");
  const names = batches.filter((x) => !x.cards_only && x.photos).map((x) => x.name);
  $("o_batch").innerHTML = names.map((n) => `<option>${esc(n)}</option>`).join("") || "<option value=''>no batches</option>";
  $("otest").disabled = !names.length;
  omsg(OSET.running ? `${OSET.running} is being processed. Changes here won't affect it.` : "");
}
const page = $("main");
page.addEventListener("input", odirty);
page.addEventListener("change", odirty);
$("o_thinking_style").addEventListener("change", () => {   // another way of asking: its usual levels; ticked ones stay
  for (const l of levelsOn) if (!levelList().includes(l)) levelsOwn.push(l);
  drawLevels();
});
$("o_clearkey").onclick = () => { okeyClear = true; $("o_api_key").value = ""; okeyHint(); odirty(); };
$("odefaults").onclick = () => { if (!OSET) return; ofill(OSET.defaults, OSET.default_prompt); nfill(OSET.nrdb.defaults); odirty(); omsg("Defaults filled in, including the prompt. Save to keep them."); };
$("odiscard").onclick = () => { okeyClear = false; $("o_api_key").value = ""; ofill(OSET.settings, OSET.prompt); nfill(OSET.nrdb.settings); if (SSET) sdraw(); okeyHint(); odirty(); omsg("Changes discarded."); };
window.addEventListener("beforeunload", (e) => { if (odirty()) { e.preventDefault(); e.returnValue = ""; } });
$("osave").onclick = async () => {
  if ($("o_thinking_style").value !== "none" && levelsOn.length !== 3) {
    omsg(`Effort levels: tick exactly three (${levelsOn.length} ticked now).`, "err"); $("o_levels").scrollIntoView({ block: "center" }); return;
  }
  $("osave").disabled = true; omsg("Saving…");
  const reading = aidirty(), cards = ndirty();
  try {
    const j = await api("/api/settings", oform());
    OSET = j; okeyClear = false; $("o_api_key").value = ""; ofill(OSET.settings, OSET.prompt); nfill(OSET.nrdb.settings); okeyHint(); odirty();
    nstatus(OSET.nrdb.status);
    if (j.moved) sload();
    omsg(j.key_removed ? "Saved. The API key was removed because the address changed: enter it again if the new server needs one."
      : j.moved ? "Saved. Move the files, then restart Netdecker to use the new places."
      : !j.changed ? "Nothing to save: these are the settings already."
      : reading && cards ? "Saved. The next batch you process and the next NetrunnerDB refresh use the new settings."
      : cards ? "Saved. The next NetrunnerDB refresh uses the new settings." : "Saved. The next batch you process uses the new settings.", "ok");
  } catch (err) { omsg(err.message, "err"); odirty(); }
};
$("o_list").onclick = async () => {
  $("o_list").disabled = true; $("o_modelhint").textContent = "Asking the AI server…";
  try {
    const j = await api("/api/settings/models", oform());
    const all = j.models, yes = all.filter((m) => m.vision === true), unsure = all.filter((m) => m.vision === null),
      no = all.filter((m) => m.vision === false);
    const shown = yes.length || unsure.length ? [...yes, ...unsure] : all;
    $("o_models").innerHTML = shown.map((m) => `<option value="${esc(m.id)}" label="${m.vision ? "reads images" : ""}"></option>`).join("");
    const s = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
    const left = no.length ? ` · ${s(no.length, "text-only model")} left out` : "";
    $("o_modelhint").textContent = !all.length ? "The AI server listed no models: type the model's name."
      : yes.length ? `${s(yes.length, "model")} can read images${unsure.length ? `, ${unsure.length} don't say` : ""}: pick one in the box${left}`
      : unsure.length ? `${s(all.length, "model")}, none saying whether it reads images: pick one in the box${left}`
      : `${s(all.length, "model")}, none saying it reads images: listed anyway`;
  } catch (err) { $("o_modelhint").textContent = err.message; }
  finally { $("o_list").disabled = false; }
};
$("otest").onclick = async () => {
  const batch = $("o_batch").value;
  $("otest").disabled = true; $("ores").hidden = false;
  $("ores").innerHTML = `<p class="muted">Reading a photo of ${esc(batch)}… This can take a few minutes if the server has to load the model first.</p>`;
  try {
    const j = await api("/api/settings/test", { ...oform(), batch });
    $("ores").innerHTML = `<p><b>${esc(j.photo)}</b> · read in ${j.seconds} s${j.tokens ? ` · ${j.tokens.toLocaleString()} tokens` : ""} · effort ${esc(j.effort)}</p>
      ${j.parsed ? `<p>Recognised ${j.matched.length}: ${esc(j.matched.join(", ") || "none")}</p>
        ${j.unmatched.length ? `<p class="muted">Read but not recognised as a card: ${esc(j.unmatched.join(" · "))}</p>` : ""}`
        : `<p class="bad">The answer wasn't in the form the app needs, so this photo would count as unread.</p>`}
      ${j.limited ? `<p class="muted">${esc(j.limited)}</p>` : ""}
      <details><summary>The reply</summary><pre>${esc(j.reply)}</pre></details>
      <details><summary>The prompt</summary><pre>${esc(j.prompt)}</pre></details>`;
  } catch (err) { $("ores").innerHTML = `<p class="bad">${esc(err.message)}</p>`; }
  finally { $("otest").disabled = false; }
};

/* ---------- the prompt ---------- */
function ptokens() {   // chips for the known tokens, and any other {word} the prompt uses (a text field per batch)
  const used = [...new Set([...$("o_prompt").value.matchAll(/\{([a-z_]+)\}/g)].map((m) => m[1]))];
  const known = OSET ? OSET.tokens : {};
  const custom = used.filter((k) => !(k in known));
  $("o_tokens").innerHTML = "Insert at the cursor: " + Object.entries(known).map(([k, d]) =>
    `<button class="tok" data-tok="${k}" title="${esc(d)}">{${k}}</button>`).join("")
    + (custom.length ? ` · Your own words: ${custom.map((k) => `<button class="tok custom" data-tok="${k}" title="Your own word: the upload form gets a box to fill it in">{${k}}</button>`).join("")}` : "");
}
$("o_tokens").onclick = (e) => {   // put the token at the cursor
  const b = e.target.closest(".tok"); if (!b) return;
  const ta = $("o_prompt"), ins = `{${b.dataset.tok}}`, at = ta.selectionStart, end = ta.selectionEnd;
  ta.setRangeText(ins, at, end, "end"); ta.focus(); ptokens(); odirty();
};
$("o_prompt").addEventListener("input", ptokens);
$("o_reset").onclick = () => { $("o_prompt").value = OSET.default_prompt; ptokens(); odirty(); omsg("The default prompt is back. Save to keep it."); };
$("o_preview").onclick = async () => {
  $("o_preview").disabled = true;
  try {
    $("o_pout").textContent = (await api("/api/settings/preview", { prompt: $("o_prompt").value, batch: $("o_pbatch").value })).prompt;
  } catch (err) { $("o_pout").textContent = err.message; }
  finally { $("o_pout").hidden = false; $("o_preview").disabled = false; }
};

function nstatus(st) {   // what NetrunnerDB data is here, and the refresh's progress
  const day = (iso) => new Date(iso + "T12:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  const when = (iso) => new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
  $("n_have").textContent = !st.cards ? "Netdecker has no card data yet. Press Refresh now to download NetrunnerDB's cards and decklists."
    : `Netdecker has ${st.cards.toLocaleString()} cards`
      + (st.decklists ? ` and the decklists of ${st.decklists.toLocaleString()} days, from ${day(st.first_day)} to ${day(st.last_day)}.`
        : " and no decklists yet.")
      + (st.updated ? ` NetrunnerDB last changed its cards on ${day(st.updated)}.` : "")
      + (st.fetched ? ` The last download was on ${when(st.fetched)}.` : "");
  $("n_refresh").disabled = st.running;
  $("n_rstate").className = st.ok === false ? "bad" : "";
  $("n_rstate").textContent = st.running ? "Downloading from NetrunnerDB…"
    : st.ok === true ? "The refresh finished. The deck browser shows the new cards and decklists the next time you open it."
    : st.ok === false ? "The last refresh stopped with this error:" : "";
  $("n_log").hidden = !(st.running || st.ok === false);
  $("n_log").textContent = st.log.join("\n");
  $("n_nrdb_images").placeholder = st.image_template ? `NetrunnerDB's pictures: ${st.image_template}` : "NetrunnerDB's pictures";
  clearTimeout(NPOLL);
  if (st.running) NPOLL = setTimeout(npoll, 2000);
}
async function npoll() {
  try { nstatus(await api("/api/nrdb")); }
  catch { NPOLL = setTimeout(npoll, 5000); }
}
$("n_refresh").onclick = async () => {
  if (ndirty()) { omsg("Save your NetrunnerDB changes first: Refresh now uses the saved settings.", "err"); return; }
  $("n_refresh").disabled = true;
  try {
    nstatus(await api("/api/nrdb/refresh", {}));
  } catch (err) { omsg(err.message, "err"); $("n_refresh").disabled = false; }
};

const bytes = (n) => n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n >= 1e6 ? `${Math.round(n / 1e6)} MB`
  : n >= 1e3 ? `${Math.round(n / 1e3)} KB` : `${n} bytes`;
function sdraw() {   // a row per place: a box (empty: the usual place), or the path alone when the environment sets it
  const all = SSET.places.every((p) => p.env);
  putHTML($("s_group"), "<h3>Places</h3>" + (all ? `<p class="snote">Set by the container (NETDECKER_* variables), so read-only here.</p>` : "")
    + SSET.places.map((p) => {
      const about = [SHOLDS[p.key], p.env && !all ? `Set by ${p.env}, so it can't be changed here.` : "",
        !p.env && p.next !== p.path ? `Netdecker uses ${p.path} until it restarts.` : ""].filter(Boolean).join(" ");
      const tip = `<button type="button" class="tip" popovertarget="tip_s_${p.key}" aria-label="About ${esc(p.label)}">?</button>`;
      const pct = (n) => Math.max(0, Math.min(100, 100 * n / p.disk)), full = p.disk ? Math.round(pct(p.disk - p.free)) : null;
      const bar = full === null ? "" : `<span class="meter${full >= 90 ? " full" : ""}" role="img"
          aria-label="${esc(`${p.label}: ${bytes(p.size)}; disk ${full}% full`)}" title="${esc(`${bytes(p.free)} free of ${bytes(p.disk)}`)}">
          <i class="here" data-style="width:${p.exists ? pct(p.size) : 0}%"></i><i class="rest" data-style="width:${pct(p.disk - p.free - p.size)}%"></i></span>`;
      return `<div class="row">
      ${p.env ? `<span class="label">${esc(p.label)}${tip}</span><code class="path">${esc(p.path)}</code>`
        : `<span class="label"><label for="s_${p.key}">${esc(p.label)}</label>${tip}</span><input type="text" id="s_${p.key}" value="${esc(p.saved)}" placeholder="${esc(p.default)}" spellcheck="false" autocomplete="off">`}
      <span class="help disk">${bar}${esc(p.exists ? bytes(p.size) : "empty")}${full === null ? "" : ` · disk ${full}% full`}</span>
      <div popover id="tip_s_${p.key}" class="tipbox">${esc(about)}</div>
    </div>`;
    }).join(""));
}
async function sload() {
  if (!SSET) $("s_group").innerHTML = `<h3>Places</h3><p class="snote">Measuring…</p>`;
  try {
    SSET = await api("/api/storage"); sdraw(); odirty();
  } catch (err) { $("s_group").innerHTML = `<h3>Places</h3><p class="snote bad">${esc(err.message)}</p>`; }
}

function showSection() {   // #batches, #ai, #nrdb or #storage; one form, so unsaved changes survive switching
  const want = location.hash.slice(1), names = [...document.querySelectorAll("#snav a")].map((a) => a.dataset.section);
  const on = names.includes(want) ? want : names[0];
  for (const n of names) $("sec-" + n).hidden = n !== on;
  document.querySelectorAll("#snav a").forEach((a) => a.classList.toggle("on", a.dataset.section === on));
  if (on === "storage" && !SSET) sload();
}
window.addEventListener("hashchange", showSection);
showSection();

load().then(() => { $("main").hidden = $("bar").hidden = false; })
  .catch(() => { $("offline").hidden = false; });
