/* Small SVG charts (no library). Colours are CSS variables so dark / light themes just work. */
const COL = { green: "var(--green)", blue: "var(--blue)", amber: "var(--amber)", red: "var(--red)", violet: "var(--violet)", pink: "var(--pink)", grey: "var(--ink-3)", line: "var(--card-3)" };

// segments: [{v, color, label}]. centre: {big, small}
function donut(segs, { size = 120, thick = 14, big = "", small = "" } = {}) {
  const r = (size - thick) / 2, c = 2 * Math.PI * r, tot = segs.reduce((a, s) => a + s.v, 0);
  let off = 0;
  const arcs = tot ? segs.filter((s) => s.v > 0).map((s) => {
    const len = (s.v / tot) * c, el = `<circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke-width="${thick}" style="stroke:${s.color};stroke-dasharray:${Math.max(0, len - 2)} ${c};stroke-dashoffset:${-off}" transform="rotate(-90 ${size / 2} ${size / 2})"><title>${esc(s.label)}: ${s.v}</title></circle>`;
    off += len; return el;
  }).join("") : "";
  return `<svg class="donut" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}"><circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke-width="${thick}" style="stroke:${COL.line}"/>${arcs}
    <text x="50%" y="${small ? "48%" : "54%"}" text-anchor="middle" class="d-big">${esc(big)}</text>${small ? `<text x="50%" y="66%" text-anchor="middle" class="d-small">${esc(small)}</text>` : ""}</svg>`;
}
const legend = (segs) => `<div class="legend">${segs.map((s) => `<span><i style="background:${s.color}"></i>${esc(s.label)} <b>${s.v}</b></span>`).join("")}</div>`;

// horizontal progress bar 0..1 (animated width)
const progress = (frac, color = COL.green) => `<div class="prog"><i style="width:${Math.round(Math.max(0, Math.min(1, frac)) * 100)}%;background:${color}"></i></div>`;

// funnel: [[label, n]] as shrinking bars
function funnelBars(items) {
  const max = Math.max(1, ...items.map((i) => i[1]));
  return `<div class="funnel">${items.map(([l, n], i) => `<div class="fn"><span class="fn-l">${esc(l)}</span><div class="fn-bar"><i style="width:${Math.max(3, (n / max) * 100)}%;opacity:${1 - i * 0.1}"></i></div><b>${n}</b></div>`).join("")}</div>`;
}

// sparkline of [[label, n]]
function spark(points, { w = 240, h = 56 } = {}) {
  const max = Math.max(1, ...points.map((p) => p[1])), step = w / Math.max(1, points.length - 1);
  const xy = points.map((p, i) => [i * step, h - 6 - (p[1] / max) * (h - 14)]);
  const line = xy.map((p) => p.join(",")).join(" ");
  return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none"><polygon points="0,${h} ${line} ${w},${h}" class="sp-area"/><polyline points="${line}" class="sp-line"/>
    ${xy.map((p, i) => `<circle cx="${p[0]}" cy="${p[1]}" r="2.4" class="sp-dot"><title>${esc(points[i][0])}: ${points[i][1]}</title></circle>`).join("")}</svg>`;
}

// daily activity: shortlisted (yellow) and applied (green) bars side by side, 7-day average of applied as a dashed line.
// points: [[iso date, shortlisted, applied, avg7], ...]
function activityBars(points, { w = 640, h = 190 } = {}) {
  const L = 30, R = 8, T = 14, B = 22, n = points.length, pw = (w - L - R) / n, bw = Math.min(14, pw * 0.38);
  const maxv = Math.max(4, ...points.map((p) => Math.max(p[1], p[2], p[3]))), step = [1, 2, 5, 10, 20, 25, 50, 100].find((s) => maxv / s <= 4) || 100, top = Math.ceil(maxv / step) * step;
  const y = (v) => T + (h - T - B) * (1 - v / top), ticks = []; for (let v = 0; v <= top; v += step) ticks.push(v);
  const fmt = (iso) => new Date(iso + "T00:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short" });
  const cx = (i) => L + pw * i + pw / 2;
  const every = Math.max(1, Math.ceil(n / 7)), shown = points.map((_, i) => i).filter((i) => (n - 1 - i) % every === 0);
  const bar = (i, v, k, dx) => v ? `<rect x="${cx(i) + dx}" y="${y(v)}" width="${bw}" height="${Math.max(2, y(0) - y(v))}" rx="2.5" class="${k}"/>` : "";
  const line = points.map((p, i) => `${i ? "L" : "M"}${cx(i).toFixed(1)},${y(p[3]).toFixed(1)}`).join(" ");
  return `<svg class="ob" viewBox="0 0 ${w} ${h}" role="img" aria-label="Shortlisted and applied jobs per day with a 7-day average of applied">
    ${ticks.map((v) => `<line x1="${L}" x2="${w - R}" y1="${y(v)}" y2="${y(v)}" class="ob-g"/><text x="${L - 6}" y="${y(v) + 3}" text-anchor="end" class="ob-y">${v}</text>`).join("")}
    ${points.map((p, i) => `<g><title>${fmt(p[0])}: ${p[2]} applied, ${p[1]} shortlisted, 7-day average ${p[3]}</title><rect x="${L + pw * i}" y="${T}" width="${pw}" height="${h - T - B}" class="ob-hit"/>
      ${bar(i, p[1], "ob-s", -bw - 1)}${bar(i, p[2], "ob-a", 1)}</g>`).join("")}
    <path d="${line}" class="ob-l"/>
    ${shown.map((i) => `<text x="${cx(i)}" y="${h - 6}" text-anchor="middle" class="ob-x">${fmt(points[i][0])}</text>`).join("")}</svg>`;
}

// one stacked bar split by platform: [{platform, found, errors}] -> colours cycle
const PLAT_COL = [COL.green, COL.blue, COL.violet, COL.amber, COL.pink, COL.red, COL.grey];
function stacked(platforms) {
  const tot = platforms.reduce((a, p) => a + p.found, 0) || 1;
  return `<div class="stack">${platforms.map((p, i) => `<i style="width:${Math.max(1.5, (p.found / tot) * 100)}%;background:${PLAT_COL[i % PLAT_COL.length]}" title="${esc(p.platform)}: ${p.found}"></i>`).join("")}</div>`;
}
