// Small tools shared by the other files.

// Makes an HTML element. Text is always added as plain text, never as HTML, so a
// headline containing code can't do anything on our page.
export function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (value === true) node.setAttribute(name, "");
    else if (value !== false && value != null) node.setAttribute(name, value);
  }
  node.append(...children.flat(Infinity).filter((child) => child != null));
  return node;
}

export function percent(value, decimals = 1) {
  const text = (value * 100).toFixed(decimals);
  return `${Number(text) > 0 ? "+" : ""}${Number(text) === 0 ? (0).toFixed(decimals) : text}%`;
}

export const chance = (value) => `${(value * 100).toFixed(1)}%`;

export function niceDate(iso, format = { month: "short", day: "numeric", year: "numeric" }) {
  return new Date(`${iso}T12:00:00`).toLocaleDateString("en-US", format);
}

export async function getJson(address, options) {
  const reply = await fetch(address, options);
  if (!reply.ok) {
    const body = await reply.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "The server had a problem.");
  }
  return reply.json();
}

// The watchlist lives in this browser only.
const KEY = "watchlist";
export function watchlist() {
  try { return JSON.parse(localStorage.getItem(KEY)) ?? []; } catch { return []; }
}
export function toggleWatch(ticker) {
  const list = watchlist();
  const next = list.includes(ticker) ? list.filter((t) => t !== ticker) : [...list, ticker];
  localStorage.setItem(KEY, JSON.stringify(next));
  return next.includes(ticker);
}
