/* Shared by Netdecker's pages, loaded in <head> so the theme is set before the page paints (dark unless light was
   chosen); each page's own script follows with defer. $ and esc for building the page; api() for the server. */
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

/* Styles worked out while drawing (a bar's width, where a pocket is) go in the markup as data-style="…": the pages'
   Content-Security-Policy refuses style attributes, but not styles set from a script. putHTML puts the markup in
   place and applies them. */
function putHTML(el, markup) {
  el.innerHTML = markup;
  for (const x of el.querySelectorAll("[data-style]")) x.style.cssText = x.dataset.style;
  return el;
}

function setTheme(t) {
  document.documentElement.dataset.theme = t; localStorage.setItem("theme", t);
  $("theme").textContent = t === "dark" ? "☀ Light" : "☾ Dark";
}
document.addEventListener("DOMContentLoaded", () => {
  $("theme").onclick = () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  setTheme(document.documentElement.dataset.theme);
});
