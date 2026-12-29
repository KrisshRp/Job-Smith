// ---------- profile editor ----------
const getP = (o, path) => path.split(".").reduce((a, k) => (a == null ? a : a[k]), o);
function setP(o, path, v) {
  const ks = path.split("."); const last = ks.pop();
  const t = ks.reduce((a, k) => { if (a[k] == null) a[k] = {}; return a[k]; }, o);
  t[last] = v;
}
const fld = (label, path, o = {}) => {
  const v = getP(S.draft, path), kind = o.kind || "text";
  const val = kind === "lines" ? (v || []).join("\n") : kind === "csv" ? (v || []).join(", ") : (v ?? "");
  const input = o.rows ? `<textarea rows="${o.rows}" data-p="${path}" data-k="${kind}" placeholder="${esc(o.ph || "")}">${esc(val)}</textarea>`
    : `<input type="${o.type || "text"}" data-p="${path}" data-k="${kind}" value="${esc(val)}" placeholder="${esc(o.ph || "")}" ${o.w ? `style="width:${o.w}"` : ""}>`;
  return `<label class="pf"><span>${esc(label)}</span>${input}</label>`;
};
// Profile page: header, six tabs, soft form cards, skill chips with 1-5 dots, role/project timeline cards, bottom save bar
const PTABS = [["personal", "Personal"], ["skills", "Skills"], ["experience", "Experience"], ["projects", "Projects"], ["education", "Education"], ["more", "More"]];
S.dtabs = new Set(); S.open = new Set(); S.skedit = -1;
const CARDS = {
  experience: { add: "Add experience", blank: { org: "", title: "", period: "", tags: [], bullets: [""] }, title: (r) => r.title || "New role", sub: (r) => [r.org, r.period].filter(Boolean).join(" · ") },
  projects: { add: "Add project", blank: { name: "", tech_stack: [], bullets: [""] }, title: (r) => r.name || "New project", sub: (r) => (r.tech_stack || []).slice(0, 5).join(", ") },
  education: { add: "Add education", blank: { degree: "", school: "", years: "" }, title: (r) => r.degree || "New education", sub: (r) => [r.school, r.years].filter(Boolean).join(" · ") },
};
const bulletsHtml = (path) => `<div class="pm-grp">What you did <span class="muted">one point per row</span></div>${((getP(S.draft, path) || []).length ? getP(S.draft, path) : [""]).map((b, n) => `<div class="pm-bl"><span>●</span><textarea rows="2" data-bl="${path}" data-i="${n}" placeholder="Led, built, shipped…">${esc(b)}</textarea><button class="pm-x" data-rmb="${path}.${n}" title="Remove point">×</button></div>`).join("")}<button class="pm-link" data-addb="${path}">+ Add a point</button>`;
const storyHtml = (i) => `<div class="pm-grp">Your story <span class="muted">used in cover letters. Rough words are fine, only what really happened</span></div><div class="pm-story">
  ${fld("What was the problem?", `projects.${i}.story.problem`, { rows: 2, ph: "What was slow, broken or done by hand before?" })}
  ${fld("What was hard?", `projects.${i}.story.hard`, { rows: 2, ph: "The part that took the most thought, and what you decided" })}
  ${fld("What got better?", `projects.${i}.story.result`, { rows: 2, ph: "Who used it, what changed, a number if you know one" })}</div>`;
