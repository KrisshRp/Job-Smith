/* Right-hand detail panel shared by Home, Jobs and Applications. Tabs: Overview | Posting | Apply kit | Replies.
   Pages register S.nav = {keys: [...], reload: fn} so J / K move through the list and an action moves on to the next job. */
const MAIL_LABEL = { offer: ["Offer", "new"], interview: ["Interview", "new"], assessment: ["Assessment", "new"], rejected: ["Rejected", "bad"],
  viewed: ["Viewed", ""], acknowledged: ["Received", ""], sent: ["You emailed", ""], other: ["Other", ""] };
const mailBadge = (l) => (MAIL_LABEL[l] ? `<span class="badge ${MAIL_LABEL[l][1]}">${MAIL_LABEL[l][0]}</span>` : "");
const P = { key: null, d: null, tab: "overview", open: false };

// ---- requirement badges (also used by the swipe card) ----
function reqBadges(req) {
  const b = [];
  const y = req.years_lo === null ? ["Experience not stated", "off"]
    : [`${req.years_lo}${req.years_hi ? "–" + req.years_hi : "+"} yrs · you ${req.you}`, { ok: "ok", stretch: "warn", over: "bad", unknown: "off" }[req.years_state]];
  b.push(`<span class="rq ${y[1]}">${esc(y[0])}</span>`);
  b.push(`<span class="rq ${req.loc_ok ? "ok" : "bad"}">${esc(req.location || "Location not stated")}</span>`);
  if (req.mode) b.push(`<span class="rq ${req.mode === "onsite" ? "warn" : "ok"}">${{ remote: "Remote", hybrid: "Hybrid", onsite: "On-site" }[req.mode]}</span>`);
  if (req.contract) b.push('<span class="rq warn">Contract</span>');
  if (req.immediate) b.push('<span class="rq warn">Immediate joiner</span>');
  return b.join("");
}
const skillChip = (c) => `<span class="sk ${c.state}" title="${{ have: "You have this", close: "You have something close", missing: "Required, not on your profile", minor: "Generic skill" }[c.state]}">${esc(c.name)}</span>`;
function reqSkills(req) {
  return `${req.must.length ? `<div class="rq-row"><small>Must have</small>${req.must.map(skillChip).join("")}</div>` : ""}
    ${req.nice.length ? `<div class="rq-row"><small>Nice to have</small>${req.nice.map(skillChip).join("")}</div>` : ""}`;
}

