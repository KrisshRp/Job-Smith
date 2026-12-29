/* Jobsmith UI core: state, api, theme, router, toast, shared helpers. Job text is untrusted: everything is escaped. */
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "#");
const store = {
  get: (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } },
  set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* storage may be blocked */ } },
};
const jget = (k, d) => { try { return JSON.parse(store.get(k)) ?? d; } catch (e) { return d; } };

const S = {
  config: { name: "Jobsmith", tagline: "", author: "", version: "" }, profile: null, data: null, home: null,
  jobs: Object.assign({ tab: "apply", q: "", src: "", fresh: "", sort: "score", page: 1, size: 25, weak: false }, jobsView()),
  days: Number(store.get("home-days")) || 14, apps: { f: "all", page: 1, size: Number(store.get("apps-size")) || 25 }, nav: null, sel: new Set(), polling: null,
  draft: null, dirty: false, pyears: 0, deck: null, deckKind: "main", vocab: null, busy: false, ptab: "personal",
};
function jobsView() { const v = jget("jobs-view", {}), out = {}; for (const k of ["tab", "size", "sort", "fresh"]) if (v[k] !== undefined && v[k] !== null) out[k] = v[k]; return out; }

async function api(path, body) {
  const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json", "X-Requested-With": "job-ui" }, body: JSON.stringify({ profile: S.profile, ...body }) };
  const r = await fetch(path, opt);
  const j = await r.json();
  if (r.status === 401 && j.login) { showLogin(); throw new Error("Sign in again"); }
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
const q = (o) => "?" + new URLSearchParams({ profile: S.profile, ...o }).toString();

// toast with optional Undo
function toast(msg, undo) {
  const t = $("toast");
  t.innerHTML = `<span>${esc(msg)}</span>${undo ? '<button class="toast-undo" id="toast-undo">Undo</button>' : ""}`;
  t.hidden = false;
  if (undo) $("toast-undo").onclick = async () => { t.hidden = true; await undo(); };
  clearTimeout(toast.t); toast.t = setTimeout(() => { t.hidden = true; }, undo ? 6000 : 2600);
}

// ---------- theme + sidebar ----------
const SUN = '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>';
const MOON = '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>';
function paintTheme() {
  const dark = document.documentElement.dataset.theme !== "light";
  $("theme-ico").innerHTML = dark ? SUN : MOON;
  $("theme-btn").title = dark ? "Switch to light theme" : "Switch to dark theme";
}
$("theme-btn").onclick = () => {
  const d = document.documentElement;
  d.dataset.theme = d.dataset.theme === "light" ? "dark" : "light";
  store.set("jobs-theme", d.dataset.theme); paintTheme();
};
if (store.get("jobs-side") === "collapsed") document.documentElement.dataset.side = "collapsed";
$("side-toggle").onclick = () => {
  const d = document.documentElement; const c = d.dataset.side === "collapsed";
  if (c) delete d.dataset.side; else d.dataset.side = "collapsed";
  store.set("jobs-side", c ? "" : "collapsed");
};
paintTheme();

// ---------- shared data ----------
async function load() {  // google / settings / domains / counts for Profile and Settings pages and the header pill
  S.data = await api(`/api/state?profile=${encodeURIComponent(S.profile)}`);
  const g = S.data.google;
  $("g-pill").className = "pill " + (g.connected ? "on" : "off");
  $("g-text").textContent = g.connected ? "Google connected" : "Google not connected";
}
async function refreshHome() {  // one call feeds the Home page and every sidebar badge
  S.home = await api("/api/home" + q({ days: S.days }));
  const h = S.home, ready = h.counts.ready || 0;  // the same number as the Ready filter
  $("nav-swipe").textContent = h.picks_total || "";
  $("nav-apps").textContent = h.hot ? h.hot + "!" : ready || "";
  $("nav-apps").classList.toggle("hot", !!h.hot);
  $("nav-home").textContent = h.fetch.active ? "..." : "";
  return h;
}

// ---------- tiny shared bits ----------
const freshBadge = (r) => ({ new: `<span class="ri-s new" title="New: posted in the last 3 days">${ico("spark")}</span>`, recent: "", "maybe-dead": `<span class="ri-s warn" title="May be closed: posted a while ago">${ico("clock")}</span>`, unknown: "" }[r.fresh] || "");
const scClass = (r) => (r.gate === "stretch" ? "dz" : r.score >= 75 ? "hi" : r.score >= 60 ? "mid" : "lo");
const ageText = (r) => (r.age < 0 ? "?" : r.age === 0 ? "today" : r.age + "d");
const trunc = (s, n) => (String(s).length > n ? String(s).slice(0, n - 1) + "…" : String(s));
function ring(score, cls, size = 40) {  // small score ring used in tables and cards
  const r = 15, c = 2 * Math.PI * r, v = Math.max(0, Math.min(100, score ?? 0));
  return `<span class="ring ${cls}" style="width:${size}px;height:${size}px"><svg viewBox="0 0 40 40"><circle cx="20" cy="20" r="${r}" class="rg-bg"/><circle cx="20" cy="20" r="${r}" class="rg-fg" style="stroke-dasharray:${(c * v) / 100} ${c}"/></svg><b>${score ?? "-"}</b></span>`;
}
const pillI = (cls, icon, title) => `<span class="pill-i ${cls}" title="${title}" aria-label="${title}">${ico(icon)}</span>`;
const STATUS_PILL = (r) => {
  if (r.mark === "applied") return pillI("done", "done", "Applied");
  if (r.mark === "apply") return { queued: pillI("wait", "clock", "Queued for a CV"), generating: pillI("busy", "pen", "Writing the CV and letter"), ready: pillI("ok", "check", "Ready to send"), failed: pillI("bad", "alert", "Failed: retry") }[r.app] || pillI("ok", "heart", "Liked");
  if (r.mark === "skip") return pillI("off", "xcircle", "Skipped");
  return "";
};

function pager(d) {  // shared Prev / 1 … n / Next control; d = {page, pages}
  if (d.pages <= 1) return "";
  const pages = [];
  for (let p = 1; p <= d.pages; p++) if (p === 1 || p === d.pages || Math.abs(p - d.page) <= 1) pages.push(p); else if (pages[pages.length - 1] !== "…") pages.push("…");
  return `<div class="pager"><button class="btn btn-ghost btn-xs" data-pg="${d.page - 1}" ${d.page <= 1 ? "disabled" : ""}>‹ Prev</button>
    ${pages.map((p) => (p === "…" ? '<span class="muted">…</span>' : `<button class="pg ${p === d.page ? "active" : ""}" data-pg="${p}">${p}</button>`)).join("")}
    <button class="btn btn-ghost btn-xs" data-pg="${d.page + 1}" ${d.page >= d.pages ? "disabled" : ""}>Next ›</button></div>`;
}
function tblFoot(d) {  // "a–b of n", pager and the rows-per-page picker
  const from = d.total ? (d.page - 1) * d.size + 1 : 0, to = Math.min(d.total, d.page * d.size);
  return `<div class="tbl-foot"><span class="muted">${from}–${to} of ${d.total}</span>${pager(d)}
    <label class="muted">Rows <select id="f-size">${[10, 25, 50, 100].map((n) => `<option value="${n}" ${d.size === n ? "selected" : ""}>${n}</option>`).join("")}</select></label></div>`;
}

// FLIP: animate keyed children to their new positions after a re-render (the queue lanes use it)
function flip(root, selector, render) {
  const old = {};
  root.querySelectorAll(selector).forEach((el) => { old[el.dataset.key] = el.getBoundingClientRect(); });
  render();
  root.querySelectorAll(selector).forEach((el) => {
    const o = old[el.dataset.key]; if (!o) { el.classList.add("enter"); return; }
    const n = el.getBoundingClientRect(), dx = o.left - n.left, dy = o.top - n.top;
    if (dx || dy) el.animate([{ transform: `translate(${dx}px,${dy}px)` }, { transform: "none" }], { duration: 420, easing: "cubic-bezier(.2,.8,.2,1)" });
  });
}

// ---------- router ----------
const PAGES = {};      // route -> {html(), wire(), load()}
function parseHash() {
  const raw = (location.hash || "#home").slice(1), [route, qs] = raw.split("?");
  const legacy = { fetch: "home", apply: "apps", replies: "apps" };
  return { route: legacy[route] || route, params: Object.fromEntries(new URLSearchParams(qs || "")) };
}
function go(hash) { if (location.hash === "#" + hash) render(); else location.hash = hash; }
let renderToken = 0;
async function render() {
  const { route, params } = parseHash();
  const r = PAGES[route] ? route : "home";
  const page = PAGES[r], token = ++renderToken;
  document.querySelectorAll("[data-nav]").forEach((a) => a.classList.toggle("active", a.dataset.nav === r));
  clearInterval(S.polling); S.nav = null;
  if (S.dirty && r !== "profile" && !confirm("You have unsaved profile changes. Leave without saving?")) { location.hash = "profile"; return; }
  if (typeof SE !== "undefined" && SE.dirty && r !== "search" && !confirm("You have unsaved search setup changes. Leave without saving?")) { location.hash = "search"; return; }
  if (!S.data || !S.home) { $("page").innerHTML = '<div class="empty">Loading...</div>'; return; }
  if (page.load) { try { await page.load(params); } catch (e) { $("page").innerHTML = `<div class="empty">Could not load: ${esc(e.message)}</div>`; return; } }
  if (token !== renderToken) return;  // a newer navigation won
  $("page").innerHTML = page.html(params);
  page.wire && page.wire(params);
  if (typeof drawerSync === "function") drawerSync();
}
window.addEventListener("hashchange", () => { if (typeof drawerClose === "function") drawerClose(true); render(); });

// global keyboard: Esc closes the panel; page-level keys are handled in each page
document.addEventListener("keydown", (e) => {
  if (e.target.closest && e.target.closest("input,select,textarea,[contenteditable]")) return;
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === "Escape" && typeof drawerClose === "function") drawerClose();
  else if (typeof drawerKey === "function" && drawerKey(e)) return;
  else if (typeof pageKey === "function") pageKey(e);
});