const cardBody = {
  experience: (i) => `<div class="pf-grid">${fld("Company", `experience.${i}.org`)}${fld("Title", `experience.${i}.title`)}${fld("Period", `experience.${i}.period`, { ph: "Jan 2023 – Present" })}${fld("Tags (comma separated)", `experience.${i}.tags`, { kind: "csv" })}</div>${bulletsHtml(`experience.${i}.bullets`)}`,
  projects: (i) => `<div class="pf-grid">${fld("Project name", `projects.${i}.name`)}${fld("Tech stack (comma separated)", `projects.${i}.tech_stack`, { kind: "csv" })}</div>${bulletsHtml(`projects.${i}.bullets`)}${storyHtml(i)}`,
  education: (i) => `<div class="pf-grid">${fld("Degree", `education.${i}.degree`)}${fld("School", `education.${i}.school`)}${fld("Years", `education.${i}.years`)}</div>`,
};
function cardsHtml(kind) {
  const list = S.draft[kind] || [], c = CARDS[kind], n = list.length;
  return `${list.map((r, i) => {
    const id = `${kind}.${i}`;
    return `<div class="pm-job ${S.open.has(id) ? "open" : ""}" data-card="${id}">
      <div class="pm-jh" data-tog="${id}"><span class="pm-dot"></span><div class="pm-jt"><b data-ct="${id}">${esc(c.title(r))}</b><span data-cs="${id}">${esc(c.sub(r))}</span></div>
        <span class="pm-ic"><button data-mv="${id}" data-dir="-1" title="Move up" ${i === 0 ? "disabled" : ""}>↑</button><button data-mv="${id}" data-dir="1" title="Move down" ${i === n - 1 ? "disabled" : ""}>↓</button><i class="pm-car">›</i></span></div>
      <div class="pm-jb">${cardBody[kind](i)}<div class="pm-end"><button class="pm-link bad" data-rmc="${id}">Remove</button></div></div></div>`;
  }).join("") || `<div class="pm-empty">Nothing here yet. Add your first one.</div>`}<button class="pm-link" data-addc="${kind}">+ ${c.add}</button>`;
}
const dots = (lv, i) => `<span class="pm-lv" title="Level ${lv ?? "unrated"} of 5. Click a dot to set it, click the same dot to clear.">${[1, 2, 3, 4, 5].map((n) => `<b class="${lv >= n ? "f" : ""}" data-lv="${i}.${n}"></b>`).join("")}</span>`;
function skillsHtml() {
  const list = S.draft.skills || [], groups = {};
  list.forEach((s, i) => { (groups[s.group || "Other"] = groups[s.group || "Other"] || []).push(i); });
  const names = Object.keys(groups).sort((a, b) => (a === "Other") - (b === "Other") || a.localeCompare(b));
  const chip = (i) => { const s = list[i];
    return S.skedit === i ? `<span class="pm-chip edit"><input data-p="skills.${i}.name" value="${esc(s.name)}" placeholder="Skill" size="12"><input data-p="skills.${i}.group" value="${esc(s.group || "")}" placeholder="Group" size="10"><button class="pm-x" data-skdone>✓</button></span>`
      : `<span class="pm-chip" data-sn="${esc((s.name || "").toLowerCase())}"><span class="pm-sn" data-sked="${i}" title="Click to rename or regroup">${esc(s.name)}</span>${s.level ? dots(s.level, i) : `<em>unrated</em>${dots(null, i)}`}<button class="pm-x" data-rms="${i}" title="Remove">×</button></span>`; };
  return `<section class="pm-card"><p class="pm-ct">Skills <span class="muted">· ${list.length} listed</span></p><p class="pm-cs">Dots show your level from 1 to 5. Skills without dots are listed on the CV but unrated.</p>
    <div class="pm-add"><input id="sk-name" placeholder="Add a skill, then press Enter"><input id="sk-group" placeholder="Group" list="sk-groups" style="max-width:150px"><button class="btn btn-green btn-sm" id="sk-add">Add</button>
      <datalist id="sk-groups">${names.filter((g) => g !== "Other").map((g) => `<option value="${esc(g)}">`).join("")}</datalist></div>
    ${list.length > 20 ? '<input type="search" id="sk-find" class="pm-find" placeholder="Search your skills">' : ""}
    ${names.map((g) => `<div data-g><div class="pm-grp">${esc(g)} <span class="muted">${groups[g].length}</span></div><div class="pm-chips">${groups[g].map(chip).join("")}</div></div>`).join("") || '<p class="muted">No skills yet.</p>'}</section>`;
}
function personalHtml() {
  const d = S.draft;
  return `<section class="pm-card"><p class="pm-ct">About you</p><p class="pm-cs">Used on every CV. Name, email and phone also close your cover letters.</p><div class="pf-grid">
    ${fld("Full name", "name")}${fld("Job title", "title")}${fld("Email", "contact.email")}${fld("Phone", "contact.phone")}${fld("Location", "location")}${fld("First professional job", "start_date", { ph: "2020-11" })}</div>
    ${fld("Summary", "summary", { rows: 3 })}</section>
  <section class="pm-card"><p class="pm-ct">Links</p><p class="pm-cs">Portfolio, GitHub, LinkedIn.</p>
    ${(d.links || []).map((l, i) => `<div class="pm-row">${fld("Platform", `links.${i}.platform`)}${fld("Address", `links.${i}.url`)}<button class="pm-x" data-rml="${i}" title="Remove link">×</button></div>`).join("")}
    <button class="pm-link" data-addl>+ Add a link</button></section>`;
}
function moreHtml() {
  return `<section class="pm-card"><p class="pm-ct">Domains and roles</p><p class="pm-cs">Which CV flavours you want, and the roles you have held.</p>${fld("Domains (comma separated)", "domains", { kind: "csv" })}${fld("Roles held (one per line)", "roles_held", { kind: "lines", rows: 3 })}</section>
  <section class="pm-card"><p class="pm-ct">Anything else</p><p class="pm-cs">Certifications, languages, awards, notice period, preferences. The AI may use this.</p>${fld("Notes", "extra_details", { rows: 4 })}
    <div class="hint">Never put anything here you would not want in a cover letter. Contact details and links are not sent to the AI.</div></section>`;
}
function completeness(d) {
  const c = d.contact || {}, has = (v) => v && String(v).trim();
  const checks = [d.name, d.title, c.email, c.phone, d.location, d.start_date, d.summary, (d.links || []).length, (d.skills || []).length, (d.experience || []).length, (d.projects || []).length, (d.education || []).length];
  return Math.round((100 * checks.filter((x) => (typeof x === "number" ? x : has(x))).length) / checks.length);
}
function profileHtml() {
  const d = S.draft;
  if (!d) return '<div class="empty">Loading...</div>';
  if (!PTABS.some((x) => x[0] === S.ptab)) S.ptab = "personal";
  const t = S.ptab, pct = completeness(d), ini = (d.name || "?").split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
  const body = t === "skills" ? skillsHtml() : t === "personal" ? personalHtml() : t === "more" ? moreHtml() : `<div>${cardsHtml(t)}</div>`;
  const dirtyIn = [...S.dtabs].map((k) => PTABS.find((x) => x[0] === k)[1]).join(", ");
  return `<div class="pm">
    <div class="pm-hd"><div class="pm-av">${esc(ini)}</div><div><p class="pm-nm">${esc(d.name || "Your name")}</p><p class="pm-sb">${esc(d.title || "Add a job title")} · ${S.pyears} yrs experience</p></div>
      <button class="btn btn-ghost btn-sm" id="pf-upload" title="Fill the profile from a PDF or Word CV">Upload CV</button><div class="pm-prog">Profile ${pct}% complete<div class="pm-pbar"><i style="width:${pct}%"></i></div></div></div>
    <div class="pm-tabs">${PTABS.map(([k, n]) => `<button class="pm-tab ${t === k ? "on" : ""}" data-ptab="${k}">${n}${S.dtabs.has(k) ? '<i class="pm-d"></i>' : ""}</button>`).join("")}</div>
    ${body}
    <div class="pm-save"><span class="pm-m" id="pf-msg">${S.dirty ? "Unsaved changes in " + esc(dirtyIn || "this tab") : "All changes saved"}</span><button class="btn btn-green" id="pf-save">Save profile</button></div></div>`;
}
async function loadProfile() {
  const r = await api(`/api/profile?profile=${encodeURIComponent(S.profile)}`);
  S.draft = r.data; S.pyears = r.years; S.dirty = false; S.dtabs.clear();
}
const growAll = () => document.querySelectorAll(".pm-bl textarea").forEach((t) => { t.style.height = "auto"; t.style.height = t.scrollHeight + 2 + "px"; });
function profileWire() {
  const msg = () => { const m = $("pf-msg"); if (m) m.textContent = "Unsaved changes in " + [...S.dtabs].map((k) => PTABS.find((x) => x[0] === k)[1]).join(", "); };
  const mark = () => {
    S.dirty = true; S.dtabs.add(S.ptab); msg();
    const tb = document.querySelector(`[data-ptab="${S.ptab}"]`); if (tb && !tb.querySelector(".pm-d")) tb.insertAdjacentHTML("beforeend", '<i class="pm-d"></i>');
  };
  const heads = () => document.querySelectorAll("[data-card]").forEach((el) => {
    const [k, i] = el.dataset.card.split("."), r = S.draft[k][Number(i)], c = CARDS[k];
    el.querySelector("[data-ct]").textContent = c.title(r); el.querySelector("[data-cs]").textContent = c.sub(r);
  });
  const touch = () => { S.dirty = true; S.dtabs.add(S.ptab); paintProfile(); };
  document.querySelectorAll("[data-ptab]").forEach((b) => (b.onclick = () => { S.ptab = b.dataset.ptab; history.replaceState(null, "", "#profile?tab=" + S.ptab); paintProfile(); }));
  document.querySelectorAll("[data-p]").forEach((el) => (el.oninput = () => {
    const k = el.dataset.k, v = el.value;
    setP(S.draft, el.dataset.p, k === "lines" ? v.split("\n") : k === "csv" ? v.split(",").map((x) => x.trim()).filter(Boolean) : k === "int" ? (v === "" ? null : Number(v)) : v);
    mark(); if (el.closest("[data-card]")) heads();
  }));
  document.querySelectorAll("[data-bl]").forEach((el) => (el.oninput = () => {
    getP(S.draft, el.dataset.bl)[Number(el.dataset.i)] = el.value; mark(); el.style.height = "auto"; el.style.height = el.scrollHeight + 2 + "px";
  }));
  document.querySelectorAll("[data-addb]").forEach((b) => (b.onclick = () => { const a = getP(S.draft, b.dataset.addb); a.push(""); touch(); }));
  document.querySelectorAll("[data-rmb]").forEach((b) => (b.onclick = () => { const p = b.dataset.rmb.split("."), n = Number(p.pop()); getP(S.draft, p.join(".")).splice(n, 1); touch(); }));
  document.querySelectorAll("[data-tog]").forEach((h) => (h.onclick = (e) => {
    if (e.target.closest("button")) return;
    const id = h.dataset.tog, c = h.closest(".pm-job"); c.classList.toggle("open"); c.classList.contains("open") ? S.open.add(id) : S.open.delete(id); growAll();
  }));
  document.querySelectorAll("[data-addc]").forEach((b) => (b.onclick = () => { const k = b.dataset.addc; (S.draft[k] = S.draft[k] || []).push(JSON.parse(JSON.stringify(CARDS[k].blank))); S.open.add(`${k}.${S.draft[k].length - 1}`); touch(); }));
  document.querySelectorAll("[data-rmc]").forEach((b) => (b.onclick = () => {
    const [k, i] = b.dataset.rmc.split("."); if (!confirm(`Remove "${CARDS[k].title(S.draft[k][Number(i)])}"?`)) return;
    S.draft[k].splice(Number(i), 1); [...S.open].filter((x) => x.startsWith(k + ".")).forEach((x) => S.open.delete(x)); touch();
  }));
  document.querySelectorAll("[data-mv]").forEach((b) => (b.onclick = () => {
    const [k, i] = b.dataset.mv.split("."), a = S.draft[k], n = Number(i), m = n + Number(b.dataset.dir);
    if (m < 0 || m >= a.length) return;
    [a[n], a[m]] = [a[m], a[n]]; [...S.open].filter((x) => x.startsWith(k + ".")).forEach((x) => S.open.delete(x)); S.open.add(`${k}.${m}`); touch();
  }));
  document.querySelectorAll("[data-rml]").forEach((b) => (b.onclick = () => { S.draft.links.splice(Number(b.dataset.rml), 1); touch(); }));
  document.querySelectorAll("[data-addl]").forEach((b) => (b.onclick = () => { (S.draft.links = S.draft.links || []).push({ platform: "", url: "" }); touch(); }));
  document.querySelectorAll("[data-rms]").forEach((b) => (b.onclick = () => { S.draft.skills.splice(Number(b.dataset.rms), 1); S.skedit = -1; touch(); }));
  document.querySelectorAll("[data-lv]").forEach((b) => (b.onclick = () => {
    const [i, n] = b.dataset.lv.split(".").map(Number), s = S.draft.skills[i]; s.level = s.level === n ? null : n; touch();
  }));
  document.querySelectorAll("[data-sked]").forEach((b) => (b.onclick = () => { S.skedit = Number(b.dataset.sked); paintProfile(); }));
  document.querySelectorAll("[data-skdone]").forEach((b) => (b.onclick = () => { S.skedit = -1; paintProfile(); }));
  if ($("sk-add")) {
    const add = () => {
      const n = $("sk-name").value.trim(); if (!n) return;
      (S.draft.skills = S.draft.skills || []).push({ name: n, group: $("sk-group").value.trim(), level: null, source: "manual" });
      touch(); $("sk-name").focus();
    };
    $("sk-add").onclick = add; $("sk-name").onkeydown = (e) => { if (e.key === "Enter") add(); };
    if ($("sk-find")) $("sk-find").oninput = (e) => {
      const f = e.target.value.trim().toLowerCase();
      document.querySelectorAll(".pm-chip[data-sn]").forEach((el) => (el.hidden = !!f && !el.dataset.sn.includes(f)));
      document.querySelectorAll("[data-g]").forEach((g) => (g.hidden = ![...g.querySelectorAll(".pm-chip")].some((x) => !x.hidden)));
    };
  }
  $("pf-upload").onclick = ciOpen;
  $("pf-save").onclick = async () => {
    $("pf-save").disabled = true; $("pf-msg").textContent = "Saving and re-scoring...";
    try {
      const r = await api("/api/profile/save", { data: S.draft });
      if (!r.ok) { $("pf-msg").className = "pm-m err"; $("pf-msg").textContent = r.error; $("pf-save").disabled = false; return; }
      await loadProfile(); S.deck = null; await refreshHome(); toast(`Profile saved. ${r.rescored} jobs re-scored.`); paintProfile();
    } catch (e) { $("pf-msg").className = "pm-m err"; $("pf-msg").textContent = e.message; $("pf-save").disabled = false; }
  };
  growAll();
}
window.addEventListener("beforeunload", (e) => { if (S.dirty) { e.preventDefault(); e.returnValue = ""; } });
function paintProfile() { if (parseHash().route === "profile") { const y = window.scrollY; $("page").innerHTML = profileHtml(); profileWire(); window.scrollTo(0, y); } }
PAGES.profile = { load: async (p) => { if (p && p.tab && PTABS.some((x) => x[0] === p.tab)) S.ptab = p.tab; if (!S.draft) await loadProfile(); }, html: profileHtml, wire: profileWire };

