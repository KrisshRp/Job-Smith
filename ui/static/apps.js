/* Applications page: one table for everything you liked (queue -> text -> CV -> applied -> reply). Details open in the right panel. */
const A = { data: null, sync: null };

async function appsLoad(params) {
  if (params && params.f) S.apps.f = params.f;
  A.data = await api("/api/apps" + q({ f: S.apps.f, page: S.apps.page, size: S.apps.size }));
  S.apps.page = A.data.page;
  A.sync = (await api("/api/mail" + q({}))).sync;
  S.nav = { keys: A.data.rows.map((r) => r.key), reload: appsRefresh };
}
async function appsRefresh() {
  await appsLoad();
  $("page").innerHTML = appsHtml(); appsWire(); drawerSync();
}
// 4-step tracker: Text -> CV -> Applied -> Reply. done / active / wait / bad
function stepper(r) {
  const text = r.status === "ready" || r.status === "applied" ? "done" : r.status === "failed" ? "bad" : r.status === "generating" ? "active" : "wait";
  const cv = r.cv_open_url ? "done" : r.cv_status === "failed" ? "bad" : r.cv_status === "waiting" ? "warn" : text === "done" ? "wait" : "off";
  const ap = r.applied ? "done" : text === "done" ? "active" : "off";
  const rp = r.replies ? (r.hot ? "hot" : "done") : r.applied ? "wait" : "off";
  const st = [["Text", text], ["CV", cv], ["Applied", ap], ["Reply", rp]];
  return `<div class="trk">${st.map(([n, s], i) => `<span class="tk ${s}" title="${n}: ${s === "off" ? "not yet" : s}">${i ? '<i class="tkb"></i>' : ""}<b></b><em>${n}</em></span>`).join("")}</div>`;
}
function appsActions(r) {
  const link = safeUrl(r.apply_url);
  return r.status === "ready" && !r.applied ? iconBtn("send", "Open apply page", { tone: "green", href: link }) + iconBtn("done", "Mark applied", { attrs: `data-applied="${esc(r.key)}"` })
    : r.status === "failed" ? iconBtn("refresh", "Retry", { tone: "red", attrs: `data-regen="${esc(r.key)}"` }) : "";
}
function appsRow(r) {
  return `<tr data-open="${esc(r.key)}" class="${r.hot ? "hotrow" : ""}">
    <td class="c-role"><span class="t">${esc(trunc(r.title, 60))}${r.dead ? ` <span class="ri-s bad" title="Closed by you">${ico("ban")}</span>` : ""}</span><span class="s">${esc(r.company)} · ${esc(trunc(r.location, 36))} ${rowIcons(r)}</span></td>
    <td class="c-prog">${stepper(r)}</td>
    <td class="c-rep">${r.reply ? mailBadge(r.reply) : r.replies ? '<span class="badge">reply</span>' : '<span class="muted">-</span>'}</td>
    <td class="c-act">${appsActions(r)}</td></tr>`;
}
function appsRowCompact(r) {  // half-width card on Home: title and company, progress beside them, a red Retry instead of progress when it failed
  const prog = r.status === "failed" ? iconBtn("refresh", "Retry: " + (r.error || "failed"), { tone: "red", attrs: `data-regen="${esc(r.key)}"` }) : stepper(r);
  return `<tr data-open="${esc(r.key)}" class="${r.hot ? "hotrow" : ""}">
    <td class="c-role"><span class="t">${esc(trunc(r.title, 46))}${r.dead ? ` <span class="ri-s bad" title="Closed by you">${ico("ban")}</span>` : ""}</span><span class="s">${esc(r.company)} ${rowIcons(r)}${r.reply ? " · " : ""}${r.reply ? mailBadge(r.reply) : ""}</span></td>
    <td class="c-prog">${prog}</td></tr>`;
}
function appsHtml() {
  const d = A.data, run = A.sync && A.sync.status === "running";
  const lab = d.labels, segs = [["offer", COL.green], ["interview", COL.blue], ["assessment", COL.violet], ["rejected", COL.red], ["viewed", COL.amber], ["acknowledged", COL.grey]]
    .map(([k, c]) => ({ v: lab[k] || 0, color: c, label: MAIL_LABEL[k][0] }));
  const note = A.sync && A.sync.status === "error" ? A.sync.message : A.sync && A.sync.result ? `Checked: ${A.sync.result.matched} mails matched your jobs${A.sync.result.applied ? `, ${A.sync.result.applied} marked applied` : ""}.`
    : d.last_run ? `Last checked ${esc(d.last_run.replace("T", " "))}` : "Not checked yet";
  return `<div class="page-head"><h1>Applications</h1><span class="muted">Everything you liked, from queue to reply. Click a row for the CV, letter, email and replies.</span></div>
  <section class="card strip">
    <div class="strip-main"><button class="btn btn-green" id="m-sync" ${run ? "disabled" : ""}>${run ? "Checking Gmail…" : "Check Gmail"}</button>
      <div><b>${d.hot ? d.hot + " reply" + (d.hot > 1 ? " needs" : "s need") + " your attention" : "No replies need attention"}</b><div class="hint">${note}. Reads only sender, subject and a short preview.</div></div></div>
    <div class="strip-chart">${donut(segs, { size: 64, thick: 9, big: String(segs.reduce((a, x) => a + x.v, 0)) })}<div class="legend col">${segs.filter((s) => s.v).map((s) => `<span><i style="background:${s.color}"></i>${s.label} <b>${s.v}</b></span>`).join("") || '<span class="muted">no replies yet</span>'}</div></div>
  </section>
  <section class="card">
    <div class="card-label"><div class="chips">${d.filters.map(([k, n]) => `<button class="chip ${k === d.filter ? "active" : ""}" data-f="${k}">${n} <span class="count">${d.counts[k]}</span></button>`).join("")}</div></div>
    <div class="table-scroll wide"><table class="tbl"><thead><tr><th>Job</th><th>Progress</th><th>Reply</th><th></th></tr></thead><tbody>${d.rows.map(appsRow).join("")}</tbody></table>
      ${d.rows.length ? "" : `<div class="empty-job"><b>${d.filter === "all" ? "Nothing liked yet" : "Nothing here"}</b><p class="muted">${d.filter === "all" ? "Like a job on Swipe or Jobs and it appears here, with its CV and letter." : "Pick another filter."}</p>${d.filter === "all" ? '<a class="btn btn-green btn-sm" href="#swipe">Go to Swipe</a>' : ""}</div>`}</div>
    ${d.total ? tblFoot(d) : ""}
  </section>`;
}
function appsWire() {
  document.querySelectorAll("[data-f]").forEach((b) => (b.onclick = () => { S.apps.f = b.dataset.f; S.apps.page = 1; history.replaceState(null, "", "#apps?f=" + b.dataset.f); appsRefresh(); }));
  document.querySelectorAll("[data-pg]").forEach((b) => (b.onclick = () => { S.apps.page = Number(b.dataset.pg); appsRefresh(); $("page").scrollIntoView(); }));
  if ($("f-size")) $("f-size").onchange = (e) => { S.apps.size = Number(e.target.value); S.apps.page = 1; store.set("apps-size", e.target.value); appsRefresh(); };
  document.querySelectorAll("[data-applied]").forEach((b) => (b.onclick = async () => { await api("/api/mark", { key: b.dataset.applied, mark: "applied" }); toast("Marked applied"); refreshHome(); appsRefresh(); }));
  document.querySelectorAll("[data-regen]").forEach((b) => (b.onclick = async () => { b.disabled = true; await api("/api/gen/retry", { key: b.dataset.regen }); toast("Regenerating…"); refreshHome(); appsRefresh(); pollApps(); }));
  if ($("m-sync")) $("m-sync").onclick = async () => { await api("/api/mail/sync", {}); await appsRefresh(); pollApps(); };
  if (A.sync && A.sync.status === "running" || (A.data.rows.some((r) => r.status === "queued" || r.status === "generating"))) pollApps();
}
function pollApps() {
  clearInterval(S.polling);
  S.polling = setInterval(async () => {
    if (parseHash().route !== "apps") return clearInterval(S.polling);
    await appsRefresh(); refreshHome();
    const busy = (A.sync && A.sync.status === "running") || A.data.rows.some((r) => r.status === "queued" || r.status === "generating");
    if (!busy) { clearInterval(S.polling); drawerReload(); }
  }, 2500);
}
PAGES.apps = { load: appsLoad, html: appsHtml, wire: appsWire };
