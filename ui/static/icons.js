/* Icons instead of words: one set of line icons, icon buttons with tooltips, and the small marks next to a company name
   (platform, lightning = applied for on the board, envelope = recruiter email in the posting). Every icon has a title for hover and screen readers. */
const IC = {
  bolt: "M13 2L4 14h7l-1 8 9-12h-7z", mail: "M3 6h18v12H3zM3 7l9 6 9-6", check: "M5 12l5 5 9-10", x: "M6 6l12 12M18 6L6 18",
  undo: "M9 7L4 12l5 5M4 12h9a5 5 0 0 1 0 10", refresh: "M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7", send: "M4 12l16-8-6 16-3-7z",
  link: "M14 4h6v6M20 4L10 14M18 14v6H4V6h6", ban: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM5.6 5.6l12.8 12.8",
  done: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM8 12l3 3 5-6", clock: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 7v5l3 2",
  pen: "M4 20l4-1 11-11-3-3L5 16z", alert: "M12 8v5M12 17h.01M4 20h16L12 4z", spark: "M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2z",
  home: "M4 11l8-7 8 7M6 10v10h12V10", hybrid: "M4 11l8-7 8 7M6 10v10h12V10M12 14v6", building: "M5 21V4h9v17M14 9h5v12M8 8h2M8 12h2M8 16h2",
  copy: "M9 9h11v11H9zM5 15V4h11", heart: "M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.5A4 4 0 0 1 19 10c0 5.6-7 10-7 10z", eye: "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z",
  xcircle: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM9 9l6 6M15 9l-6 6",
};
const ico = (n, cls = "") => `<svg class="ic ${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="${IC[n]}"/></svg>`;
// icon-only button (or link when href is given); tone: "", green, red
function iconBtn(name, title, { attrs = "", tone = "", href = "" } = {}) {
  const cls = `ib ${tone}`, t = esc(title), cap = esc(String(title).split(/[:(]/)[0].trim());
  return href ? `<a class="${cls}" href="${esc(safeUrl(href))}" target="_blank" rel="noopener noreferrer" title="${t}" aria-label="${t}" data-cap="${cap}" ${attrs}>${ico(name)}</a>`
    : `<button type="button" class="${cls}" title="${t}" aria-label="${t}" data-cap="${cap}" ${attrs}>${ico(name)}</button>`;
}

// ---- marks beside the company name ----
const PLATFORM = {  // monogram on a coloured disc; hover shows the full name
  indeed: ["Indeed", "I", "#2557a7"], naukri: ["Naukri", "N", "#4a90e2"], glassdoor: ["Glassdoor", "G", "#0caa41"], linkedin: ["LinkedIn", "in", "#0a66c2"],
  foundit: ["Foundit", "F", "#7b3fe4"], wellfound: ["Wellfound", "W", "#d9534f"], greenhouse: ["Greenhouse", "Gh", "#3b8f6b"], lever: ["Lever", "Lv", "#555"],
  ashby: ["Ashby", "As", "#6b5bd6"], remotive: ["Remotive", "Rm", "#e0793b"], remoteok: ["RemoteOK", "Ro", "#e0493b"],
};
function platMark(sources) {
  const names = [...new Set(String(sources || "").split(";").map((x) => x.replace("-alert", "").trim()).filter(Boolean))];
  if (!names.length) return "";
  const p = PLATFORM[names[0]] || [names[0], names[0].slice(0, 1).toUpperCase(), "#777"];
  const all = names.map((n) => (PLATFORM[n] ? PLATFORM[n][0] : n)).join(", ");
  return `<span class="plat" style="background:${p[2]}" title="Found on ${esc(all)}">${esc(p[1])}</span>${names.length > 1 ? `<span class="plat-n" title="${esc(all)}">+${names.length - 1}</span>` : ""}`;
}
// the apply link is on Naukri, Indeed or Glassdoor itself: the board takes the application, no new company profile to create
const BOARD_APPLY = /(^|\.)(naukri|indeed|glassdoor)\./;
function onBoard(r) { try { return BOARD_APPLY.test(new URL(r.apply_url || r.url).hostname); } catch (e) { return false; } }
const rowIcons = (r) => `<span class="rowic">${platMark(r.sources)}${onBoard(r) ? `<span class="ri bolt" title="Applied for on the board: no company profile to create">${ico("bolt")}</span>` : ""}${r.contact ? `<span class="ri mail" title="Recruiter email in the posting">${ico("mail")}</span>` : ""}</span>`;
const MODE = { remote: ["Remote", "home"], hybrid: ["Hybrid", "hybrid"], onsite: ["On-site", "building"] };
const modeMark = (m) => (MODE[m] ? `<span class="mode ${m}" title="${MODE[m][0]}" aria-label="${MODE[m][0]}">${ico(MODE[m][1])}</span>` : "");
