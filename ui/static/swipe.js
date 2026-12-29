// ---------- swipe deck ----------
const subBar = (n, v) => `<div class="sub"><span>${n}</span><div class="fn-bar"><i style="width:${Math.max(3, v || 0)}%"></i></div><b>${v ?? "-"}</b></div>`;
const chips = (csv, cls) => String(csv || "").split(", ").filter(Boolean).slice(0, 8).map((x) => `<span class="chip-s ${cls}">${esc(x)}</span>`).join("");
function cardHtml(r, depth) {
  const danger = S.deckKind === "danger";
  return `<article class="swipe-card ${depth ? "behind" : ""}" ${depth ? "" : 'id="top-card"'} style="--d:${depth}">
    <div class="sc-stamp like">LIKE</div><div class="sc-stamp nope">SKIP</div>
    <header><div class="sc-score ${scClass(r)}"><b>${r.score}</b><small>${danger ? "stretch" : "match"}</small></div>
      <div><h2>${esc(r.title)}</h2><div class="muted">${esc(r.company)} - ${esc(r.location)} ${rowIcons(r)}</div>
      <div class="badges">${freshBadge(r)}<span class="badge">${r.age >= 0 ? r.age + "d old" : "age ?"}</span></div></div></header>
    ${danger ? `<p class="hint">Danger zone: asks for more experience than you have. A like goes to your watchlist, not to CV generation. ${esc(r.gate_reason || "")}</p>` : ""}
    <p class="sc-why">${esc(r.why)}</p>
    <div class="sc-subs">${subBar("Skills", r.skills)}${subBar("Level", r.level)}${subBar("Alignment", r.alignment)}</div>
    <div class="rq-badges">${reqBadges(r.req)}</div>${reqSkills(r.req)}
    <div class="sc-actions">${iconBtn("link", "Open the job page", { href: r.url })}${iconBtn("eye", "Read the posting here (Space)", { attrs: 'id="sc-more"' })}</div>
    <pre class="sc-jd" id="sc-jd" hidden></pre>
  </article>`;
}
function swipePage() {
  const d = S.deck;
  if (!d) return '<div class="page-head"><h1>Swipe</h1></div><div class="empty">Loading...</div>';
  const L = d.learn, cards = d.cards;
  const tabs = `<div class="chips"><button class="chip ${S.deckKind === "main" ? "active" : ""}" data-deck="main">Apply deck <span class="count" title="Good matches waiting, the same number as the Swipe badge">${d.good_left}</span>${d.main_left > d.good_left ? `<span class="muted"> +${d.main_left - d.good_left} weak</span>` : ""}</button>
    <button class="chip ${S.deckKind === "danger" ? "active" : ""}" data-deck="danger">Danger zone <span class="count">${d.danger_left}</span></button></div>`;
  const acc = L.cv_accuracy !== null && L.cv_accuracy !== undefined ? ` - last check: predicted ${Math.round(L.cv_accuracy * 100)}% of your swipes` : "";
  const learn = `${L.swipes} swipes - model ${esc(L.model)} - ` + (L.swipes < 20 ? `${L.next_in} more swipes before it starts learning from you` : `next update in ${L.next_in} swipes${acc}`);
  const stack = cards.length ? `<div class="deck">${cards.slice(1, 3).reverse().map((r, i, a) => cardHtml(r, a.length - i)).join("")}${cardHtml(cards[0], 0)}</div>`
    : `<div class="empty">No more cards. Fetch new jobs, or switch deck.</div>`;
  const off = cards.length ? "" : "disabled";
  return `<div class="page-head"><h1>Swipe</h1><span class="muted">${learn}</span></div>
    <section class="card">${tabs}
    <div class="swipe-wrap">${stack}
      <div class="swipe-btns"><button class="round nope" id="b-nope" title="Skip (Left arrow)" ${off}><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
        <button class="round small" id="b-undo" title="Undo (U)"><svg viewBox="0 0 24 24"><path d="M9 7L4 12l5 5"/><path d="M4 12h9a5 5 0 0 1 0 10"/></svg></button>
        <button class="round like" id="b-like" title="Like (Right arrow)" ${off}><svg viewBox="0 0 24 24"><path d="M5 12l5 5 9-10"/></svg></button></div>
      <div class="hint center">Left arrow skip - Right arrow like - U undo - Space read posting${S.deckKind === "danger" ? "" : ` - ${d.watchlist} on your watchlist`}</div>
    </div></section>`;
}
async function loadDeck(keepFirst) {
  const d = await api(`/api/deck?profile=${encodeURIComponent(S.profile)}&kind=${S.deckKind}`);
  if (keepFirst) { const i = d.cards.findIndex((c) => c.key === keepFirst); if (i > 0) d.cards.unshift(...d.cards.splice(i, 1)); }
  S.deck = d; S.swipes = 0;
}
async function doSwipe(decision) {
  const c = S.deck && S.deck.cards[0]; if (!c || S.busy) return;
  S.busy = true;
  const el = $("top-card");
  if (el) { el.classList.add(decision === "like" ? "fly-r" : "fly-l"); await new Promise((r) => setTimeout(r, 220)); }
  try {
    const r = await api("/api/swipe", { key: c.key, decision });
    S.swipes = (S.swipes || 0) + 1;
    if (r.retrained) toast(`Model updated: ${r.retrained.version} (${Math.round(r.retrained.cv_accuracy * 100)}% of your swipes predicted)`);
    if (r.retrained || S.deck.cards.length < 5 || S.swipes >= 10) await loadDeck();
    else { const d = await api(`/api/deck?profile=${encodeURIComponent(S.profile)}&kind=${S.deckKind}`); S.deck.cards.shift(); S.deck.learn = d.learn; S.deck.main_left = d.main_left; S.deck.danger_left = d.danger_left; S.deck.watchlist = d.watchlist; }
    refreshHome();
  } catch (e) { toast("Could not save: " + e.message); await loadDeck(); }
  S.busy = false; paintSwipe();
}
async function doUndo() {
  if (S.busy) return;
  const r = await api("/api/undo", {});
  if (!r.key) { toast("Nothing to undo"); return; }
  await loadDeck(r.key); refreshHome(); toast("Undone"); paintSwipe();
}
function wireSwipe() {
  document.querySelectorAll("[data-deck]").forEach((b) => (b.onclick = async () => { S.deckKind = b.dataset.deck; S.deck = null; await loadDeck(); paintSwipe(); }));
  if ($("b-nope")) $("b-nope").onclick = () => doSwipe("dislike");
  if ($("b-like")) $("b-like").onclick = () => doSwipe("like");
  $("b-undo").onclick = doUndo;
  if ($("sc-more")) $("sc-more").onclick = toggleJd;
  const el = $("top-card"); if (!el) return;
  let x0 = null, dx = 0;
  el.onpointerdown = (e) => { if (e.target.closest("a,button")) return; x0 = e.clientX; el.setPointerCapture(e.pointerId); el.style.transition = "none"; };
  el.onpointermove = (e) => {
    if (x0 === null) return; dx = e.clientX - x0;
    el.style.transform = `translateX(${dx}px) rotate(${dx / 25}deg)`;
    el.classList.toggle("tilt-r", dx > 40); el.classList.toggle("tilt-l", dx < -40);
  };
  el.onpointerup = () => {
    if (x0 === null) return; x0 = null; el.style.transition = "";
    if (Math.abs(dx) > 110) { const d = dx > 0 ? "like" : "dislike"; dx = 0; doSwipe(d); }
    else { dx = 0; el.style.transform = ""; el.classList.remove("tilt-r", "tilt-l"); }
  };
}
async function toggleJd() {
  const box = $("sc-jd"), c = S.deck.cards[0]; if (!box || !c) return;
  if (!box.hidden) { box.hidden = true; $("sc-more").classList.remove("on"); return; }
  box.hidden = false; $("sc-more").classList.add("on"); box.textContent = "Loading...";
  try { box.textContent = (await api(`/api/job?profile=${encodeURIComponent(S.profile)}&key=${encodeURIComponent(c.key)}`)).jd || "No posting text stored."; } catch (e) { box.textContent = e.message; }
}
document.addEventListener("keydown", (e) => {
  if (location.hash !== "#swipe" || (e.target.closest && e.target.closest("input,select,textarea")) || e.ctrlKey || e.metaKey) return;
  if (e.key === "ArrowRight") doSwipe("like"); else if (e.key === "ArrowLeft") doSwipe("dislike");
  else if (e.key.toLowerCase() === "u") doUndo(); else if (e.key === " ") { e.preventDefault(); toggleJd(); }
});


function paintSwipe() { if (parseHash().route === "swipe") { $("page").innerHTML = swipePage(); wireSwipe(); } }
PAGES.swipe = { load: async () => { if (!S.deck) await loadDeck(); }, html: swipePage, wire: wireSwipe };