// PIN screen for phone access (requests from the PC itself never see it)
async function showLogin(profs, au) {
  if ($("login")) return;
  profs = profs || (await (await fetch("/api/profiles")).json()).profiles;
  au = au || (await (await fetch("/api/auth" + q({}))).json());
  const el = document.createElement("div"); el.id = "login"; el.className = "login";
  el.innerHTML = `<form class="card login-card" id="login-f"><h1>${esc(S.config.name)}</h1>
    <p class="muted">${au.has_pin ? "Enter the PIN for this profile." : "No PIN is set for this profile yet. Open the app on your PC: Settings, Phone access."}</p>
    ${profs.length > 1 ? `<select id="lg-prof" aria-label="Profile">${profs.map((p) => `<option ${p === S.profile ? "selected" : ""}>${esc(p)}</option>`).join("")}</select>` : ""}
    <input type="password" id="lg-pin" class="field" placeholder="PIN" autocomplete="current-password" ${au.has_pin ? "" : "disabled"} autofocus>
    <div class="err-line" id="lg-err" role="alert"></div>
    <button class="btn btn-green btn-lg" id="lg-go" ${au.has_pin ? "" : "disabled"}>Sign in</button></form>`;
  document.body.appendChild(el);
  if ($("lg-prof")) $("lg-prof").onchange = (e) => { store.set("jobs-profile", e.target.value); location.reload(); };
  $("login-f").onsubmit = async (e) => {
    e.preventDefault(); $("lg-go").disabled = true; $("lg-err").textContent = "";
    const r = await (await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json", "X-Requested-With": "job-ui" }, body: JSON.stringify({ profile: S.profile, pin: $("lg-pin").value }) })).json();
    if (r.ok) return location.reload();
    $("lg-err").textContent = r.error + (r.wait ? ` Try again in ${r.wait}s.` : ""); $("lg-pin").value = ""; $("lg-go").disabled = false; $("lg-pin").focus();
  };
}

async function init() {
  try {
    S.config = await (await fetch("/api/config")).json();
    $("brand-name").textContent = S.config.name; $("brand-tag").textContent = S.config.tagline; document.title = S.config.name;
    const pj = await (await fetch("/api/profiles")).json(), profs = pj.profiles;
    const saved = store.get("jobs-profile");
    S.profile = profs.includes(saved) ? saved : profs.includes(pj.default) ? pj.default : profs[0];
    $("profile").innerHTML = profs.map((p) => `<option ${p === S.profile ? "selected" : ""}>${esc(p)}</option>`).join("");
    $("profile").onchange = (e) => { store.set("jobs-profile", e.target.value); location.reload(); };
    const au = await (await fetch("/api/auth" + q({}))).json();  // from another device the app asks for the profile's PIN first
    if (!au.authed) return showLogin(profs, au);
    await Promise.all([load(), refreshHome()]);
    render();
  } catch (e) { $("page").innerHTML = `<div class="empty">Could not load data: ${esc(e.message)}</div>`; }
}
