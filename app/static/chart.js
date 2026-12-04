// Reusable single-series line chart: inline SVG, no dependencies.
//
//   import { createLineChart } from "/static/chart.js";
//   const chart = createLineChart(container, {
//     formatValue: (v) => "$" + v.toFixed(2),       // tooltip, table, text summary
//     formatTick: (v, decimals) => "$" + v.toFixed(decimals),   // y-axis labels
//     pointLabel: (point, index, points) => "...", // tooltip and table row label
//     table: { headers: ["Date", "Value"] },       // optional "View as table" disclosure
//   });
//   chart.setData([{ date: "2026-11-30", value: 264.99 }, ...], { description: "AMZN weekly close" });
//   chart.clear();  chart.destroy();
//
// What it draws: a 2px line, hairline grid at round values, month labels, an end dot,
// and a crosshair + tooltip that snaps to the nearest point by mouse, touch or arrow keys
// (Home/End/Escape too). The SVG carries a text summary, and the optional table makes
// every value reachable without hovering. It redraws itself when its width changes.
// Styles live in chart.css and use Pico's CSS variables, with plain fallbacks.
//
// Options are a plain object so new ones (e.g. horizontal reference lines) can be added
// later without breaking callers.

const SVG_NS = "http://www.w3.org/2000/svg";
const MARGIN = { top: 10, right: 10, bottom: 24, left: 50 };

const monthFmt = new Intl.DateTimeFormat("en-US", { month: "short" });
const dayFmt = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric" });

const DEFAULTS = {
  formatValue: (v) => v.toLocaleString("en-US", { maximumFractionDigits: 2 }),
  formatTick: (v, decimals) => v.toFixed(decimals),
  pointLabel: (point) => dayFmt.format(point.date),
  table: null,
  height: (width) => (width < 576 ? 180 : 220),
};

// ---- Pure helpers (exported for tests) ------------------------------------------

// "YYYY-MM-DD" -> local Date. new Date("2026-11-23") would parse as UTC and can land on
// the previous day in US time zones. Dates pass through unchanged.
export function toDate(d) {
  if (d instanceof Date) return d;
  const [y, m, day] = d.split("-").map(Number);
  return new Date(y, m - 1, day);
}

// About `count` round-number ticks (1, 2, 2.5 or 5 x 10^n apart) inside [lo, hi], and
// how many decimals their labels need.
export function niceTicks(lo, hi, count = 4) {
  if (!(hi > lo)) return { ticks: [lo], decimals: Number.isInteger(lo) ? 0 : 2 };
  const raw = (hi - lo) / count, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((f) => f * mag).find((s) => s >= raw);
  const ticks = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) ticks.push(+v.toFixed(10));
  return { ticks, decimals: Number.isInteger(step) ? 0 : 2 };
}

// Index of the point nearest to plot x-coordinate `x`, for n points spread evenly over
// [left, left + width]. Clamped, so the pointer past either end still picks an end point.
export function nearestIndex(x, left, width, n) {
  if (n < 2) return 0;
  return Math.max(0, Math.min(n - 1, Math.round(((x - left) / width) * (n - 1))));
}

// One label at the first point of each new month (with the year in January), skipping
// any that would sit closer than `minGap` to the previous label or past `maxX`.
export function monthLabels(dates, positions, { minGap = 44, maxX = Infinity } = {}) {
  const labels = [];
  let last = -Infinity;
  for (let i = 1; i < dates.length; i++) {
    const d = dates[i];
    if (d.getMonth() === dates[i - 1].getMonth()) continue;
    if (positions[i] - last < minGap || positions[i] > maxX) continue;
    last = positions[i];
    labels.push({ index: i, text: monthFmt.format(d) + (d.getMonth() === 0 ? ` ${d.getFullYear()}` : "") });
  }
  return labels;
}

// ---- DOM helpers -----------------------------------------------------------------

const htmlEl = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;   // labels are data: never innerHTML
  return node;
};

const svgEl = (tag, attrs = {}) => {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
};

// ---- The chart -------------------------------------------------------------------

