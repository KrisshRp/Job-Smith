/* Phone behaviour: the More sheet (pages that do not fit the bottom bar, profile switch, theme, sign out, what the icons mean),
   swipe-down to close sheets, and the dimmed backdrop. All of it is inert on a wide screen. */
const MORE_LINKS = [["profile", "Profile"], ["cvs", "Domain CVs"], ["search", "Search setup"], ["settings", "Settings"]];
const LEGEND = [
  ["bolt", "bolt", "Applied for on Naukri, Indeed or Glassdoor itself: no company profile to create"],
  ["mail", "mail", "A recruiter email is in the posting"],
  ["spark", "spark", "New: posted in the last 3 days"], ["clock", "clock", "May be closed, or queued for a CV"],
  ["pen", "pen", "Writing the CV and letter"], ["check", "check", "Ready to send"], ["done", "done", "Applied"],
  ["alert", "alert", "Failed: retry"], ["xcircle", "xcircle", "Skipped"], ["ban", "ban", "Marked dead by you"],
  ["home", "home", "Remote"], ["hybrid", "hybrid", "Hybrid"], ["building", "building", "On-site"],
];

function closeSheets() {
  if (typeof drawerClose === "function" && P.open) drawerClose();
  const m = $("more"); if (m) m.hidden = true;
  $("sheet-bg").hidden = true;
}
function syncBackdrop() { $("sheet-bg").hidden = !(P.open || !$("more").hidden); }

// drag a sheet's handle downwards to close it
function dragClose(handle, sheet, close) {
  let y0 = null;
  handle.onpointerdown = (e) => { y0 = e.clientY; handle.setPointerCapture(e.pointerId); sheet.style.transition = "none"; };
  handle.onpointermove = (e) => { if (y0 !== null) sheet.style.transform = `translateY(${Math.max(0, e.clientY - y0)}px)`; };
  const end = (e) => {
    if (y0 === null) return;
    const dy = e.clientY - y0; y0 = null; sheet.style.transition = "transform .2s";
    if (dy > 90) { close(); setTimeout(() => { sheet.style.transform = ""; sheet.style.transition = ""; }, 250); } else sheet.style.transform = "";
  };
  handle.onpointerup = end; handle.onpointercancel = end;
}

async function openMore() {
  const m = $("more");
  const au = await fetch("/api/auth" + q({})).then((r) => r.json()).catch(() => ({ local: true }));
  const profs = (await fetch("/api/profiles").then((r) => r.json())).profiles;
  const navIco = (k) => (document.querySelector(`[data-nav="${k}"] svg`) || { outerHTML: "" }).outerHTML;
  m.innerHTML = `<div class="grab" id="more-grab"></div>
    <div class="more-grid">${MORE_LINKS.map(([k, n]) => `<a class="more-it" href="#${k}" data-mclose>${navIco(k)}<span>${n}</span></a>`).join("")}</div>
    ${profs.length > 1 ? `<label class="more-row"><span>Profile</span><select id="m-prof">${profs.map((p) => `<option ${p === S.profile ? "selected" : ""}>${esc(p)}</option>`).join("")}</select></label>` : ""}
    <div class="more-row"><span>${esc($("g-text").textContent)}</span><button class="btn btn-ghost btn-sm" id="m-theme">Theme</button>${au.local ? "" : '<button class="btn btn-ghost btn-sm" id="m-out">Sign out</button>'}</div>
    <details class="help"><summary>What the icons mean</summary><ul class="legend-list">${LEGEND.map(([i, , t]) => `<li>${ico(i)}<span>${esc(t)}</span></li>`).join("")}</ul>
      <p class="hint">On the job lists a small coloured disc shows where the job was found (I Indeed, N Naukri, G Glassdoor, in LinkedIn).</p></details>`;
  m.hidden = false; $("sheet-bg").hidden = false;
  m.querySelectorAll("[data-mclose]").forEach((a) => (a.onclick = () => closeSheets()));
  if ($("m-prof")) $("m-prof").onchange = (e) => { store.set("jobs-profile", e.target.value); location.reload(); };
  $("m-theme").onclick = () => $("theme-btn").click();
  if ($("m-out")) $("m-out").onclick = async () => { await api("/api/logout", {}); location.reload(); };
  dragClose($("more-grab"), m, closeSheets);
}

function mobileInit() {
  if ($("more-btn")) $("more-btn").onclick = (e) => { e.preventDefault(); $("more").hidden ? openMore() : closeSheets(); };
  $("sheet-bg").onclick = closeSheets;
  dragClose($("dr-grab"), $("drawer"), () => drawerClose());
  // the backdrop follows the job sheet
  new MutationObserver(syncBackdrop).observe($("drawer"), { attributes: true, attributeFilter: ["hidden"] });
  window.addEventListener("hashchange", () => { const m = $("more"); if (m && !m.hidden) closeSheets(); });
}
mobileInit();
