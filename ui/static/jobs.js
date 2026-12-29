/* Jobs page: tabs, filters, paged table, like / skip per row, bulk like, posting in the right-hand panel. */
const J = { data: null };
function saveJobsView() { const { tab, size, sort, fresh } = S.jobs; store.set("jobs-view", JSON.stringify({ tab, size, sort, fresh })); }

async function jobsLoad() {
  const s = S.jobs;
  J.data = await api("/api/jobs" + q({ tab: s.tab, q: s.q, src: s.src, fresh: s.fresh, sort: s.sort, page: s.page, size: s.size, weak: s.weak ? 1 : 0 }));
  S.jobs.page = J.data.page;
  S.nav = { keys: J.data.rows.map((r) => r.key), reload: jobsRefresh };
}
async function jobsRefresh() {  // re-fetch the table without losing the search box focus
  const keep = document.activeElement && document.activeElement.id === "f-q" ? document.activeElement.selectionStart : null;
  await jobsLoad();
  $("page").innerHTML = jobsHtml(); jobsWire();
  if (keep !== null && $("f-q")) { $("f-q").focus(); $("f-q").setSelectionRange(keep, keep); }
  drawerSync();
}

function jobsRow(r) {
  const open = r.mark === "" && r.gate !== "fail";
  const acts = r.gate === "fail" ? "" : r.mark ? iconBtn("undo", "Undo", { attrs: `data-undo="${esc(r.key)}"` })
    : `<button class="act no" data-skip="${esc(r.key)}" title="Skip (S)"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
       <button class="act yes" data-like="${esc(r.key)}" title="${r.gate === "stretch" ? "Add to watchlist" : "Like and make CV (L)"}"><svg viewBox="0 0 24 24"><path d="M5 12l5 5 9-10"/></svg></button>`;
  return `<tr data-open="${esc(r.key)}" class="${S.sel.has(r.key) ? "picked" : ""}">
    <td class="c-sel">${open && r.gate === "pass" ? `<input type="checkbox" data-sel="${esc(r.key)}" ${S.sel.has(r.key) ? "checked" : ""}>` : ""}</td>
    <td class="c-score">${r.score === null ? '<span class="muted">-</span>' : ring(r.score, scClass(r))}</td>
    <td class="c-role"><a class="t" href="${esc(safeUrl(r.url))}" target="_blank" rel="noopener noreferrer" title="Open the job page">${esc(trunc(r.title, 70))}</a><span class="s">${esc(r.company)} · ${esc(trunc(r.location, 40))} ${modeMark(r.mode)}${rowIcons(r)}</span></td>
    <td class="c-age">${freshBadge(r)} <span class="muted">${ageText(r)}</span></td>
    <td class="c-st">${STATUS_PILL(r)}</td><td class="c-act">${acts}</td></tr>`;
}
function jobsHtml() {
  const d = J.data, s = S.jobs;
  const sel = [...S.sel].filter((k) => d.rows.some((r) => r.key === k));
  const selOpts = (arr, cur) => arr.map(([v, l]) => `<option value="${v}" ${String(cur) === String(v) ? "selected" : ""}>${l}</option>`).join("");
  return `<div class="page-head"><h1>Jobs</h1><span class="muted">Click a row to read the posting. ✓ likes and starts the CV, ✗ skips.</span></div>
  <section class="card">
    <div class="card-label"><div class="chips">${d.tabs.map(([k, n]) => `<button class="chip ${k === s.tab ? "active" : ""}" data-tab="${k}">${n} <span class="count">${d.counts[k]}</span></button>`).join("")}</div></div>
    <div class="toolbar">
      <input type="search" id="f-q" placeholder="Search title, company, location" value="${esc(s.q)}">
      <select id="f-src"><option value="">All sources</option>${d.sources.map((x) => `<option ${x === s.src ? "selected" : ""}>${esc(x)}</option>`).join("")}</select>
      <select id="f-fresh">${selOpts([["", "Any age"], ["3", "Last 3 days"], ["7", "Last 7 days"]], s.fresh)}</select>
      <select id="f-sort">${selOpts([["score", "Best score first"], ["new", "Newest first"]], s.sort)}</select>
      ${s.tab === "apply" || s.tab === "danger" ? `<label><input type="checkbox" id="f-weak" ${s.weak ? "checked" : ""}> weak matches too</label>` : ""}
      <span class="spacer"></span>${sel.length ? `<button class="btn btn-green btn-sm" id="bulk">Like ${sel.length} · make CVs</button>` : ""}
    </div>
    <div class="table-scroll wide"><table id="jobs-table" class="tbl"><thead><tr><th></th><th>Match</th><th>Role</th><th>Posted</th><th>Status</th><th></th></tr></thead>
      <tbody>${d.rows.map(jobsRow).join("")}</tbody></table>${d.rows.length ? "" : `<div class="empty">Nothing here${s.q || s.src || s.fresh ? ' with these filters. <button class="btn btn-ghost btn-sm" id="f-clear">Clear filters</button>' : ". Try another tab."}</div>`}</div>
    ${tblFoot(d)}
  </section>`;
}
async function jobsDo(key, kind) {
  const r = J.data.rows.find((x) => x.key === key);
  await decide(key, kind, r ? r.title : key);
  await jobsRefresh();
}
function jobsWire() {
  const s = S.jobs, again = () => { saveJobsView(); jobsRefresh(); };
  document.querySelectorAll("[data-tab]").forEach((b) => (b.onclick = () => { s.tab = b.dataset.tab; s.page = 1; S.sel.clear(); again(); }));
  let t; $("f-q").oninput = (e) => { s.q = e.target.value; s.page = 1; clearTimeout(t); t = setTimeout(again, 250); };
  if ($("f-clear")) $("f-clear").onclick = () => { s.q = ""; s.src = ""; s.fresh = ""; s.page = 1; again(); };
  $("f-src").onchange = (e) => { s.src = e.target.value; s.page = 1; again(); };
  $("f-fresh").onchange = (e) => { s.fresh = e.target.value; s.page = 1; again(); };
  $("f-sort").onchange = (e) => { s.sort = e.target.value; again(); };
  $("f-size").onchange = (e) => { s.size = Number(e.target.value); s.page = 1; again(); };
  if ($("f-weak")) $("f-weak").onchange = (e) => { s.weak = e.target.checked; s.page = 1; again(); };
  document.querySelectorAll("[data-pg]").forEach((b) => (b.onclick = () => { s.page = Number(b.dataset.pg); again(); $("page").scrollIntoView(); }));
  document.querySelectorAll("[data-like]").forEach((b) => (b.onclick = () => jobsDo(b.dataset.like, "like")));
  document.querySelectorAll("[data-skip]").forEach((b) => (b.onclick = () => jobsDo(b.dataset.skip, "skip")));
  document.querySelectorAll("[data-undo]").forEach((b) => (b.onclick = async () => { await api("/api/unmark", { key: b.dataset.undo }); toast("Restored"); refreshHome(); jobsRefresh(); }));
  document.querySelectorAll("[data-sel]").forEach((b) => (b.onchange = () => { b.checked ? S.sel.add(b.dataset.sel) : S.sel.delete(b.dataset.sel); jobsRefresh(); }));
  if ($("bulk")) $("bulk").onclick = bulkLike;
}
async function bulkLike() {
  const keys = [...S.sel].slice(0, 10);
  $("bulk").disabled = true;
  const r = await api("/api/swipe/many", { keys, decision: "like" });
  S.sel.clear(); refreshHome();
  toast(`Liked ${r.done}. CVs and letters are being written.`, async () => { for (const k of keys) await api("/api/unmark", { key: k }); refreshHome(); jobsRefresh(); });
  jobsRefresh();
}
function jobsKey(e) {  // table keyboard: J / K move the open panel, Enter opens the first row, L / S act on the selected row
  if (!J.data || !J.data.rows.length) return;
  if (e.key === "Enter" || e.key === "j" || e.key === "k") { const ks = S.nav.keys; if (!P.open) { openJob(ks[0]); e.preventDefault(); } }
}
PAGES.jobs = { load: jobsLoad, html: jobsHtml, wire: jobsWire, key: jobsKey };
