/* Home: the control room. Next actions, the fetch strip, top picks you can send straight to CV making, the animated queue,
   recent applications and a few charts. Everything opens in the shared right-hand panel. */
const H = { last: "", wasActive: false };
const LANES = [["queued", "Queued"], ["writing", "Writing"], ["ready", "Letter ready"], ["done", "CV done"]];
const NEXT_ICON = { replies: "M3 7l9 6 9-6M3 5h18v14H3z", send: "M4 12l16-8-6 16-3-7z", swipe: "M5 12l5 5 9-10", failed: "M12 8v5M12 17h.01M4 20h16L12 4z", fetch: "M12 3v12M7 10l5 5 5-5M4 20h16" };

async function homeLoad() {
  await refreshHome();
  const a = await api("/api/apps" + q({ f: "action" }));  // ready to send and failed: what needs you (converted ones, with an interview or offer, are under Applications)
  H.recent = a.rows.slice(0, S.home.picks.length || 8);  // as many rows as Top picks
  H.actionTotal = a.counts.action; H.appsTotal = a.counts.all;
  S.nav = { keys: S.home.picks.map((p) => p.key), reload: homeReload };
}
async function homeReload() {
  await homeLoad();
  paintHome();
}
function paintHome() {
  const sig = JSON.stringify([S.home, H.recent, [...S.sel]]);
  if (sig === H.last) return;
  H.last = sig;
  const page = $("page");
  flip(page, ".chipq", () => { page.innerHTML = homeHtml(); });
  homeWire(); drawerSync();
}

