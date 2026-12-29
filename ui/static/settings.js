// ---------- vocabulary proposals (Settings) ----------
async function loadVocab() {
  try { S.vocab = (await api(`/api/vocab?profile=${encodeURIComponent(S.profile)}`)).terms; } catch (e) { S.vocab = []; }
  const box = $("vocab-box"); if (!box) return;
  box.innerHTML = S.vocab.length ? S.vocab.slice(0, 20).map((t) => `<div class="vrow"><b>${esc(t.term)}</b><span class="muted">seen in ${t.jobs_seen} postings</span>
    <button class="btn btn-green btn-sm" data-vt="${esc(t.term)}" data-vs="accepted">Add as skill</button><button class="btn btn-ghost btn-sm" data-vt="${esc(t.term)}" data-vs="rejected">Not a skill</button></div>`).join("")
    : '<div class="hint">No new terms. Proposals appear when a technology shows up in 4 or more postings.</div>';
  box.querySelectorAll("[data-vt]").forEach((b) => (b.onclick = async () => { b.disabled = true; await api("/api/vocab/decide", { term: b.dataset.vt, status: b.dataset.vs }); toast(b.dataset.vs === "accepted" ? "Added; jobs re-scored" : "Hidden"); await loadVocab(); }));
}


function settingsHtml() {
  const d = S.data, g = d.google, st = d.settings;
  const cs = g.connect || {};
  return `
  <div class="page-head"><h1>Settings</h1><span class="muted">Profile ${esc(d.profile)}</span></div>
  <section class="card"><div class="card-label">AI providers <span class="muted">who writes your letters and CV text, in this order</span></div><div id="ai-box" class="ai-box"><div class="hint">Checking sign-ins…</div></div></section>
  <div class="set-grid">
    <section class="card"><div class="card-label">Google account</div>
      <div class="conn"><span class="pill ${g.connected ? "on" : "off"}"><i class="dot"></i>${g.connected ? "Connected" : "Not connected"}</span>
        <span>${g.client_file ? "OAuth client found" : "OAuth client missing"}</span>
        <span class="pill ${g.gmail ? "on" : "off"}"><i class="dot"></i>${g.gmail ? "Gmail (read only) allowed" : "Gmail not allowed yet: click Reconnect"}</span></div>
      <div class="row-inline">
        <button class="btn btn-green" id="g-connect" ${g.client_file ? "" : "disabled"}>${g.connected ? "Reconnect" : "Connect with Google"}</button>
        ${g.connected ? '<button class="btn btn-ghost" id="g-disc">Disconnect</button>' : ""}</div>
      <div class="hint ${cs.status === "error" ? "err" : ""}" id="g-msg">${esc(cs.message || (g.error || ""))}</div>
      <details class="help" ${g.client_file ? "" : "open"}><summary>First-time setup (once per Google account)</summary>
        <ol class="steps-list">
          <li>Open Google Cloud Console, create a project, enable the <b>Google Docs API</b> and <b>Google Drive API</b>.</li>
          <li>OAuth consent screen: add yourself as a test user (or publish the app as "In production" so the sign-in does not expire after 7 days).</li>
          <li>Credentials, create <b>OAuth client ID</b>, type <b>Desktop app</b>, download the JSON.</li>
          <li>Save it as <code>profiles/${esc(d.profile)}/google_credentials.json</code>, reload this page, then click Connect with Google.</li>
        </ol></details></section>
    <section class="card"><div class="card-label">Google Drive</div>
      <label class="fld"><span>Drive folder for generated CVs <small>link or folder id</small></span>
        <input type="text" id="s-folder" value="${esc(st.drive_folder)}" placeholder="https://drive.google.com/drive/folders/..."></label>
      <label class="fld"><span>Base CV (template) Google Doc <small>link or id; never edited, only copied</small></span>
        <input type="text" id="s-template" value="${esc(st.template_doc)}" placeholder="https://docs.google.com/document/d/..."></label>
      <div class="row-inline"><button class="btn btn-green" id="s-save">Save</button>
        <span class="muted">${st.folder_ok ? "Folder set" : "No folder (CVs go to Drive root)"} - ${st.template_ok ? "template set" : "template missing"}</span></div>
      <div class="hint" id="s-msg"></div></section>
  </div>
  <section class="card"><div class="card-label">Phone access</div><div id="ph-box" class="hint">Checking...</div></section>
  <section class="card"><div class="card-label">Your data</div>
    <div class="hint" id="bk-info">Checking backups...</div>
    <div class="row-inline"><button class="btn btn-ghost" id="bk-now">Back up now</button>
      <a class="btn btn-ghost" id="bk-csv" href="/api/export.csv?profile=${encodeURIComponent(d.profile)}" download="jobs-export.csv">Export jobs (CSV)</a></div>
    <div class="hint">A backup is a copy of the whole job database (jobs, scores, marks, applications). One is taken automatically each day the app starts; the newest 7 are kept in the profile's backups folder.</div></section>
  <section class="card"><div class="card-label">Skill vocabulary proposals</div><div id="vocab-box" class="hint">Looking for new terms...</div>
    <div class="hint">Technologies that appear in several postings but are not in the skill list. Add one if it is a real skill; add it to your profile too if you have it.</div></section>
  <p class="hint">${esc(S.config.name)} v${esc(S.config.version)}${S.config.author ? " - " + esc(S.config.author) : ""}. App name, author, ports and API settings live in the .env file.</p>`;
}