const CV = { focus: [], open: new Set(), seen: false };
function cvsHtml() {
  const d = S.data, g = d.google, st = d.settings;
  const ready = g.connected && st.template_ok;
  const why = !g.connected ? "Connect Google in Settings first." : !st.template_ok ? "Add the base CV Doc link in Settings first." : "";
  if (!CV.seen && d.domains.length) { CV.open.add(d.domains[0].key); CV.seen = true; }
  const max = Math.max(1, ...CV.focus.map((f) => f[1]));
  const left = d.domains.map((x) => `
    <details class="card cv-card cv-d" data-d="${esc(x.key)}" ${CV.open.has(x.key) ? "open" : ""}>
      <summary><span class="cv-t"><b>${esc(x.label)}</b><span class="hl">${esc(x.headline)}</span></span>${x.built ? '<span class="pill-s ok">Built</span>' : '<span class="pill-s off">Not built</span>'}</summary>
      <div class="cv-body"><div class="sum">${esc(x.summary)}</div>
      <div>${x.projects.map((p) => `<span class="mini">${esc(p)}</span>`).join("")}</div>
      ${x.built ? `<div class="ok-line">Built: ${esc(x.built.name)}</div>
        <div class="cv-actions"><a class="btn btn-green btn-sm" href="${esc(safeUrl(x.built.open_url))}" target="_blank" rel="noopener">Open Doc</a>
        <a class="btn btn-ghost btn-sm" href="${esc(safeUrl(x.built.pdf_url))}" target="_blank" rel="noopener">Download PDF</a>
        <button class="btn btn-ghost btn-sm" data-build="${esc(x.key)}" ${ready ? "" : "disabled"}>Rebuild</button></div>`
      : `<div class="cv-actions"><button class="btn btn-green btn-sm" data-build="${esc(x.key)}" ${ready ? "" : "disabled"}>Build in Drive</button>
        <button class="btn btn-ghost btn-sm" data-dry="${esc(x.key)}" ${ready ? "" : "disabled"}>Check only</button></div>`}
      <div class="hint cv-msg">${esc(why)}</div></div>
    </details>`).join("") || '<section class="card"><div class="empty">No domain CVs defined. Add profiles/&lt;user&gt;/cv_domains.json (see README).</div></section>';
  const right = `<section class="card cv-skills"><div class="card-label">Skills to learn <span class="count">${CV.focus.length}</span></div>
    <p class="hint" style="margin:0 0 10px">Skills the postings ask for that are not on your profile, most requested first. Counted over good matches and danger-zone jobs.</p>
    <div class="bars">${CV.focus.map(([n, v]) => `<div class="fn"><span class="fn-l" title="${esc(n)}">${esc(n)}</span><div class="fn-bar"><i style="width:${Math.max(4, (v / max) * 100)}%;background:var(--amber)"></i></div><b>${v}</b></div>`).join("") || '<div class="hint">Nothing yet. Fetch and score some jobs first.</div>'}</div></section>`;
  return `<p class="hint">One CV per specialism, built from your profile. Open a domain to see its details and build it.</p>
  <div class="cv-cols"><div class="cv-left">${left}</div><div class="cv-right">${right}</div></div>
  <p class="hint">Each build copies your base CV into the Drive folder from Settings and edits only the copy. Sharing stays under your control: use Share in Google Docs for a link.</p>`;
}

