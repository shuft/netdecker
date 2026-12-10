/* Shared by Netdecker's pages, loaded in <head> so the theme is set before the page paints (dark unless light was
   chosen); each page's own script follows with defer. $ and esc for building the page; api() for the server; the
   header's cards not counted yet; the (?) help's popovers. */
document.documentElement.dataset.theme = localStorage.getItem("theme") || "dark";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/* GET path, or POST body as JSON when there is one: the server's JSON answer. A refusal throws an Error with the
   server's own message; an answer that isn't JSON (a proxy's error page) throws one with its status. */
async function api(path, body) {
  const r = await fetch(path, body === undefined ? {}
    : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => null);
  if (!r.ok || !j) throw new Error((j && j.error) || `The server answered ${r.status}${r.statusText ? " " + r.statusText : ""}.`);
  return j;
}

/* The header's cards not counted yet across your batches (pockets still to check on Review), from /api/batches or
   /api/unchecked: the cards in a warning pill, and the one batch's Review screen or Import history; nothing at 0. */
const nCards = (n) => `${n.toLocaleString()} card${n === 1 ? "" : "s"}`;   // "1 card", "1,500 cards": distinct cards
const nCopies = (n) => `${n.toLocaleString()} cop${n === 1 ? "y" : "ies"}`;   // "1 copy", "1,500 copies": how many
function showUnchecked(t) {
  const el = $("unchk"), n = (t && t.unchecked_cards) || 0;
  if (!el) return;
  el.hidden = !n;
  if (!n) { el.innerHTML = ""; return; }
  const one = t.unchecked_batches === 1 && t.unchecked_names[0];
  el.innerHTML = `<span class="pill warn">${nCopies(n)}</span> not counted yet, in ${one
    ? `<a href="collection.html#batch/${encodeURIComponent(one)}">${esc(one)}</a>`
    : `<a href="collection.html#binders/history">${t.unchecked_batches.toLocaleString()} batches</a>`}`;
}

/* Styles worked out while drawing (a bar's width, where a pocket is) go in the markup as data-style="…": the pages'
   Content-Security-Policy refuses style attributes, but not styles set from a script. putHTML puts the markup in
   place and applies them. */
function putHTML(el, markup) {
  el.innerHTML = markup;
  for (const x of el.querySelectorAll("[data-style]")) x.style.cssText = x.dataset.style;
  return el;
}

/* ---------- (?) help: the longer text in a popover by its button; scrolling closes it ---------- */
document.addEventListener("beforetoggle", (e) => {   // caught on the way down: popovers drawn later too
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

function setTheme(t) {
  document.documentElement.dataset.theme = t; localStorage.setItem("theme", t);
  $("theme").textContent = t === "dark" ? "☀ Light" : "☾ Dark";
}
document.addEventListener("DOMContentLoaded", () => {
  $("theme").onclick = () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  setTheme(document.documentElement.dataset.theme);
});
