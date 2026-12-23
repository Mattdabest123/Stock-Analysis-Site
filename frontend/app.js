// Shows the right page for the address after the #, such as #/stock/AAPL.

import { drawChart } from "./chart.js";
import { chance, el, getJson, niceDate, percent, toggleWatch, watchlist } from "./helpers.js";

const main = document.querySelector("#main");
const MARK = { good: "▲ Good", neutral: "● Neutral", bad: "▼ Bad" };

// --- pieces used on several pages ---

function verdictLabel(verdict) {
  return el("span", { class: `verdict ${verdict ?? "none"}` }, MARK[verdict] ?? "No score");
}

function scale(stock, limits) {
  const band = `left: ${limits.bad * 100}%; width: ${(limits.good - limits.bad) * 100}%`;
  return el("div", { class: "scale", "aria-hidden": "true" },
    el("div", { class: "band", style: band }),
    stock.probability == null ? null
      : el("div", { class: `dot ${stock.verdict}`, style: `left: ${stock.probability * 100}%` }));
}

function stockRows(stocks, limits) {
  return el("ul", { class: "stocks" }, stocks.map((stock) => el("li", {},
    el("a", { href: `#/stock/${stock.ticker}` },
      el("span", {}, el("b", {}, stock.ticker), el("span", { class: "soft small" }, stock.name)),
      el("span", { class: "num price" }, `$${stock.price.toFixed(2)}`),
      scale(stock, limits),
      el("span", { class: "num" }, verdictLabel(stock.verdict),
        el("br"), stock.probability == null ? "" : chance(stock.probability))))));
}

const byProbability = (a, b) => (b.probability ?? -1) - (a.probability ?? -1);

// --- Stocks (home) ---

async function homePage() {
  const { stocks, limits } = await getJson("/api/stocks");
  const count = (verdict) => stocks.filter((s) => s.verdict === verdict).length;
  let filter = null;
  const results = el("div");
  const search = el("input", {
    type: "search", placeholder: "Search by company or ticker", "aria-label": "Search stocks",
    oninput: update,
  });
  const buttons = ["good", "neutral", "bad"].map((verdict) => el("button", {
    type: "button", "aria-pressed": "false",
    onclick: () => { filter = filter === verdict ? null : verdict; update(); },
  }, `${MARK[verdict]} (${count(verdict)})`));

  function update() {
    buttons.forEach((button, i) => button.setAttribute("aria-pressed", String(["good", "neutral", "bad"][i] === filter)));
    const words = search.value.trim().toLowerCase();
    const found = stocks.sort(byProbability).filter((s) => (!filter || s.verdict === filter)
      && (s.ticker.toLowerCase().includes(words) || s.name.toLowerCase().includes(words)));
    results.replaceChildren(found.length ? stockRows(found, limits)
      : el("p", { class: "panel" }, "No stocks match. This site only covers the stocks listed in stocks.txt."));
  }
  update();
  const newest = stocks.map((s) => s.as_of).sort().at(-1);
  return [
    el("h1", {}, "Will it beat the S&P 500 over the next 3 months?"),
    el("p", {}, `Each score is the chance that a stock beats SPY, an S&P 500 fund, over 63 trading days.`,
      newest ? ` Prices are from the close on ${niceDate(newest)}.` : ""),
    el("p", { class: "notice" }, "For now, scores come only from the Quant model, which did not beat simple guessing in testing. ",
      el("a", { href: "#/leaderboard" }, "See its test results")),
    el("div", { class: "controls" }, search, buttons),
    el("p", { class: "soft small" }, `Dots show the chance from 0 to 100%. The shaded zone, ${Math.round(limits.bad * 100)}% to ${Math.round(limits.good * 100)}%, is neutral.`),
    results,
  ];
}

// --- One stock ---

function highlightFact(id) {
  document.querySelectorAll(".lit").forEach((node) => node.classList.remove("lit"));
  const row = document.querySelector(`#fact-${id}`);
  row.classList.add("lit");
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  row.scrollIntoView({ block: "center", behavior: calm ? "auto" : "smooth" });
}

function factRow(fact) {
  if (fact.untrusted) {
    return el("div", { id: `fact-${fact.id}`, class: "headline" },
      el("span", { class: "id" }, fact.id), el("dt", {}, fact.text),
      el("dd", { class: "note soft small" }, `${fact.source}, ${niceDate(fact.date)}`));
  }
  const missing = fact.text === "missing";
  const isDate = fact.key === "next_earnings" && !missing;
  const note = fact.note || (fact.filed ? `Report filed ${niceDate(fact.filed)}` : "");
  return el("div", { id: `fact-${fact.id}` },
    el("span", { class: "id" }, fact.id), el("dt", {}, fact.name),
    el("dd", { class: missing ? "missing" : null }, isDate ? niceDate(fact.text) : fact.text),
    note ? el("dd", { class: "note soft small" }, note) : null);
}

