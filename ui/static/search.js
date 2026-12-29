/* Search setup page: which boards to fetch from (Boards), what to look for (Targets), which companies to watch (Companies). */
const STABS = [["boards", "Boards"], ["targets", "Targets"], ["companies", "Companies"]];
const SE = { data: null, draft: null, plan: null, dirty: false, tab: "boards", msg: "", probe: {}, t: null };
const KIND = { search: "Job site", remote: "Remote", company: "Company pages", alerts: "Alert emails" };
const FRESH = [[72, "Last 3 days"], [168, "Last 7 days"], [336, "Last 2 weeks"], [720, "Last 30 days"], [2160, "Last 90 days"]];
const mins = (s) => (s < 90 ? `${s} sec` : `about ${Math.max(1, Math.round(s / 60))} min`);

async function searchLoad(p) {
  if (p && p.tab && STABS.some((x) => x[0] === p.tab)) SE.tab = p.tab;
  SE.data = await api("/api/search" + q({}));
  if (!SE.draft || !SE.dirty) { SE.draft = JSON.parse(JSON.stringify(SE.data.targets)); SE.dirty = false; }
  SE.plan = SE.data.plan;
}
function chipsEd(path, ph, o = {}) {
  const list = getP(SE.draft, path) || [];
  return `<div class="pm-chips">${list.map((x, i) => `<span class="pm-chip ${o.bad ? "bad" : ""}">${esc(x)}<button class="pm-x" data-crm="${path}.${i}" title="Remove">×</button></span>`).join("")}</div>
    <div class="pm-add"><input data-cadd="${path}" placeholder="${esc(ph)}"><button class="btn btn-ghost btn-sm" data-caddb="${path}">Add</button></div>`;
}
function costStrip() {
  const p = SE.plan;
  return `<div class="se-cost"><b>${p.queries}</b> requests per fetch · <b>${mins(p.secs)}</b><span class="muted"> · more titles and boards mean a longer fetch</span></div>`;
}
function boardRow(b) {
  const l = b.last, pr = SE.probe[b.id];
  const stat = b.kind === "company" ? `<span class="muted">${b.companies} companies${b.companies ? "" : " · add some in Companies"}</span>`
    : l ? (l.errors && !l.found ? `<span class="se-bad" title="${esc(l.error)}">Failed last run</span>` : `<span class="muted">Last run: ${l.found} found · ${l.new} new${l.errors ? ` · ${l.errors} errors` : ""}</span>`)
    : '<span class="muted">Not run yet</span>';
  return `<div class="se-board ${b.on ? "on" : ""}"><label class="se-sw"><input type="checkbox" data-board="${b.id}" ${b.on ? "checked" : ""}><i></i></label>
    <div class="se-bt"><b>${esc(b.label)} <em>${KIND[b.kind]}</em></b><span>${esc(b.note)}</span>${stat}
      ${pr ? `<div class="se-probe ${pr.ok ? "" : "bad"}">${pr.busy ? "Trying one query…" : pr.ok ? `Worked: ${pr.found} found in ${Math.round(pr.ms / 1000)} s${pr.sample.length ? " · " + esc(pr.sample.join(" · ")) : ""}` : esc(pr.error)}</div>` : ""}</div>
    <button class="btn btn-ghost btn-xs" data-probe="${b.id}" ${pr && pr.busy ? "disabled" : ""}>Test</button></div>`;
}
function boardsTab() {
  const rows = SE.data.boards.map((b) => ({ ...b, on: b.kind === "company" ? !(SE.draft.ats_off || []).includes(b.id) : (SE.draft.sites || []).includes(b.id) }));
  return `<section class="pm-card"><p class="pm-ct">Where to look</p><p class="pm-cs">Switch boards on or off. Test tries one query and saves nothing.</p>
    ${rows.map(boardRow).join("")}
    ${SE.data.soon.map((s) => `<div class="se-board soon"><label class="se-sw"><input type="checkbox" disabled><i></i></label><div class="se-bt"><b>${esc(s.label)} <em>Coming later</em></b><span>${esc(s.note)}</span></div></div>`).join("")}</section>
    ${costStrip()}`;
}
function targetsTab() {
  const d = SE.draft;
  const num = (label, key, lo, hi) => `<label class="pf"><span>${label}</span><input type="number" min="${lo}" max="${hi}" data-n="${key}" value="${d[key] ?? ""}"></label>`;
  const fresh = FRESH.some((f) => f[0] === d.hours_old) ? FRESH : [...FRESH, [d.hours_old, `${d.hours_old} hours`]];
  return `<section class="pm-card"><p class="pm-ct">What to search for</p><p class="pm-cs">Each title is searched on every job site. Every extra title adds requests.</p>${chipsEd("titles", "Add a job title, then press Enter")}</section>
  <section class="pm-card"><p class="pm-ct">Where you would work</p><p class="pm-cs">A job whose place matches none of these is dropped. Remote roles open to India always pass.</p>${chipsEd("locations", "Add a city or country")}</section>
  <section class="pm-card"><p class="pm-ct">Title filters</p><p class="pm-cs">Applied at fetch time. A job that fails them is dropped and never stored, so keep them as wide as you can.</p>
    <div class="pm-grp">Title must include one of</div>${chipsEd("title_include", "Add a word, e.g. Backend")}
    <div class="pm-grp">Title must not contain</div>${chipsEd("title_exclude", "Add a word to avoid, e.g. intern", { bad: true })}</section>
  <section class="pm-card"><p class="pm-ct">How much to fetch</p><p class="pm-cs">Years tolerance: how many years above your experience a job may ask before it moves to the danger zone.</p>
    ${d.indeed ? `<p class="pm-cs">Indeed has its own settings: ${d.indeed.results_per_query} results per query, last ${Math.round(d.indeed.hours_old / 24)} days${(d.indeed.extra_titles || []).length ? `, also searches ${esc(d.indeed.extra_titles.join(", "))}` : ""}. Change them under <code>indeed</code> in targets.json.</p>` : ""}
    <div class="pf-grid">${num("Years tolerance", "years_tolerance", 0, 10)}${num("Results per query", "results_per_query", 1, 50)}
    <label class="pf"><span>Read alert emails from the last (days)</span><input type="number" min="1" max="90" data-n="alert_days" value="${d.alert_days ?? 14}"></label>
    <label class="pf"><span>Posted within</span><select data-n="hours_old">${fresh.map(([v, n]) => `<option value="${v}" ${d.hours_old === v ? "selected" : ""}>${n}</option>`).join("")}</select></label></div></section>
  <section class="pm-card"><p class="pm-ct">Apply to jobs already fetched</p><p class="pm-cs">Saving changes only affects the next fetch. This runs your current filters over the jobs you already have. Nothing is deleted, jobs that no longer match move to Gated out. No network or AI is used.</p>
    <button class="btn btn-ghost btn-sm" id="se-reapply" ${SE.dirty ? "disabled" : ""}>${SE.dirty ? "Save first" : "Re-apply filters now"}</button></section>${costStrip()}`;
}
function companiesTab() {
  const wl = SE.draft.ats_watchlist || {}, off = SE.draft.ats_off || [];
  const names = { greenhouse: "Greenhouse", lever: "Lever", ashby: "Ashby" };
  return `<p class="hint" style="margin-bottom:12px">Add a company by its id in its careers link, e.g. <code>boards.greenhouse.io/gitlab</code> gives <b>gitlab</b>, <code>jobs.lever.co/paytm</code> gives <b>paytm</b>.</p>
    ${["greenhouse", "lever", "ashby"].map((k) => `<section class="pm-card"><p class="pm-ct">${names[k]} <span class="muted">· ${(wl[k] || []).length} companies${off.includes(k) ? " · switched off in Boards" : ""}</span></p>${chipsEd(`ats_watchlist.${k}`, "Add a company id")}</section>`).join("")}${costStrip()}`;
}
function searchHtml() {
  if (!SE.draft) return '<div class="empty">Loading...</div>';
  const body = SE.tab === "targets" ? targetsTab() : SE.tab === "companies" ? companiesTab() : boardsTab();
  return `<div class="pm"><div class="page-head" style="padding-left:0"><h1>Search setup</h1><span class="muted">What to fetch and from where. The next fetch uses what you save here.</span></div>
    <div class="pm-tabs">${STABS.map(([k, n]) => `<button class="pm-tab ${SE.tab === k ? "on" : ""}" data-stab="${k}">${n}</button>`).join("")}</div>${body}
    <div class="pm-save"><span class="pm-m ${SE.msg.startsWith("!") ? "err" : ""}" id="se-msg">${SE.msg ? esc(SE.msg.replace(/^!/, "")) : SE.dirty ? "Unsaved changes" : "All changes saved"}</span><button class="btn btn-green" id="se-save" ${SE.dirty ? "" : "disabled"}>Save</button></div></div>`;
}
function paintSearch() { if (parseHash().route === "search") { const y = window.scrollY; $("page").innerHTML = searchHtml(); searchWire(); window.scrollTo(0, y); } }
function changed() {
  SE.dirty = true; SE.msg = ""; const m = $("se-msg"); if (m) { m.className = "pm-m"; m.textContent = "Unsaved changes"; } if ($("se-save")) $("se-save").disabled = false;
  clearTimeout(SE.t);
  SE.t = setTimeout(async () => {  // live cost preview from the unsaved draft
    try { const r = await api("/api/targets/plan", { data: SE.draft }); if (r.ok) { SE.plan = r.plan; const c = document.querySelector(".se-cost"); if (c) c.outerHTML = costStrip(); } } catch (e) { /* preview only */ }
  }, 350);
}
function searchWire() {
  const again = () => { changed(); paintSearch(); };
  document.querySelectorAll("[data-stab]").forEach((b) => (b.onclick = () => { SE.tab = b.dataset.stab; history.replaceState(null, "", "#search?tab=" + SE.tab); paintSearch(); }));
  document.querySelectorAll("[data-board]").forEach((c) => (c.onchange = () => {
    const id = c.dataset.board, ats = ["greenhouse", "lever", "ashby"].includes(id), key = ats ? "ats_off" : "sites", list = SE.draft[key] || [];
    SE.draft[key] = ats ? (c.checked ? list.filter((x) => x !== id) : [...list, id]) : (c.checked ? [...list, id] : list.filter((x) => x !== id));
    again();
  }));
  document.querySelectorAll("[data-probe]").forEach((b) => (b.onclick = async () => {
    const id = b.dataset.probe; SE.probe[id] = { busy: true }; paintSearch();
    try { SE.probe[id] = await api("/api/targets/probe", { board: id }); } catch (e) { SE.probe[id] = { ok: false, error: e.message }; }
    paintSearch();
  }));
  const add = (path, inp) => { const v = inp.value.replace(/,$/, "").trim(); if (!v) return; const a = getP(SE.draft, path) || []; if (!a.some((x) => x.toLowerCase() === v.toLowerCase())) { setP(SE.draft, path, [...a, v]); again(); const n = document.querySelector(`[data-cadd="${path}"]`); if (n) n.focus(); } };
  document.querySelectorAll("[data-cadd]").forEach((i) => (i.onkeydown = (e) => { if (e.key === "Enter" || e.key === ",") { e.preventDefault(); add(i.dataset.cadd, i); } }));
  document.querySelectorAll("[data-caddb]").forEach((b) => (b.onclick = () => add(b.dataset.caddb, document.querySelector(`[data-cadd="${b.dataset.caddb}"]`))));
  document.querySelectorAll("[data-crm]").forEach((b) => (b.onclick = () => { const p = b.dataset.crm.split("."), n = Number(p.pop()), path = p.join("."); getP(SE.draft, path).splice(n, 1); again(); }));
  document.querySelectorAll("[data-n]").forEach((i) => (i.onchange = () => { SE.draft[i.dataset.n] = Number(i.value); changed(); }));
  if ($("se-reapply")) $("se-reapply").onclick = async () => {
    if (!confirm("Run your saved filters over the jobs you already have? Nothing is deleted.")) return;
    const r = await api("/api/targets/reapply", {}); const c = r.counts || {};
    toast(`Done: ${c.pass || 0} pass, ${c.stretch || 0} danger zone, ${c.fail || 0} gated out.`); refreshHome();
  };
  $("se-save").onclick = async () => {
    $("se-save").disabled = true; $("se-msg").textContent = "Saving…";
    try {
      const r = await api("/api/targets/save", { data: SE.draft });
      if (!r.ok) { SE.msg = "!" + r.error; $("se-msg").className = "pm-m err"; $("se-msg").textContent = r.error; $("se-save").disabled = false; return; }
      SE.data = r; SE.draft = JSON.parse(JSON.stringify(r.targets)); SE.plan = r.plan; SE.dirty = false; SE.msg = "Saved. The next fetch uses this."; toast("Search setup saved"); paintSearch();
    } catch (e) { SE.msg = "!" + e.message; paintSearch(); }
  };
}
window.addEventListener("beforeunload", (e) => { if (SE.dirty) { e.preventDefault(); e.returnValue = ""; } });
PAGES.search = { load: searchLoad, html: searchHtml, wire: searchWire };