function pollConnect() {
  clearInterval(S.polling); let n = 0;
  S.polling = setInterval(async () => {
    n++; await load();
    const c = S.data.google.connect;
    if (S.data.google.connected || c.status === "error" || n > 90) { clearInterval(S.polling); if (location.hash === "#settings") render(); toast(S.data.google.connected ? "Google connected" : c.message || "Not connected"); }
  }, 2000);
}

function settingsWire() {
  loadVocab(); aiLoad(); bkLoad(); phLoad();
  $("bk-now").onclick = async () => { await api("/api/backup", {}); await bkLoad(); toast("Backup saved"); };
  $("s-save").onclick = async () => {
    const r = await api("/api/settings", { drive_folder: $("s-folder").value, template_doc: $("s-template").value });
    $("s-msg").className = "hint " + (r.ok ? "" : "err"); $("s-msg").textContent = r.ok ? "Saved." : r.error;
    if (r.ok) { await load(); toast("Settings saved"); }
  };
  if ($("g-connect")) $("g-connect").onclick = async () => {
    const r = await api("/api/google/connect", {});
    $("g-msg").className = "hint " + (r.status === "error" ? "err" : ""); $("g-msg").textContent = r.message;
    if (r.status === "waiting") pollConnect();
  };
  if ($("g-disc")) $("g-disc").onclick = async () => { await api("/api/google/disconnect", {}); await load(); render(); };
}