function factSheet(sheet, failed) {
  const titles = { price: "Price signals", company: "Company", risk: "Risk", news: "News" };
  return el("div", { class: "panel" },
    el("h2", {}, "Fact sheet"),
    el("p", { class: "soft" }, "The only facts the bots may use. Every number is calculated by code."),
    failed.length ? el("p", { class: "notice" }, `Could not load: ${failed.join(", ").toLowerCase()}.`) : null,
    Object.entries(titles).map(([group, title]) => [
      el("h3", {}, title),
      el("dl", { class: "facts" }, sheet.facts.filter((f) => f.group === group).map(factRow))]));
}

function quantPanel(quant) {
  if (!quant) {
    return el("div", { class: "panel" }, el("h2", {}, "Why this score"),
      el("p", {}, "Quant has no score, because the model isn't trained yet or a price signal is missing."));
  }
  const pushes = [...quant.pushes].sort((a, b) => Math.abs(b.points) - Math.abs(a.points));
  return el("div", { class: "panel" },
    el("h2", {}, "Why this score"),
    el("p", { class: "soft" }, "How far each signal moved Quant's answer, in percentage points. Select a fact to find it in the sheet."),
    el("table", { class: "pushes" }, el("tbody", {}, pushes.map((push) => el("tr", {},
      el("td", {}, el("button", {
        type: "button", class: "cite", "aria-label": `Show fact ${push.fact}`, onclick: () => highlightFact(push.fact),
      }, push.fact)),
      el("td", {}, push.name, el("br"), el("span", { class: "soft small" }, push.text)),
      el("td", { class: "num" }, `${push.points >= 0 ? "+" : "−"}${Math.abs(push.points).toFixed(1)}`))))));
}

function debatePanel(quant) {
  const waiting = "Not built yet";
  const bots = [
    ["Quant", quant ? chance(quant.probability) : "No score"], ["Value", waiting], ["News", waiting],
    ["Risk", waiting], ["Skeptic", waiting], ["Judge", waiting]];
  return el("section", { class: "panel" },
    el("h2", {}, "The debate"),
    el("p", {}, "The AI bots aren't built yet. When they are, their arguments will appear here: first each bot's own answer, then their attacks on each other, then their final answers and the judge's scores."),
    el("ul", { class: "bots" }, bots.map(([name, state]) =>
      el("li", {}, el("b", {}, name), el("span", { class: "soft" }, state)))));
}

function chartPanel(ticker) {
  const box = el("div", { class: "chart" });
  const table = el("details");
  let data;
  const redraw = () => data && box.isConnected && drawChart(box, data, ticker);
  const ranges = [[3, "3 months"], [12, "1 year"], [60, "5 years"]];
  const buttons = ranges.map(([months, label]) => el("button", { type: "button", onclick: () => load(months) }, label));

  async function load(months) {
    buttons.forEach((b, i) => b.setAttribute("aria-pressed", String(ranges[i][0] === months)));
    try {
      data = await getJson(`/api/stocks/${ticker}/chart?months=${months}`);
    } catch (error) {
      box.replaceChildren(el("p", {}, `The chart could not load. ${error.message}`));
      return;
    }
    redraw();
    const every = Math.max(1, Math.round(data.dates.length / 12));
    const rows = data.dates.map((d, i) => i).filter((i) => (data.dates.length - 1 - i) % every === 0);
    table.replaceChildren(el("summary", {}, "Show as a table"),
      el("div", { class: "table-wrap" }, el("table", { class: "plain" },
        el("thead", {}, el("tr", {}, el("th", {}, "Date"), el("th", { class: "num" }, ticker), el("th", { class: "num" }, "SPY"))),
        el("tbody", {}, rows.map((i) => el("tr", {}, el("td", {}, niceDate(data.dates[i])),
          el("td", { class: "num" }, percent(data.stock[i])), el("td", { class: "num" }, percent(data.spy[i]))))))));
  }
  new ResizeObserver(redraw).observe(box);
  load(12);
  return el("section", { class: "panel" },
    el("div", { class: "chart-top" }, el("h2", {}, `${ticker} vs SPY`), el("div", { class: "ranges" }, buttons)),
    el("div", { class: "legend small" },
      el("span", {}, el("span", { class: "key", style: "background: var(--stock)" }), ticker),
      el("span", {}, el("span", { class: "key", style: "background: var(--spy)" }), "SPY"),
      el("span", { class: "soft" }, "Percent change since the start, without dividends")),
    box, table);
}

