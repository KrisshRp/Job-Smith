/* Upload a CV (PDF or Word): the AI copies its facts, every item is checked against the CV text, you review each section, then apply. */
const CI = { res: null, choices: {}, busy: false };
const CI_LISTS = [["skills", "Skills", (x) => x.name], ["experience", "Experience", (x) => `${x.title} · ${x.org}`], ["projects", "Projects", (x) => x.name],
  ["education", "Education", (x) => `${x.degree} · ${x.school}`], ["links", "Links", (x) => `${x.platform} ${x.url}`]];
const CI_KEY = { skills: (x) => x.name.toLowerCase(), experience: (x) => `${x.org}|${x.title}`.toLowerCase(), projects: (x) => x.name.toLowerCase(), education: (x) => `${x.degree}|${x.school}`.toLowerCase(), links: (x) => x.url.toLowerCase() };
const CI_PERSONAL = [["name", "Name"], ["title", "Job title"], ["location", "Location"], ["summary", "Summary"], ["start_date", "First job (YYYY-MM)"]];

function ciOpen() {
  if (S.dirty) { toast("Save your profile edits first, then upload a CV."); return; }
  CI.res = null; CI.busy = false; ciPaint(); $("dlg").showModal();
}
function ciShell(inner) {
  $("dlg").innerHTML = `<div class="dlg-h"><b>Fill your profile from a CV</b><button class="icon-btn" id="ci-x" title="Close"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div><div class="ci">${inner}</div>`;
  $("ci-x").onclick = () => $("dlg").close();
}
function ciPaint() {
  if (CI.busy) return ciShell('<div class="empty-job"><div class="spinner"></div><b>Reading your CV…</b><p class="muted">This takes up to a minute. Nothing is saved yet.</p></div>');
  if (!CI.res) {
    ciShell(`<p class="muted">Upload a PDF or Word (.docx) CV. The text is read on this computer, then sent to your AI provider to copy the details into the right fields. You review everything before anything is saved.</p>
      <label class="ci-drop"><input type="file" id="ci-file" accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"><span>Choose a CV file</span><small class="muted">PDF or .docx, up to 6 MB. A scanned picture of a page cannot be read.</small></label>
      <div class="hint err" id="ci-err"></div>`);
    $("ci-file").onchange = ciUpload;
    return;
  }
  ciReview();
}
async function ciUpload(e) {
  const f = e.target.files[0]; if (!f) return;
  CI.busy = true; ciPaint();
  try {
    const data = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(",")[1] || ""); r.onerror = () => no(new Error("Could not read the file")); r.readAsDataURL(f); });
    const r = await api("/api/cv/import", { name: f.name, data });
    CI.busy = false;
    if (!r.ok) { CI.res = null; ciPaint(); $("ci-err").textContent = r.error; return; }
    CI.res = r; CI.choices = ciDefaults(r);
  } catch (err) { CI.busy = false; CI.res = null; ciPaint(); $("ci-err").textContent = err.message; return; }
  ciPaint();
}
function ciDefaults(r) {
  const p = r.proposal.profile, t = r.proposal.targets, cur = r.current.profile || {}, ct = r.current.targets || {}, c = {};
  const fresh = !(cur.name || "").trim();  // no name yet: a new profile (the template only holds examples), so the CV replaces it
  c.personal = CI_PERSONAL.some(([k]) => p[k]) || p.contact.email || p.contact.phone ? (fresh ? "replace" : "add") : "skip";
  for (const [k] of CI_LISTS) c[k] = !(p[k] || []).length ? "skip" : (cur[k] || []).length && !fresh ? "add" : "replace";
  for (const k of ["titles", "locations", "title_include"]) c["targets_" + k] = !(t[k] || []).length ? "skip" : (ct[k] || []).length && !fresh ? "add" : "replace";
  return c;
}
const ciSel = (id, mode, hasCur) => `<select data-ci="${id}"><option value="skip" ${mode === "skip" ? "selected" : ""}>Skip</option><option value="add" ${mode === "add" ? "selected" : ""}>${hasCur ? "Add what is new" : "Use"}</option>${hasCur ? `<option value="replace" ${mode === "replace" ? "selected" : ""}>Replace mine</option>` : ""}</select>`;
function ciReview() {
  const r = CI.res, p = r.proposal.profile, t = r.proposal.targets, cur = r.current.profile || {}, ct = r.current.targets || {}, ch = CI.choices;
  const personal = CI_PERSONAL.filter(([k]) => p[k]).map(([k, n]) => `<tr><td>${n}</td><td class="muted">${esc(trunc(cur[k] || "-", 60))}</td><td class="${(cur[k] || "") === p[k] ? "" : "ci-new"}">${esc(trunc(p[k], 90))}</td></tr>`)
    .concat(["email", "phone"].filter((k) => p.contact[k]).map((k) => `<tr><td>${k === "email" ? "Email" : "Phone"}</td><td class="muted">${esc((cur.contact || {})[k] || "-")}</td><td class="${((cur.contact || {})[k] || "") === p.contact[k] ? "" : "ci-new"}">${esc(p.contact[k])}</td></tr>`));
  const sec = (id, title, count, mode, hasCur, body) => `<section class="ci-sec ${mode === "skip" ? "off" : ""}"><div class="ci-h"><b>${title}</b><span class="muted">${count}</span><span class="spacer"></span>${count ? ciSel(id, mode, hasCur) : '<span class="muted">nothing found</span>'}</div>${body}</section>`;
  const lists = CI_LISTS.map(([k, n, label]) => {
    const items = p[k] || [], have = new Set((cur[k] || []).map(CI_KEY[k]));
    const fresh = items.filter((x) => !have.has(CI_KEY[k](x))).length;
    const body = k === "skills" ? `<div class="pm-chips">${items.map((x) => `<span class="pm-chip ${have.has(CI_KEY[k](x)) ? "" : "ci-new-chip"}">${esc(x.name)}</span>`).join("")}</div>`
      : `<ul class="ci-ul">${items.map((x) => `<li class="${have.has(CI_KEY[k](x)) ? "muted" : ""}">${esc(trunc(label(x), 90))}${x.bullets ? ` <small class="muted">${x.bullets.length} point${x.bullets.length === 1 ? "" : "s"}</small>` : ""}${have.has(CI_KEY[k](x)) ? " <small>already in your profile</small>" : ""}</li>`).join("")}</ul>`;
    return sec(k, n, `${items.length} found, ${fresh} new`, ch[k], (cur[k] || []).length > 0, body);
  }).join("");
  const tg = [["titles", "Job titles to search"], ["locations", "Locations"], ["title_include", "Title must include one of"]].map(([k, n]) => {
    const items = t[k] || [], have = new Set((ct[k] || []).map((x) => x.toLowerCase()));
    return sec("targets_" + k, "Search: " + n, `${items.length} suggested`, ch["targets_" + k], (ct[k] || []).length > 0, `<div class="pm-chips">${items.map((x) => `<span class="pm-chip ${have.has(x.toLowerCase()) ? "" : "ci-new-chip"}">${esc(x)}</span>`).join("")}</div>`);
  }).join("");
  ciShell(`${r.warnings.length ? `<details class="ci-warn"><summary>${r.warnings.length} item${r.warnings.length === 1 ? "" : "s"} left out because they are not in your CV text</summary><ul>${r.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul></details>` : ""}
    <p class="muted">Read by ${esc(r.provider)} from ${r.chars.toLocaleString()} characters. Green means new to your profile. Your current data is kept in a .bak copy.</p>
    ${sec("personal", "Personal details", `${personal.length} fields`, ch.personal, true, `<table class="tbl compact ci-t"><thead><tr><th></th><th>Now</th><th>From CV</th></tr></thead><tbody>${personal.join("")}</tbody></table>${p.start_date ? '<div class="hint">The first job date sets your years of experience.</div>' : ""}`)}
    ${lists}${tg}
    <div class="ci-foot"><button class="btn btn-ghost" id="ci-back">Choose another file</button><span class="spacer"></span><button class="btn btn-green" id="ci-apply">Apply selected</button></div><div class="hint err" id="ci-err"></div>`);
  document.querySelectorAll("[data-ci]").forEach((s) => (s.onchange = () => { CI.choices[s.dataset.ci] = s.value; s.closest(".ci-sec").classList.toggle("off", s.value === "skip"); }));
  $("ci-back").onclick = () => { CI.res = null; ciPaint(); };
  $("ci-apply").onclick = async () => {
    $("ci-apply").disabled = true;
    try {
      const out = await api("/api/cv/import/apply", { proposal: CI.res.proposal, choices: CI.choices });
      if (!out.ok) { $("ci-err").textContent = out.error; $("ci-apply").disabled = false; return; }
      $("dlg").close(); await loadProfile(); S.deck = null; await refreshHome(); SE.draft = null;
      toast(out.saved.length ? `Saved: ${out.saved.join(" and ")}. Check the tabs and adjust.` : "Nothing selected, nothing changed."); paintProfile();
    } catch (e) { $("ci-err").textContent = e.message; $("ci-apply").disabled = false; }
  };
}