function fetchStrip(f) {
  const run = f.run, busy = f.active;
  const frac = run && run.total ? run.done / run.total : 0;
  const stage = { fetching: "Fetching boards", saving: "Saving results", scoring: "Scoring", done: "Done" }[run ? run.stage : "done"];
  const plats = run ? run.platforms : [];
  const segs = run ? [{ v: run.new, color: COL.green, label: "New" }, { v: run.merged, color: COL.blue, label: "Duplicates" }, { v: run.dropped, color: COL.grey, label: "Dropped" }] : [];
  const statusLine = busy ? `<b>${stage}</b> · ${run ? run.done : 0}/${run ? run.total : "?"} queries`
    : run ? `<b>Last fetch ${esc(run.ago || "")}</b> · ${run.status === "cancelled" ? "cancelled" : run.status === "failed" ? "failed" : "done"}` : "<b>No fetch yet</b>";
  return `<section class="card fetchstrip">
    <div class="fs-act"><button class="btn ${busy ? "btn-ghost" : "btn-green"} btn-lg" id="fs-go">${busy ? "Cancel fetch" : "Fetch jobs"}</button>
      <span class="hint">${busy ? "Saves everything together when done." : "Queries every board, then scores. No AI."}</span></div>
    <div class="fs-mid"><div class="fs-line">${statusLine}${run && run.errors ? ` <span class="pill-s bad">${run.errors} error${run.errors > 1 ? "s" : ""}</span>` : ""}</div>
      ${busy ? progress(frac) : ""}
      ${plats.length ? `<div class="plats">${stacked(plats)}<div class="plat-list">${plats.map((p, i) => `<span><i style="background:${PLAT_COL[i % PLAT_COL.length]}"></i>${esc(p.platform)} <b>${p.found}</b>${p.errors ? `<em class="err" title="${esc(p.last_error)}"> !</em>` : ""}</span>`).join("")}</div></div>` : ""}
      ${run ? '<a href="#" class="link" id="fs-details">Run details</a>' : ""}</div>
    <div class="fs-chart">${run ? donut(segs, { size: 92, thick: 12, big: String(run.found), small: "found" }) : ""}${run ? `<div class="legend col">${segs.map((s) => `<span><i style="background:${s.color}"></i>${s.label} <b>${s.v}</b></span>`).join("")}</div>` : ""}</div>
  </section>`;
}
function picksCard(h) {
  const sel = h.picks.filter((p) => S.sel.has(p.key));
  return `<section class="card"><div class="card-label">Top picks <span class="count">${h.picks_total}</span><span class="spacer"></span>
      ${sel.length ? `<button class="btn btn-green btn-xs" id="pk-bulk">Queue ${sel.length} for CV</button>` : ""}<a class="link" href="#swipe">Swipe through all →</a></div>
    ${h.picks.length ? `<table class="tbl compact"><tbody>${h.picks.map((r) => `<tr data-open="${esc(r.key)}" class="${S.sel.has(r.key) ? "picked" : ""}">
      <td class="c-sel"><input type="checkbox" data-sel="${esc(r.key)}" ${S.sel.has(r.key) ? "checked" : ""}></td><td class="c-score">${ring(r.score, scClass(r), 36)}</td>
      <td class="c-role"><span class="t">${esc(trunc(r.title, 52))}</span><span class="s">${esc(r.company)} · ${esc(trunc(r.location, 24))} ${rowIcons(r)} · ${ageText(r)}${freshBadge(r)}</span></td>
      <td class="c-act"><button class="act no" data-skip="${esc(r.key)}" title="Skip"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
        <button class="act yes" data-like="${esc(r.key)}" title="Like and queue the CV"><svg viewBox="0 0 24 24"><path d="M5 12l5 5 9-10"/></svg></button></td></tr>`).join("")}</tbody></table>`
      : `<div class="empty-job"><b>No good matches waiting</b><p class="muted">${h.apps.total ? "You are all caught up. Fetch new jobs when you are ready." : "Fetch jobs to get started."}</p></div>`}
  </section>`;
}
function queueCard(h) {
  const L = h.lanes, any = LANES.some(([k]) => L[k].length);
  return `<section class="card"><div class="card-label">Application queue <span class="count">${L.queued.length + L.writing.length}</span><a class="link spacer-l" href="#apps">All applications →</a></div>
    <div class="lanes">${LANES.map(([k, n]) => `<div class="lane ${k}"><div class="lane-h">${n}</div><div class="lane-n">${L[k].length}</div>
      ${k === "done" ? "" : L[k].slice(0, 3).map((it) => `<button class="chipq ${k}" data-key="${esc(it.key)}" data-qk="${esc(it.key)}" title="${esc(it.title)}"><b>${esc(trunc(it.company, 14))}</b>${k === "writing" ? '<i class="shimmer"></i>' : ""}</button>`).join("")}
      ${k !== "done" && L[k].length > 3 ? `<span class="muted more">+${L[k].length - 3} more</span>` : ""}</div>`).join("")}</div>
    ${any ? "" : '<div class="hint center">Like a job and watch it move from Queued to CV done.</div>'}</section>`;
}
function recentCard() {
  const rows = H.recent || [];
  const more = (H.actionTotal || 0) - rows.length;
  return `<section class="card"><div class="card-label">Needs action <span class="count">${H.actionTotal || 0}</span><a class="link spacer-l" href="#apps?f=action">${more > 0 ? `+${more} more · ` : ""}All ${H.appsTotal || 0} applications →</a></div>
    ${rows.length ? `<table class="tbl compact"><tbody>${rows.map(appsRowCompact).join("")}</tbody></table>`
      : H.appsTotal ? '<div class="empty-job"><b>Nothing needs action</b><p class="muted">Nothing is ready to send and nothing failed. Your applications are all in progress.</p></div>'
      : '<div class="empty-job"><b>Nothing liked yet</b><p class="muted">Your liked jobs show up here with their CV and reply status.</p></div>'}</section>`;
}
function kpi(cls, icon, label, val, unit, go) {
  return `<button class="kp ${cls}" ${go ? `data-go="${esc(go)}"` : ""}><span class="kp-l">${icon ? `<svg viewBox="0 0 24 24"><path d="${icon}"/></svg>` : ""}${esc(label)}</span><span class="kp-v">${val}<small>${esc(unit)}</small></span>${go ? "<i>›</i>" : ""}</button>`;
}
function trendCard(h) {
  const ap = h.perday.reduce((a, p) => a + p[2], 0), st = h.stats, c = h.counts, d = st.week - st.prev_week;
  const delta = d === 0 ? "same as last week" : `${d > 0 ? "up" : "down"} ${Math.abs(d)} vs last week`;
  return `<section class="card"><div class="card-label">Your activity <span class="count">${ap} applied · ${S.days} days</span><span class="spacer"></span>
      <span class="seg">${[7, 14, 30].map((n) => `<button class="${S.days === n ? "on" : ""}" data-days="${n}">${n}d</button>`).join("")}</span></div>
    ${activityBars(h.perday)}
    <div class="legend"><span><i style="background:var(--green)"></i>Applied</span><span><i style="background:var(--amber)"></i>Shortlisted</span><span><i class="ln"></i>7-day average (applied)</span><span class="muted">hover a day for the numbers</span></div>
    <div class="kps">
      ${kpi("", "", "This week", st.week, "applied", "apps?f=applied")}
      ${kpi("", "", "Daily average", st.avg, "a day", "apps?f=applied")}
      ${kpi("send", NEXT_ICON.send, "Ready to send", c.ready, "applications", "apps?f=ready")}
      ${kpi("swipe", NEXT_ICON.swipe, "Waiting for you", c.swipe, "good matches", "swipe")}
      ${kpi(c.failed ? "fail" : "", NEXT_ICON.failed, "Failed", c.failed, "retry", "apps?f=failed")}
    </div><div class="hint kp-note">${delta}</div></section>`;
}
function chartsRow(h) {
  const b = h.bands, segs = [{ v: b.strong, color: COL.green, label: "Strong 75+" }, { v: b.good, color: COL.blue, label: "Good 60–74" }, { v: b.weak, color: COL.grey, label: "Weak" }, { v: b.danger, color: COL.amber, label: "Danger zone" }];
  const l = h.learn;
  return `<div class="charts">
    <section class="card"><div class="card-label">Matches waiting</div><div class="cc">${donut(segs, { size: 112, thick: 14, big: String(segs.reduce((a, s) => a + s.v, 0)), small: "open" })}${legend(segs)}</div>
      <div class="hint">Model ${esc(l.model)} · ${l.swipes} swipes${l.cv_accuracy != null ? ` · predicts ${Math.round(l.cv_accuracy * 100)}% of your choices` : l.swipes < 20 ? ` · learning starts after ${20 - l.swipes} more` : ""}</div></section>
    <section class="card"><div class="card-label">Pipeline</div>${funnelBars(h.funnel)}</section>
    ${queueCard(h)}</div>`;
}
function homeHtml() {
  const h = S.home;
  const rest = h.next.filter((n) => n.kind === "fetch");  // the actions live in the activity card; Home only shows what needs action
  const next = rest.length ? `<div class="nexts">${rest.map((n) => `<button class="next ${n.kind}" data-go="${esc(n.go)}" data-kind="${n.kind}"><svg viewBox="0 0 24 24"><path d="${NEXT_ICON[n.kind]}"/></svg><span>${esc(n.text)}</span><i>›</i></button>`).join("")}</div>`
    : "";
  return `<div class="page-head"><h1>Home</h1><span class="muted">${esc(S.profile)} · what needs you next, at a glance</span></div>
    ${next}${trendCard(h)}${fetchStrip(h.fetch)}
    <div class="home-grid">${picksCard(h)}${recentCard()}</div>
    ${chartsRow(h)}`;
}
async function fetchToggle() {
  if (S.home.fetch.active) { await api("/api/fetch/cancel", {}); toast("Cancelling after the current query"); }
  else { await api("/api/fetch/start", {}); toast("Fetching. You can leave this page; it keeps running."); }
  await homeReload(); homePoll();
}
function homeWire() {
  document.querySelectorAll("[data-days]").forEach((b) => (b.onclick = async () => { S.days = Number(b.dataset.days); store.set("home-days", String(S.days)); await refreshHome(); H.last = ""; paintHome(); }));
  if ($("fs-go")) $("fs-go").onclick = fetchToggle;
  if ($("fs-details")) $("fs-details").onclick = (e) => { e.preventDefault(); runDetails(); };
  document.querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => (b.dataset.kind === "fetch" ? fetchToggle() : go(b.dataset.go))));
  document.querySelectorAll("[data-qk]").forEach((b) => (b.onclick = () => openJob(b.dataset.qk, "kit")));
  document.querySelectorAll("[data-like]").forEach((b) => (b.onclick = async () => { await decide(b.dataset.like, "like", (S.home.picks.find((p) => p.key === b.dataset.like) || {}).title || ""); await homeReload(); }));
  document.querySelectorAll("[data-skip]").forEach((b) => (b.onclick = async () => { await decide(b.dataset.skip, "skip", (S.home.picks.find((p) => p.key === b.dataset.skip) || {}).title || ""); await homeReload(); }));
  document.querySelectorAll("[data-sel]").forEach((b) => (b.onchange = () => { b.checked ? S.sel.add(b.dataset.sel) : S.sel.delete(b.dataset.sel); H.last = ""; paintHome(); }));
  document.querySelectorAll("[data-applied]").forEach((b) => (b.onclick = async () => { await api("/api/mark", { key: b.dataset.applied, mark: "applied" }); toast("Marked applied"); homeReload(); }));
  document.querySelectorAll("[data-regen]").forEach((b) => (b.onclick = async () => { await api("/api/gen/retry", { key: b.dataset.regen }); toast("Regenerating…"); homeReload(); }));
  if ($("pk-bulk")) $("pk-bulk").onclick = async () => {
    const keys = [...S.sel].slice(0, 10); $("pk-bulk").disabled = true;
    await api("/api/swipe/many", { keys, decision: "like" }); S.sel.clear();
    toast(`Queued ${keys.length}. Watch them move through the queue.`, async () => { for (const k of keys) await api("/api/unmark", { key: k }); homeReload(); });
    await homeReload(); homePoll();
  };
  homePoll();
}
function homePoll() {  // fast while something is running, quiet otherwise
  clearInterval(S.polling);
  const busy = () => S.home.fetch.active || S.home.lanes.queued.length || S.home.lanes.writing.length;
  if (!busy()) return;
  S.polling = setInterval(async () => {
    if (parseHash().route !== "home") return clearInterval(S.polling);
    const was = S.home.fetch.active;
    await homeLoad(); paintHome();
    if (was && !S.home.fetch.active) { const r = S.home.fetch.run; toast(r ? `Fetch ${r.status}: ${r.found} found, ${r.new} new.` : "Fetch finished"); }
    if (!busy()) { clearInterval(S.polling); drawerReload(); }
  }, 1500);
}
async function runDetails() {
  const f = await api("/api/fetch" + q({})), run = f.run;
  const dlg = $("dlg");
  dlg.innerHTML = `<div class="dlg-h"><b>Fetch run #${run.id} · ${esc(run.status)}</b><button class="icon-btn" id="dlg-x"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>
    <div class="table-scroll"><table class="tbl compact"><thead><tr><th>Platform</th><th>Queries</th><th>Found</th><th>New</th><th>Dup</th><th>Dropped</th><th>Errors</th></tr></thead><tbody>
    ${run.platforms.map((p) => `<tr><td>${esc(p.platform)}</td><td>${p.finished}/${p.queries}</td><td>${p.found}</td><td>${p.new}</td><td>${p.merged}</td><td>${p.dropped}</td><td class="${p.errors ? "err" : ""}">${p.errors ? esc(p.errors + " · " + p.last_error) : "-"}</td></tr>`).join("")}</tbody></table>
    <details><summary>Every query (${run.events.length})</summary><table class="tbl compact"><tbody>${run.events.filter((e) => e.status !== "queued").map((e) => `<tr><td>${esc(e.platform)}</td><td>${esc(e.query)}</td><td>${e.found}</td><td class="${e.error ? "err" : ""}">${esc(e.error || e.status)}</td><td>${(e.ms / 1000).toFixed(1)}s</td></tr>`).join("")}</tbody></table></details>
    <h4 class="dlg-sub">Earlier runs</h4><table class="tbl compact"><tbody>${f.history.map((h) => `<tr><td>#${h.id}</td><td>${esc(h.status)}</td><td>${esc(h.started_at.replace("T", " "))}</td><td>${h.found} found</td><td>${h.new} new</td></tr>`).join("")}</tbody></table></div>`;
  dlg.showModal(); $("dlg-x").onclick = () => dlg.close();
}
PAGES.home = { load: homeLoad, html: homeHtml, wire: homeWire };