function wireCvs() {
  document.querySelectorAll(".cv-d").forEach((el) => (el.ontoggle = () => { el.open ? CV.open.add(el.dataset.d) : CV.open.delete(el.dataset.d); }));
  document.querySelectorAll("[data-build],[data-dry]").forEach((b) => (b.onclick = async () => {
    const key = b.dataset.build || b.dataset.dry, dry = !!b.dataset.dry;
    const msg = b.closest(".cv-card").querySelector(".cv-msg");
    msg.className = "hint cv-msg"; msg.textContent = dry ? "Checking the template..." : "Building in Drive...";
    b.disabled = true;
    try {
      const r = await api("/api/cv/build", { domain: key, dry_run: dry });
      if (!r.ok) { msg.className = "hint err cv-msg"; msg.textContent = r.error; b.disabled = false; return; }
      if (dry) { msg.className = "ok-line cv-msg"; msg.textContent = `Template matches: ${r.replacements} edits, ${r.drops} projects removed. Nothing was created.`; b.disabled = false; return; }
      toast("CV built"); await load(); render();
    } catch (e) { msg.className = "hint err cv-msg"; msg.textContent = e.message; b.disabled = false; }
  }));
}
PAGES.cvs = { load: async () => { CV.focus = (await api("/api/focus" + q({}))).focus; }, html: () => `<div class="page-head"><h1>Domain CVs</h1><span class="muted">One ready CV per specialism, built from your profile</span></div>${cvsHtml()}`, wire: wireCvs };