// ---- open / close ----
async function openJob(key, tab) {
  P.key = key; P.open = true;
  $("drawer").hidden = false; document.body.classList.add("drawer-open");
  $("dr-body").innerHTML = '<div class="empty">Loading...</div>';
  try { P.d = await api("/api/job" + q({ key })); } catch (e) { $("dr-body").innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  P.tab = tab || (P.d.app && P.d.app.status === "ready" ? "kit" : "overview");
  paintDrawer();
  document.querySelectorAll("[data-open].sel").forEach((r) => r.classList.remove("sel"));
  const row = document.querySelector(`[data-open="${CSS.escape(key)}"]`); if (row) { row.classList.add("sel"); row.scrollIntoView({ block: "nearest" }); }
}
function drawerClose(silent) {
  if (!P.open) return;
  P.open = false; P.key = null; $("drawer").hidden = true; document.body.classList.remove("drawer-open");
  document.querySelectorAll("[data-open].sel").forEach((r) => r.classList.remove("sel"));
}
function drawerSync() { if (P.open && P.key) { const r = document.querySelector(`[data-open="${CSS.escape(P.key)}"]`); if (r) r.classList.add("sel"); } }
async function drawerReload() { if (P.open && P.key) { try { P.d = await api("/api/job" + q({ key: P.key })); paintDrawer(); } catch (e) { /* job may be gone */ } } }
function stepJob(dir) {
  const ks = S.nav && S.nav.keys; if (!ks || !ks.length) return false;
  const i = ks.indexOf(P.key), n = ks[Math.max(0, Math.min(ks.length - 1, (i < 0 ? 0 : i + dir)))];
  if (n && n !== P.key) openJob(n); return true;
}
function drawerKey(e) {
  if (!P.open || !P.d) return false;
  if (e.key === "j" || e.key === "ArrowDown") { stepJob(1); e.preventDefault(); return true; }
  if (e.key === "k" || e.key === "ArrowUp") { stepJob(-1); e.preventDefault(); return true; }
  if (e.key === "l") { jobAction("like"); return true; }
  if (e.key === "s") { jobAction("skip"); return true; }
  return false;
}

// ---- actions: like / skip, then move on to the next job in the list ----
async function jobAction(kind) {
  const d = P.d; if (!d) return;
  const j = d.job, ks = (S.nav && S.nav.keys) || [], i = ks.indexOf(j.key), next = ks[i + 1] || ks[i - 1];
  await decide(j.key, kind, j.title);
  if (S.nav && S.nav.reload) await S.nav.reload();
  if (next && next !== j.key && S.nav && S.nav.keys.includes(next)) openJob(next); else if (S.nav && S.nav.keys.includes(j.key)) drawerReload(); else drawerClose();
}
async function decide(key, kind, title) {
  const r = await api("/api/swipe", { key, decision: kind === "like" ? "like" : "dislike" });
  refreshHome();
  const msg = kind === "like" ? `Liked: ${trunc(title, 40)}. CV and letter are being written.` : `Skipped: ${trunc(title, 40)}`;
  toast(r.retrained ? `${msg} Model updated (${r.retrained.version}).` : msg, async () => { await api("/api/unmark", { key }); refreshHome(); if (S.nav && S.nav.reload) S.nav.reload(); drawerReload(); });
  return r;
}



// ---- keyword edits: before / after, apply selected, revert one ----
function diffHtml(a, b) {  // the changed middle of a line, with a little context either side
  let i = 0; while (i < a.length && i < b.length && a[i] === b[i]) i++;
  let j = 0; while (j < a.length - i && j < b.length - i && a[a.length - 1 - j] === b[b.length - 1 - j]) j++;
  const pre = a.slice(0, i), suf = a.slice(a.length - j);
  const cut = (s, end) => (s.length > 38 ? (end === "l" ? "…" + s.slice(-38) : s.slice(0, 38) + "…") : s);
  return `${esc(cut(pre, "l"))}${a.slice(i, a.length - j) ? `<del>${esc(a.slice(i, a.length - j))}</del>` : ""}<ins>${esc(b.slice(i, b.length - j))}</ins>${esc(cut(suf, "r"))}`;
}
const EDIT_TYPE = { reword: "Reword", add: "Add skill", keep_project: "Keep project" };
function editsHtml(edits, built) {
  if (!edits || !edits.length) return "";
  const open = edits.filter((e) => e.state !== "applied"), done = edits.filter((e) => e.state === "applied");
  const row = (e) => `<div class="ed ${e.state}"><div class="ed-h">${e.state === "applied" ? "" : `<input type="checkbox" data-ed="${e.id}" ${e.optional || e.state !== "proposed" ? "" : "checked"}>`}<b>${EDIT_TYPE[e.type]}</b><span class="muted">${esc(e.where)}</span><span class="spacer"></span>
      ${e.state === "applied" ? `<span class="pill-s ok">Applied</span><button class="btn btn-ghost btn-xs" data-edrev="${e.id}">Revert</button>` : e.state !== "proposed" ? `<span class="pill-s ${e.state === "failed" ? "bad" : "off"}">${e.state}</span>` : ""}</div>
      <div class="ed-d">${e.type === "keep_project" ? esc(e.after) : diffHtml(e.before, e.after)}</div>${e.note ? `<div class="hint err">${esc(e.note)}</div>` : ""}</div>`;
  return `<div class="kw-ed"><div class="kw-eh"><b>Edits</b><span class="muted">${done.length} applied · ${open.length} available</span><span class="spacer"></span>
    ${open.length ? `<button class="btn btn-green btn-xs" id="ed-apply">${built ? "Apply selected and rebuild CV" : "Apply selected"}</button>` : ""}</div>
    ${done.map(row).join("")}${open.map(row).join("")}
    <div class="hint">Each edit swaps one word or adds one skill your profile already shows. Safe ones are applied when the CV is first built; unticked ones need your check. Revert rebuilds the CV without it.${built ? "" : " Build the CV afterwards to see them."}</div></div>`;
}
async function edAct(path, body) {
  const r = await api(path, { key: P.key, ...body });
  if (!r.ok) { toast(r.error || "Could not apply"); return; }
  const lost = path.endsWith("apply") ? (r.edits || []).filter((e) => body.ids.includes(e.id) && e.state !== "applied").length : 0;
  toast(r.rebuilt && lost ? `CV rebuilt, but ${lost} suggestion${lost > 1 ? "s" : ""} could not be applied: the reason is shown below.` : r.rebuilt ? "CV rebuilt with your edits." : r.cv_error ? "Saved, but the CV could not be rebuilt: " + r.cv_error : "Saved. The next CV build uses these edits.");
  await drawerReload(); refreshHome(); if (S.nav && S.nav.reload) S.nav.reload();
}

// ---- keyword match (Apply kit): how well the CV built for this job uses the posting's own words ----
async function loadKw(key) {
  const box = $("kw-box"); if (!box) return;
  let r, ed; try { [r, ed] = await Promise.all([api("/api/keywords" + q({ key })), api("/api/cv/edits" + q({ key }))]); } catch (e) { box.innerHTML = `<div class="hint err">${esc(e.message)}</div>`; return; }
  if (P.key !== key || !$("kw-box")) return;  // the panel moved on
  if (!r.plan) { box.innerHTML = ""; return; }
  const p = r.plan, c = p.coverage, T = (st) => p.terms.filter((t) => t.status === st), bar = (v, cls) => `<div class="kw-bar"><i class="${cls}" style="width:${v || 0}%"></i></div>`;
  const chip = (t, cls, tip) => `<span class="kw-c ${cls}" title="${esc(tip || t.note)}">${esc(t.term)}${t.level === "nice" ? '<small>nice</small>' : ""}</span>`;
  const rw = p.edits.filter((e) => e.type === "reword"), ad = p.edits.filter((e) => e.type === "add");
  box.innerHTML = `<details class="kw" open><summary><b>Keyword match</b> <span class="muted">${c.score_now ?? "-"}% of the posting's keywords are on this CV${c.score_after > c.score_now ? `, up to ${c.score_after}% with the suggestions` : ""}</span></summary>
    <div class="kw-bars"><span>Now</span>${bar(c.score_now, "now")}<b>${c.score_now ?? "-"}%</b><span>After suggestions</span>${bar(c.score_after, "after")}<b>${c.score_after ?? "-"}%</b></div>
    ${T("exact").length ? `<div class="kw-g"><small>On your CV in the posting's words</small>${T("exact").map((t) => chip(t, "ok")).join("")}</div>` : ""}
    ${rw.length ? `<div class="kw-g"><small>Same skill, different wording: use the posting's word</small>${rw.map((e) => `<span class="kw-c warn" title="${esc(e.where + ": " + e.line)}">${esc(e.from)} → <b>${esc(e.to)}</b><small>${esc(e.where)}</small></span>`).join("")}</div>` : ""}
    ${ad.length ? `<div class="kw-g"><small>In your profile, missing from this CV</small>${ad.map((e) => `<span class="kw-c warn" title="${esc((e.evidence[0] || {}).where + ": " + (e.evidence[0] || {}).text)}">${esc(e.use)}<small>${e.keep_project ? "keep project " + esc(e.keep_project) : esc((e.evidence[0] || {}).where || "")}</small></span>`).join("")}</div>` : ""}
    ${T("close").length ? `<div class="kw-g"><small>Close, but not the same: not added</small>${T("close").map((t) => chip(t, "mute")).join("")}</div>` : ""}
    ${T("gap").length ? `<div class="kw-g"><small>Not in your profile: not added. Add it to your profile first if you really have it</small>${T("gap").map((t) => chip(t, "bad")).join("")}</div>` : ""}
    <div class="hint">Only skills your profile shows are ever suggested.</div></details>${editsHtml(ed.edits, !!(P.d.app && P.d.app.cv_open_url))}`;
  box.querySelectorAll("[data-edrev]").forEach((b) => (b.onclick = () => { b.disabled = true; edAct("/api/cv/edits/revert", { id: b.dataset.edrev }); }));
  if ($("ed-apply")) $("ed-apply").onclick = () => { const ids = [...box.querySelectorAll("[data-ed]:checked")].map((c) => c.dataset.ed); if (!ids.length) return toast("Tick at least one edit."); $("ed-apply").disabled = true; $("ed-apply").textContent = "Working…"; edAct("/api/cv/edits/apply", { ids }); };
}

// ---- rendering ----
const copyBox = (label, text, id) => `<div class="cp"><div class="cp-h"><b>${esc(label)}</b>${iconBtn("copy", "Copy", { attrs: `data-copy="${id}"` })}</div><pre id="${id}">${esc(text)}</pre></div>`;
function highlight(text, req) {
  let h = esc(text.replace(/\*\*/g, "").replace(/^#+\s*/gm, ""));
  const names = [...req.must, ...req.nice].sort((a, b) => b.name.length - a.name.length);
  for (const c of names) {
    const rx = new RegExp(`(^|[^A-Za-z0-9])(${esc(c.name).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})(?![A-Za-z0-9])`, "gi");
    h = h.replace(rx, (m, pre, w) => `${pre}<mark class="sk ${c.state}">${w}</mark>`);
  }
  return h;
}
function paintDrawer() {
  const d = P.d, j = d.job, a = d.app, req = j.req;
  const tabs = [["overview", "Overview"], ["posting", "Posting"], ["kit", a && a.status === "ready" ? "Apply kit" : "Apply kit"], ["replies", `Replies${d.mails.length ? " " + d.mails.length : ""}`]];
  $("dr-head").innerHTML = `<div class="dr-title"><div><b>${esc(j.title)}</b><div class="muted">${esc(j.company)} · ${esc(j.location)} ${rowIcons(j)}</div></div>
    <div class="dr-nav"><button class="icon-btn" id="dr-prev" title="Previous (K)"><svg viewBox="0 0 24 24"><path d="M6 15l6-6 6 6"/></svg></button>
    <button class="icon-btn" id="dr-next" title="Next (J)"><svg viewBox="0 0 24 24"><path d="M6 9l6 6 6-6"/></svg></button>
    <button class="icon-btn" id="dr-close" title="Close (Esc)"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div></div>
    <div class="dr-tabs">${tabs.map(([k, l]) => `<button class="${P.tab === k ? "active" : ""}" data-dt="${k}">${l}</button>`).join("")}</div>`;
  let body = "";
  if (P.tab === "overview") {
    body = `<div class="ov-top">${ring(j.score, scClass(j), 64)}<div><div class="badges">${j.dead ? '<span class="badge bad">Closed by you</span>' : ""}${freshBadge(j)}<span class="badge">${ageText(j)} old</span>${STATUS_PILL({ mark: j.mark, app: a ? a.status : "" })}</div>
      <p class="sc-why">${esc(j.why)}</p></div></div>
      <div class="rq-badges">${reqBadges(req)}</div>${reqSkills(req)}
      <div class="sc-subs">${["skills:Skills", "experience:Level", "alignment:Alignment"].map((x) => { const [k, n] = x.split(":"); return `<div class="sub"><span>${n}</span><div class="fn-bar"><i style="width:${Math.max(3, j[k] || 0)}%"></i></div><b>${j[k] ?? "-"}</b></div>`; }).join("")}</div>
      ${j.gate === "stretch" ? `<p class="hint">Danger zone: ${esc(j.gate_reason || "asks for more experience than you have")}. A like goes to your watchlist, not to CV generation.</p>` : ""}`;
  } else if (P.tab === "posting") {
    body = `<div class="rq-badges">${reqBadges(req)}</div><pre class="jd">${j.jd ? highlight(j.jd, req) : "No posting text stored for this job."}</pre>
      <p class="hint"><mark class="sk have">green</mark> you have it · <mark class="sk missing">red</mark> required, not on your profile · <mark class="sk close">amber</mark> something close</p>`;
  } else if (P.tab === "kit") {
    if (!a) body = `<div class="empty-job"><b>No application yet</b><p class="muted">${d.can_generate ? "Like this job and the CV, cover letter and email are written for you." : "Danger-zone jobs are not generated. Like to keep it on your watchlist."}</p></div>`;
    else if (a.status === "queued" || a.status === "generating") body = `<div class="empty-job"><div class="spinner"></div><b>${a.status === "queued" ? "Waiting in the queue" : "Writing your application…"}</b><p class="muted">About a minute. You can keep swiping.</p></div>`;
    else if (a.status === "failed") body = `<div class="hint err">${esc(a.error)}</div>`;
    else {
      const sug = a.cv_spec ? `${esc(a.cv_spec.domain)} · ${esc(a.cv_spec.headline)}` : "";
      const to = j.contact ? `<div class="kit-to"><span class="muted">Contact in the posting</span><b>${esc(j.contact)}</b>${iconBtn("copy", "Copy the address", { attrs: `data-copyval="${esc(j.contact)}"` })}${iconBtn("mail", "Open in your mail app", { href: "https://x/", attrs: "" }).replace(/href="[^"]*"/, `href="mailto:${esc(j.contact)}?subject=${encodeURIComponent(a.email_subject || "")}"`)}</div>` : "";
      body = `${to}<div class="kit-cv">${a.cv_open_url ? `<a class="btn btn-green btn-sm" href="${esc(safeUrl(a.cv_open_url))}" target="_blank" rel="noopener noreferrer">Open CV</a><a class="btn btn-ghost btn-sm" href="${esc(safeUrl(a.cv_pdf_url))}" target="_blank" rel="noopener noreferrer">PDF</a>`
        : `<button class="btn btn-green btn-sm" data-cv="${esc(j.key)}">Build CV</button>`}
        <span class="${a.cv_status === "failed" ? "hint err" : "hint"}">${a.cv_open_url ? sug : a.cv_status ? esc(a.cv_error) : "CV not built yet."}</span></div>
        <div id="kw-box" class="kw-box"><div class="hint">Checking keywords…</div></div>
        ${copyBox("Cover letter", a.cover_letter, "cb-cl")}
        ${a.email_subject ? copyBox("Email subject", a.email_subject, "cb-es") + copyBox("Email body", a.email_body, "cb-eb") : (j.contact ? '<div class="hint">A contact email was found, but no email draft was written for it. Use Regenerate to add one.</div>' : '<div class="hint">No recruiter email in this posting: apply on the site.</div>')}
        <div class="hint">Written by ${esc(a.provider || "?")}. Check every claim before you send.</div>`;
    }
  } else {
    body = d.mails.length ? d.mails.map((m) => `<div class="mrow ${m.dismissed ? "dim" : ""}"><div class="mhead">${mailBadge(m.label)} <b>${esc(m.subject || "(no subject)")}</b></div>
      <div class="muted">${m.direction === "out" ? "to" : "from"} ${esc(m.sender)} · ${esc((m.received_at || "").slice(0, 10))} · matched by ${esc(m.matched_by)}</div>
      <div class="muted">${esc(m.snippet)}</div><div class="ap-links"><a href="https://mail.google.com/mail/u/0/#all/${encodeURIComponent(m.thread_id)}" target="_blank" rel="noopener noreferrer">Open in Gmail</a>
      <button class="btn btn-ghost btn-xs" data-dis="${esc(m.id)}" data-on="${m.dismissed ? 0 : 1}">${m.dismissed ? "Restore" : "Not this job"}</button></div></div>`).join("")
      : '<div class="empty-job"><b>No replies yet</b><p class="muted">After you apply, use Check Gmail on the Applications page.</p></div>';
  }
  $("dr-body").innerHTML = body;
  if (P.tab === "kit" && a && (a.status === "ready" || a.status === "applied")) loadKw(j.key);
  // footer: one primary action that fits the state
  const deadBtn = j.dead ? iconBtn("undo", "Reopen job: the posting is open again", { attrs: 'data-act="reopen"' })
    : iconBtn("ban", "Mark dead: the posting is gone or applications are closed", { tone: "red", attrs: 'data-act="dead"' });
  const link = iconBtn("link", "Open the job page", { href: j.apply_url || j.url });
  let foot;
  if (j.mark === "apply" && a && a.status === "ready") foot = `<a class="btn btn-green" href="${esc(safeUrl(j.apply_url || j.url))}" target="_blank" rel="noopener noreferrer">${ico("send")} Open apply page</a>${iconBtn("done", "Mark applied", { attrs: 'data-act="applied"' })}${iconBtn("refresh", "Regenerate the CV and letter", { attrs: 'data-act="regen"' })}${deadBtn}`;
  else if (j.mark === "apply" && a && a.status === "failed") foot = `<button class="btn btn-green" data-act="regen">${ico("refresh")} Retry</button>${link}${deadBtn}`;
  else if (j.mark === "apply" || j.mark === "applied") foot = `${link}${iconBtn("undo", "Undo like", { attrs: 'data-act="undo"' })}${deadBtn}`;
  else if (j.mark === "skip") foot = `${iconBtn("undo", "Restore job", { attrs: 'data-act="undo"' })}${link}${deadBtn}`;
  else foot = `${iconBtn("x", "Skip (S)", { tone: "red", attrs: 'data-act="skip"' })}<button class="btn btn-green" data-act="like" title="Like (L)">${ico("check")} ${j.gate === "stretch" ? "Add to watchlist" : "Like · make CV"}</button>${link}${deadBtn}`;
  $("dr-foot").innerHTML = foot;
  wireDrawer();
}
function wireDrawer() {
  $("dr-close").onclick = () => drawerClose(); $("dr-prev").onclick = () => stepJob(-1); $("dr-next").onclick = () => stepJob(1);
  document.querySelectorAll("[data-dt]").forEach((b) => (b.onclick = () => { P.tab = b.dataset.dt; paintDrawer(); }));
  document.querySelectorAll("#drawer [data-copy]").forEach((b) => (b.onclick = async () => {
    try { await navigator.clipboard.writeText($(b.dataset.copy).textContent); b.classList.add("done"); b.title = "Copied"; setTimeout(() => { b.classList.remove("done"); b.title = "Copy"; }, 1500); }
    catch (e) { toast("Copy failed: select the text and press Ctrl+C"); }
  }));
  document.querySelectorAll("#drawer [data-copyval]").forEach((b) => (b.onclick = async () => {
    try { await navigator.clipboard.writeText(b.dataset.copyval); b.classList.add("done"); b.title = "Copied"; setTimeout(() => { b.classList.remove("done"); b.title = "Copy"; }, 1500); } catch (e) { toast("Copy failed"); }
  }));
  document.querySelectorAll("#drawer [data-cv]").forEach((b) => (b.onclick = async () => { b.disabled = true; b.textContent = "Building…"; await api("/api/cv/job", { key: b.dataset.cv }); await drawerReload(); refreshHome(); if (S.nav && S.nav.reload) S.nav.reload(); }));
  document.querySelectorAll("#drawer [data-dis]").forEach((b) => (b.onclick = async () => { await api("/api/mail/dismiss", { id: b.dataset.dis, on: b.dataset.on === "1" }); drawerReload(); refreshHome(); }));
  document.querySelectorAll("#drawer [data-act]").forEach((b) => (b.onclick = async () => {
    const act = b.dataset.act, key = P.key;
    if (act === "like" || act === "skip") return jobAction(act);
    if (act === "regen") { await api("/api/gen/retry", { key }); toast("Regenerating…"); }
    if (act === "applied") { await api("/api/mark", { key, mark: "applied" }); toast("Marked applied"); }
    if (act === "undo") { await api("/api/unmark", { key }); toast("Restored"); }
    if (act === "dead" || act === "reopen") { await api("/api/job/dead", { key, dead: act === "dead" }); toast(act === "dead" ? "Marked dead: it no longer shows up as a pick." : "Job reopened"); }
    await drawerReload(); refreshHome(); if (S.nav && S.nav.reload) S.nav.reload();
  }));
}
// open a job from any table row: click row, ignoring buttons / links / checkboxes inside it
document.addEventListener("click", (e) => {
  const row = e.target.closest("[data-open]");
  if (row && !e.target.closest("button,a,input,select,label")) openJob(row.dataset.open);
});
