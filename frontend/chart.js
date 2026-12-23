// Draws the "stock vs SPY" line chart as SVG.

import { el, percent, niceDate } from "./helpers.js";

const SVG = "http://www.w3.org/2000/svg";
const HEIGHT = 280;
const EDGE = { top: 12, right: 14, bottom: 26, left: 50 };

function svg(tag, attributes, text) {
  const node = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

// Round steps such as 5%, 10% or 20%, so the axis is easy to read.
function gridSteps(low, high) {
  const rough = (high - low) / 4;
  const size = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].map((n) => n * size).find((s) => s >= rough);
  const steps = [];
  for (let n = Math.floor(low / step); n <= Math.ceil(high / step); n++) steps.push(n * step);
  return steps;
}

export function drawChart(box, data, ticker) {
  const width = Math.max(box.clientWidth, 280);
  const last = data.dates.length - 1;
  const all = [...data.stock, ...data.spy];
  const steps = gridSteps(Math.min(...all), Math.max(...all));
  const low = steps[0], high = steps.at(-1);
  const x = (i) => EDGE.left + (i / last) * (width - EDGE.left - EDGE.right);
  const y = (v) => EDGE.top + ((high - v) / (high - low)) * (HEIGHT - EDGE.top - EDGE.bottom);

  const picture = svg("svg", {
    viewBox: `0 0 ${width} ${HEIGHT}`, role: "img", tabindex: 0,
    "aria-label": `${ticker} ${percent(data.stock[last])}, SPY ${percent(data.spy[last])} ` +
      `since ${niceDate(data.dates[0])}. Use the arrow keys to read each day.`,
  });
  for (const step of steps) {
    const isZero = Math.abs(step) < 1e-9;
    picture.append(
      svg("line", { x1: EDGE.left, x2: width - EDGE.right, y1: y(step), y2: y(step), class: isZero ? "zero" : "grid" }),
      svg("text", { x: EDGE.left - 8, y: y(step) + 4, "text-anchor": "end" }, percent(isZero ? 0 : step, 0)));
  }
  const labels = width < 500 ? 2 : 4;
  for (let n = 0; n <= labels; n++) {
    const i = Math.round((n / labels) * last);
    picture.append(svg("text", {
      x: x(i), y: HEIGHT - 6, "text-anchor": n === 0 ? "start" : n === labels ? "end" : "middle",
    }, niceDate(data.dates[i], { month: "short", year: "numeric" })));
  }
  const line = (values, color) => {
    const points = values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
    picture.append(
      svg("polyline", { points, class: "line", style: `stroke: var(${color})` }),
      svg("circle", { cx: x(last), cy: y(values[last]), r: 4, style: `fill: var(${color}); stroke: var(--surface); stroke-width: 2` }));
  };
  line(data.spy, "--spy");
  line(data.stock, "--stock");

  // The line that follows the mouse, finger or arrow keys.
  const cross = svg("line", { y1: EDGE.top, y2: HEIGHT - EDGE.bottom, class: "cross", visibility: "hidden" });
  picture.append(cross);
  const tip = el("div", { class: "tip", hidden: true });
  let current = last;

  function show(i) {
    current = Math.min(last, Math.max(0, i));
    cross.setAttribute("x1", x(current));
    cross.setAttribute("x2", x(current));
    cross.setAttribute("visibility", "visible");
    const row = (color, value, name) => el("div", {},
      el("span", { class: "key", style: `background: var(${color})` }),
      el("b", {}, percent(value)), ` ${name}`);
    tip.replaceChildren(el("div", { class: "soft" }, niceDate(data.dates[current])),
      row("--stock", data.stock[current], `${ticker}, $${data.price[current].toFixed(2)}`),
      row("--spy", data.spy[current], "SPY"));
    tip.hidden = false;
    const goLeft = x(current) > width / 2;
    tip.style.left = goLeft ? "" : `${x(current) + 12}px`;
    tip.style.right = goLeft ? `${width - x(current) + 12}px` : "";
  }
  function hide() {
    tip.hidden = true;
    cross.setAttribute("visibility", "hidden");
  }
  picture.addEventListener("pointermove", (event) => {
    const left = event.clientX - picture.getBoundingClientRect().left;
    show(Math.round(((left - EDGE.left) / (width - EDGE.left - EDGE.right)) * last));
  });
  picture.addEventListener("pointerleave", hide);
  picture.addEventListener("focus", () => show(current));
  picture.addEventListener("blur", hide);
  picture.addEventListener("keydown", (event) => {
    const move = { ArrowLeft: -1, ArrowRight: 1, Home: -Infinity, End: Infinity }[event.key];
    if (move === undefined) return;
    event.preventDefault();
    show(current + move);
  });
  box.replaceChildren(picture, tip);
}