async function stockPage(ticker) {
  const [{ limits }, { name, sheet, quant, failed }] = await Promise.all([
    getJson("/api/stocks"), getJson(`/api/stocks/${encodeURIComponent(ticker)}/facts`)]);
  ticker = sheet.ticker;
  const watch = el("button", { type: "button", onclick: () => label(toggleWatch(ticker)) });
  const label = (on) => {
    watch.textContent = on ? "★ On watchlist" : "☆ Add to watchlist";
    watch.setAttribute("aria-pressed", String(on));
  };
  label(watchlist().includes(ticker));

  return [
    el("div", { class: "stock-top" },
      el("div", {}, el("h1", {}, `${name} `, el("span", { class: "soft" }, ticker)),
        el("p", { class: "soft" }, `$${sheet.price.toFixed(2)} at the close on ${niceDate(sheet.as_of)}`)),
      watch),
    el("div", { class: "panel answer" },
      el("div", { class: "big" }, verdictLabel(quant?.verdict)),
      el("p", {}, quant ? `${chance(quant.probability)} chance of beating SPY over the next 63 trading days, according to the Quant model.`
        : "There is no score for this stock."),
      quant ? [scale(quant, limits), el("div", { class: "scale-labels", "aria-hidden": "true" },
        [[0, "0%"], [limits.bad * 100, "45%"], [limits.good * 100, "55%"], [100, "100%"]].map(([at, text]) =>
          el("span", { style: `left: ${at}%` }, at > 0 && at < 100 ? `${Math.round(at)}%` : text)))] : null,
      el("p", { class: "soft small" }, "In testing, Quant did not beat simple guessing. Treat this as an exercise, not a forecast.")),
    chartPanel(ticker),
    debatePanel(quant),
    el("section", { class: "columns" }, quantPanel(quant), factSheet(sheet, failed)),
  ];
}

// --- Watchlist ---

async function watchlistPage() {
  const saved = watchlist();
  const { stocks, limits } = await getJson("/api/stocks");
  const chosen = stocks.filter((s) => saved.includes(s.ticker)).sort(byProbability);
  return [
    el("h1", {}, "Watchlist"),
    chosen.length ? el("p", { class: "soft" }, "Ranked by the chance of beating SPY. Saved in this browser only.") : null,
    chosen.length ? stockRows(chosen, limits)
      : el("div", { class: "panel" }, el("p", {}, "You haven't saved any stocks yet. Open a stock and choose “Add to watchlist”."),
        el("a", { href: "#/" }, "Browse stocks")),
  ];
}

// --- Leaderboard ---

async function leaderboardPage() {
  const { graded, needed, backtest: t } = await getJson("/api/leaderboard");
  const entries = [["quant", "Quant alone"], ["average", "Average of the bots before the debate"],
    ["verdict", "Final verdict after the debate"], ["usual", "Always guessing the more common outcome"],
    ["value", "Value bot"], ["news", "News bot"], ["risk", "Risk bot"]];
  const page = [
    el("h1", {}, "Leaderboard"),
    el("section", { class: "panel" },
      el("h2", {}, "Real predictions"),
      el("p", {}, `Each prediction is graded 63 trading days after it is made. Scores appear once a bot has ${needed} graded predictions. Saving predictions starts in a later stage, so there are none yet.`),
      el("div", { class: "table-wrap" }, el("table", { class: "plain" },
        el("thead", {}, el("tr", {}, el("th", {}, "Who"), el("th", { class: "num" }, "Graded"), el("th", {}, "Brier score and accuracy"))),
        el("tbody", {}, entries.map(([key, name]) => el("tr", {}, el("td", {}, name),
          el("td", { class: "num" }, String(graded[key] ?? 0)), el("td", { class: "soft" }, "Not enough data yet"))))))),
  ];
  if (!t) return page;
  const wins = t.accuracy > t.always_no_accuracy;
  const rows = [
    ["Accuracy", chance(t.accuracy), `Always guessing “won't beat SPY” scored ${chance(t.always_no_accuracy)}`],
    ["AUC", t.auc.toFixed(3), "0.500 is random"],
    ["Brier score", t.brier.toFixed(4), "Lower is better. Always saying 50% scores 0.2500"],
    ["“Good” stocks vs SPY, average", percent(t.good_excess), `${percent(t.good_excess_after_costs)} after trading costs, ${percent(t.good_excess_without_gme)} without GameStop`],
    ["“Good” stocks vs SPY, middle result", percent(t.good_middle_excess), "Half did better than this and half did worse"],
    ["“Good” stocks that beat SPY", chance(t.good_beat_rate), "50% would be a coin flip"],
    ["All stocks vs SPY, average", percent(t.average_excess), "Owning the whole list, with no model"],
    ["How often Quant said “bad”", chance(t.bad_share), "Too rare to judge if fewer than a few percent"]];
  page.push(el("section", { class: "panel" },
    el("h2", {}, "Quant model on past data"),
    el("p", {}, el("b", {}, wins ? "Quant beat simple guessing on accuracy, but only just. " : "Quant did not beat simple guessing. "),
      `It was tested on ${t.stocks} stocks from ${niceDate(t.first_date)} to ${niceDate(t.last_date)}, always on dates it had not seen. Results are averaged over 21 start days.`),
    el("div", { class: "table-wrap" }, el("table", { class: "plain" }, el("tbody", {}, rows.map(([name, value, note]) =>
      el("tr", {}, el("th", { scope: "row" }, name), el("td", {}, value), el("td", { class: "soft" }, note)))))),
    el("p", { class: "soft", style: "margin-top: 16px" }, "Real life would look worse. The list only has companies that are still around today, and a few huge winners such as GameStop and NVIDIA produced most of the “good” average.")));
  return page;
}