export function createLineChart(container, options = {}) {
  const opts = { ...DEFAULTS, ...options };
  container.classList.add("line-chart");

  const plot = htmlEl("div", "line-chart-plot");
  const tip = htmlEl("div", "line-chart-tip");
  tip.hidden = true;
  tip.append(htmlEl("strong"), htmlEl("span"));
  plot.append(tip);
  container.append(plot);

  let tbody = null;
  if (opts.table) {
    const details = htmlEl("details", "line-chart-table");
    const scroll = htmlEl("div", "line-chart-table-scroll");
    const table = htmlEl("table", "striped");
    const headRow = htmlEl("tr");
    for (const h of opts.table.headers ?? ["Date", "Value"]) {
      const th = htmlEl("th", "", h);
      th.scope = "col";
      headRow.append(th);
    }
    const thead = htmlEl("thead");
    thead.append(headRow);
    tbody = htmlEl("tbody");
    table.append(thead, tbody);
    scroll.append(table);
    details.append(htmlEl("summary", "", opts.table.summary ?? "View as table"), scroll);
    container.append(details);
  }

  let points = [];
  let description = "Line chart";
  let drawnWidth = null;
  const observer = new ResizeObserver(() => draw());
  observer.observe(plot);

  function setData(data, { description: desc } = {}) {
    points = data.map((p) => ({ date: toDate(p.date), value: p.value }));
    points.forEach((p, i) => { p.label = opts.pointLabel(p, i, points); });
    if (desc) description = desc;
    if (tbody) {
      tbody.replaceChildren(...points.slice().reverse().map((p) => {
        const tr = htmlEl("tr");
        tr.append(htmlEl("td", "", p.label), htmlEl("td", "", opts.formatValue(p.value)));
        return tr;
      }));
    }
    drawnWidth = null;
    draw();   // no-op while hidden; the ResizeObserver draws once it has a width
  }

  function clear() {
    points = [];
    drawnWidth = null;
    tip.hidden = true;
    plot.querySelector("svg")?.remove();
    tbody?.replaceChildren();
  }

  function destroy() {
    observer.disconnect();
    container.replaceChildren();
    container.classList.remove("line-chart");
  }

  function draw() {
    const W = plot.clientWidth, n = points.length;
    if (n < 2 || !W || W === drawnWidth) return;   // skip height-only resizes
    drawnWidth = W;
    const m = MARGIN, H = opts.height(W);
    const iw = W - m.left - m.right, ih = H - m.top - m.bottom, bottom = m.top + ih;
    const fv = opts.formatValue;

    const values = points.map((p) => p.value);
    const min = Math.min(...values), max = Math.max(...values);
    const pad = (max - min) * 0.08 || Math.abs(max) * 0.02 || 1, lo = min - pad, hi = max + pad;
    const x = (i) => m.left + (i * iw) / (n - 1);
    const y = (v) => m.top + ((hi - v) / (hi - lo)) * ih;

    const first = points[0], last = points[n - 1];
    const svg = svgEl("svg", {
      viewBox: `0 0 ${W} ${H}`, height: H, role: "img", tabindex: 0,
      "aria-label": `${description}, ${first.label} to ${last.label}: ${fv(first.value)} to ` +
        `${fv(last.value)}, low ${fv(min)}, high ${fv(max)}.` +
        (tbody ? " Values are in the table below." : ""),
    });
    const text = (content, attrs) => {
      const t = svgEl("text", { class: "lc-axis", ...attrs });
      t.textContent = content;
      return t;
    };

    // Y: hairline grid at round values, labels left of the plot.
    const { ticks, decimals } = niceTicks(lo, hi);
    for (const t of ticks) {
      svg.append(svgEl("line", { class: "lc-grid", x1: m.left, x2: W - m.right, y1: y(t), y2: y(t) }),
                 text(opts.formatTick(t, decimals),
                      { x: m.left - 8, y: y(t), "text-anchor": "end", "dominant-baseline": "middle" }));
    }
    // X: baseline plus month labels, thinned so they never collide.
    svg.append(svgEl("line", { class: "lc-grid", x1: m.left, x2: W - m.right, y1: bottom, y2: bottom }));
    const xs = points.map((_, i) => x(i));
    for (const { index, text: label } of monthLabels(points.map((p) => p.date), xs, { maxX: W - m.right - 14 })) {
      svg.append(text(label, { x: xs[index], y: H - 6, "text-anchor": "middle" }));
    }

    svg.append(svgEl("path", {
      class: "lc-line", d: points.map((p, i) => `${i ? "L" : "M"}${xs[i].toFixed(1)},${y(p.value).toFixed(1)}`).join(""),
    }));
    svg.append(svgEl("circle", { class: "lc-dot", cx: xs[n - 1], cy: y(last.value), r: 4 }));

    // Hover layer: hairline + dot + tooltip at the nearest point.
    const hair = svgEl("line", { class: "lc-crosshair", y1: m.top, y2: bottom, visibility: "hidden" });
    const marker = svgEl("circle", { class: "lc-dot", r: 4, visibility: "hidden" });
    svg.append(hair, marker);
    let active = null;
    const show = (i) => {
      active = Math.max(0, Math.min(n - 1, i));
      const p = points[active], px = xs[active];
      for (const [k, v] of [["x1", px], ["x2", px], ["visibility", "visible"]]) hair.setAttribute(k, v);
      for (const [k, v] of [["cx", px], ["cy", y(p.value)], ["visibility", "visible"]]) marker.setAttribute(k, v);
      tip.firstElementChild.textContent = fv(p.value);
      tip.lastElementChild.textContent = p.label;
      tip.hidden = false;
      const tw = tip.offsetWidth;
      tip.style.left = `${px + 12 + tw <= W ? px + 12 : px - 12 - tw}px`;   // flip near the right edge
    };
    const hide = () => {
      active = null;
      hair.setAttribute("visibility", "hidden");
      marker.setAttribute("visibility", "hidden");
      tip.hidden = true;
    };
    svg.addEventListener("pointermove", (e) => {
      const r = svg.getBoundingClientRect();
      show(nearestIndex(((e.clientX - r.left) * W) / r.width, m.left, iw, n));
    });
    svg.addEventListener("pointerleave", hide);
    svg.addEventListener("focus", () => show(active ?? n - 1));
    svg.addEventListener("blur", hide);
    svg.addEventListener("keydown", (e) => {
      const at = active ?? n - 1;
      const next = { ArrowLeft: at - 1, ArrowRight: at + 1, Home: 0, End: n - 1 }[e.key];
      if (next !== undefined) { e.preventDefault(); show(next); }
      else if (e.key === "Escape") hide();
    });

    hide();
    plot.querySelector("svg")?.remove();
    plot.prepend(svg);
  }

  return { setData, clear, destroy };
}