// ---------- AI providers: who writes your letters, signed in or not, and in what order ----------
const AI = { data: null, busy: {}, res: {} };
async function aiLoad() {
  if ($("ai-box")) $("ai-box").innerHTML = '<div class="hint">Checking sign-ins…</div>';
  try { AI.data = await api("/api/ai"); } catch (e) { if ($("ai-box")) $("ai-box").innerHTML = `<div class="hint err">${esc(e.message)}</div>`; return; }
  aiPaint();
}
function aiPill(p) {
  if (!p.installed) return '<span class="pill-s bad">Not installed</span>';
  return p.connected === true ? '<span class="pill-s ok">Signed in</span>' : p.connected === false ? '<span class="pill-s bad">Not signed in</span>' : '<span class="pill-s off">Unknown</span>';
}
function aiPaint() {
  const box = $("ai-box"); if (!box || !AI.data) return;
  const ps = AI.data.providers, on = ps.filter((p) => p.enabled).length;
  box.innerHTML = ps.map((p, i) => { const r = AI.res[p.name], b = AI.busy[p.name];
    return `<div class="ai-row ${p.enabled ? "on" : ""}"><label class="se-sw" title="${p.enabled ? "Used" : "Not used"}"><input type="checkbox" data-aien="${p.name}" ${p.enabled ? "checked" : ""}><i></i></label>
      <div class="ai-t"><b>${esc(p.label)} ${p.enabled ? `<em>#${ps.filter((x) => x.enabled).indexOf(p) + 1}</em>` : ""}</b><span>${esc(p.note)}</span>
        <span class="ai-st">${aiPill(p)} <span class="muted">${esc(p.detail)}</span></span>
        ${r ? `<span class="${r.ok ? "ai-ok" : "ai-bad"}">${r.ok ? `Test passed in ${r.secs} s` : esc(r.error || "Test failed")}</span>` : ""}
        ${p.connected === false || (p.installed && p.connected === null) ? `<span class="hint">To sign in again: run <code>${esc(p.login)}</code> in a terminal, or press Reconnect.</span>` : ""}</div>
      <div class="ai-act"><button class="btn btn-ghost btn-xs" data-aimv="${p.name}" data-d="-1" ${!p.enabled || i === 0 ? "disabled" : ""} title="Try earlier">↑</button><button class="btn btn-ghost btn-xs" data-aimv="${p.name}" data-d="1" ${!p.enabled || i >= on - 1 ? "disabled" : ""} title="Try later">↓</button>
        <button class="btn btn-ghost btn-xs" data-aitest="${p.name}" ${!p.installed || b ? "disabled" : ""}>${b === "test" ? "Testing…" : "Test"}</button>
        <button class="btn btn-ghost btn-xs" data-aire="${p.name}" ${!p.installed ? "disabled" : ""}>Reconnect</button></div></div>`; }).join("")
    + `<div class="row-inline"><button class="btn btn-ghost btn-sm" id="ai-check">Check again</button><span class="hint">Checks use each tool's own sign-in command, no AI call. Test sends one tiny real request.</span></div>`;
  box.querySelectorAll("[data-aien]").forEach((c) => (c.onchange = () => aiSave(c.dataset.aien, c.checked ? "on" : "off")));
  box.querySelectorAll("[data-aimv]").forEach((b) => (b.onclick = () => aiSave(b.dataset.aimv, Number(b.dataset.d))));
  box.querySelectorAll("[data-aitest]").forEach((b) => (b.onclick = async () => { const n = b.dataset.aitest; AI.busy[n] = "test"; aiPaint(); try { AI.res[n] = await api("/api/ai/test", { name: n }); } catch (e) { AI.res[n] = { ok: false, error: e.message }; } AI.busy[n] = ""; aiPaint(); }));
  box.querySelectorAll("[data-aire]").forEach((b) => (b.onclick = async () => { const r = await api("/api/ai/reconnect", { name: b.dataset.aire }); toast(r.ok ? r.message : r.error); }));
  $("ai-check").onclick = aiLoad;
}
async function aiSave(name, how) {
  const cur = AI.data.providers.filter((p) => p.enabled).map((p) => p.name);
  let next = cur.slice();
  if (how === "on") next.push(name); else if (how === "off") next = next.filter((n) => n !== name);
  else { const i = next.indexOf(name), j = i + how; if (i < 0 || j < 0 || j >= next.length) return; [next[i], next[j]] = [next[j], next[i]]; }
  const r = await api("/api/ai/order", { order: next });
  if (!r.ok) { toast(r.error); aiPaint(); return; }
  const by = Object.fromEntries(AI.data.providers.map((p) => [p.name, p]));
  AI.data.providers = [...r.order.map((n) => ({ ...by[n], enabled: true })), ...AI.data.providers.filter((p) => !r.order.includes(p.name)).map((p) => ({ ...p, enabled: false }))];
  toast("Saved: " + r.order.join(" then ")); aiPaint();
}
PAGES.settings = { html: settingsHtml, wire: settingsWire };


async function bkLoad() {
  const r = await fetch("/api/backup?profile=" + encodeURIComponent(S.profile)).then(x => x.json());
  if ($("bk-info")) $("bk-info").textContent = r.count ? `${r.count} backup(s), latest ${r.latest} (${r.size_kb} KB).` : "No backup yet.";
}

// Phone access: a PIN per profile, set here on the PC; phones sign in with it. Remote devices can only sign out here.
async function phLoad() {
  const box = $("ph-box"); if (!box) return;
  const a = await (await fetch("/api/auth" + q({}))).json();
  if (!a.local) {
    box.innerHTML = `This phone is signed in. The PIN and the other phone settings are changed on the PC. <div class="row-inline"><button class="btn btn-ghost" id="ph-out">Sign out of this phone</button></div>`;
    $("ph-out").onclick = async () => { await api("/api/logout", {}); location.reload(); };
    return;
  }
  const hosts = a.allowed_hosts.length ? `Allowed names: <code>${a.allowed_hosts.map(esc).join(", ")}</code>.` : "No phone name is allowed yet (ALLOWED_HOSTS in .env), so the app answers only on this PC.";
  box.innerHTML = `<div>${a.has_pin ? "A PIN is set for this profile." : "No PIN yet: phones cannot sign in."} ${hosts}</div>
    <div class="row-inline"><input type="password" id="ph-pin" class="field" placeholder="New PIN (${a.min_pin}+ characters)" autocomplete="new-password">
      <button class="btn btn-green" id="ph-save">${a.has_pin ? "Change PIN" : "Set PIN"}</button>
      ${a.has_pin ? '<button class="btn btn-ghost" id="ph-all">Sign out all phones</button>' : ""}</div>
    <div class="hint err" id="ph-msg"></div>
    <details class="help"><summary>Set up the phone (once)</summary><ol class="steps-list">
      <li>Install Tailscale on this PC and on your phone, sign in to the same account on both.</li>
      <li>On the PC run <code>tailscale serve --bg 8765</code>. It prints a name like <code>my-pc.tail1234.ts.net</code>. Never use Funnel: that is public.</li>
      <li>Put that name in <code>.env</code> as <code>ALLOWED_HOSTS=my-pc.tail1234.ts.net</code>, then restart the app.</li>
      <li>Set a PIN here, then open <code>https://my-pc.tail1234.ts.net</code> on the phone and sign in. Add it to the home screen from the browser menu.</li>
      <li>Optional: <code>KEEP_AWAKE=1</code> in <code>.env</code> stops the PC from sleeping while the app runs.</li></ol></details>`;
  $("ph-save").onclick = async () => {
    const r = await api("/api/auth/pin", { pin: $("ph-pin").value });
    if (!r.ok) { $("ph-msg").textContent = r.error; return; }
    toast("PIN saved. Phones must sign in again."); phLoad();
  };
  if ($("ph-all")) $("ph-all").onclick = async () => { await api("/api/auth/signout-all", {}); toast("All phones signed out"); };
}