// --- How it works ---

async function howPage() {
  const part = (title, ...text) => el("section", {}, el("h2", {}, title), text.map((t) => el("p", {}, t)));
  return [
    el("h1", {}, "How it works"),
    el("p", {}, "Every part of this site answers one question: what is the chance that this stock beats the S&P 500 (SPY) over the next 63 trading days, about 3 months?"),
    part("Code does the math", "AI models make arithmetic mistakes and invent numbers. So code calculates every number and puts it in a fact sheet, where each fact has an ID such as F07. Anything unavailable says “missing”. Nothing is guessed."),
    part("The Quant model", "Quant looks at seven price signals, such as how the stock did over the past year. It learned from past prices how much weight each signal deserves, and it turns them into a probability."),
    part("The debate (not built yet)", "Four AI bots with different methods will each give an answer, attack each other's reasoning, and give a final answer. A fifth bot only looks for weak claims. A judge will score the arguments without knowing who made them.", "Code, not the judge, will combine the answers into the final number."),
    part("The verdict", "55% or more is good, 45% or less is bad, and anything between is neutral. Most stocks are neutral because nobody can predict 3 months ahead with much confidence."),
    part("What to be careful about",
      "Quant did not beat simple guessing in testing. Its scores are for learning, not for choosing investments.",
      "The stock list only has companies that still trade today. Companies that failed are missing, which makes the past look better than it was.",
      "Returns leave out dividends, for both the stocks and SPY.",
      "AI debates often do no better than one good AI answer. This site will measure whether its debate helps, and say so if it doesn't."),
  ];
}

// --- choosing the page ---

const PAGES = { "": homePage, watchlist: watchlistPage, leaderboard: leaderboardPage, how: howPage, stock: stockPage };
const TITLES = { "": "Stocks", watchlist: "Watchlist", leaderboard: "Leaderboard", how: "How it works" };
let visit = 0;

async function showPage() {
  const thisVisit = ++visit;
  const [name = "", detail] = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  document.querySelectorAll("nav a").forEach((link) => {
    const active = link.getAttribute("href") === `#/${name === "stock" ? "" : name}`;
    active ? link.setAttribute("aria-current", "page") : link.removeAttribute("aria-current");
  });
  document.title = `${name === "stock" ? detail : TITLES[name] ?? "Not found"} | Stock debate`;
  main.replaceChildren(el("p", { class: "soft", role: "status" }, name === "stock" ? "Gathering facts…" : "Loading…"));
  let content;
  try {
    content = PAGES[name] ? await PAGES[name](detail)
      : [el("h1", {}, "Page not found"), el("a", { href: "#/" }, "Go to all stocks")];
  } catch (error) {
    content = [el("h1", {}, "This page could not load"), el("p", {}, error.message),
      el("p", {}, "Check that the server is still running, then reload."), el("a", { href: "#/" }, "Go to all stocks")];
  }
  if (thisVisit !== visit) return; // the visitor has already moved to another page
  main.replaceChildren(...content.flat().filter(Boolean));
  window.scrollTo(0, 0);
}

document.querySelector(".skip").addEventListener("click", (event) => {
  event.preventDefault(); // the # in the address is used for pages
  main.focus();
});
window.addEventListener("hashchange", showPage);
showPage();
