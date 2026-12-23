// Shows the right page for the address after the #, such as #/stock/AAPL.

import { drawChart } from "./chart.js";
import { debatePanel, NAMES } from "./debate.js";
import { chance, el, getJson, niceDate, percent, toggleWatch, watchlist } from "./helpers.js";

const main = document.querySelector("#main");
const MARK = { good: "▲ Good", neutral: "● Neutral", bad: "▼ Bad" };
const WAY = { up: "↗ Likely up", unclear: "→ Unclear", down: "↘ Likely down" };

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
        el("br"), stock.probability == null ? "" : chance(stock.probability),
        el("br"), el("span", { class: "soft small" }, stock.from === "debate" ? "After debate" : "Quant only"))))));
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
    el("p", { class: "notice" }, "Scores come from the Quant model until a stock has been debated. In testing, Quant did not beat simple guessing. ",
      el("a", { href: "#/leaderboard" }, "See its test results")),
    el("div", { class: "controls" }, search, buttons),
    el("p", { class: "soft small" }, `Dots show the chance from 0 to 100%. The shaded zone, ${Math.round(limits.bad * 100)}% to ${Math.round(limits.good * 100)}%, is neutral.`),
    results,
  ];
}

// --- One stock ---

function highlightFact(id) {
  if (!document.querySelector(`#fact-${id}`)) return;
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
  const titles = { price: "Price signals", company: "Company", risk: "Risk", news: "News", quant: "Quant model" };
  return el("div", { class: "panel" },
    el("h2", {}, "Fact sheet"),
    el("p", { class: "soft" }, "The only facts the bots may use. Every number is calculated by code."),
    failed.length ? el("p", { class: "notice" }, `Could not load: ${failed.join(", ").toLowerCase()}.`) : null,
    Object.entries(titles).filter(([group]) => sheet.facts.some((f) => f.group === group)).map(([group, title]) => [
      el("h3", {}, title),
      el("dl", { class: "facts" }, sheet.facts.filter((f) => f.group === group).map(factRow))]));
}

function quantPanel(quant) {
  if (!quant) {
    return el("div", { class: "panel" }, el("h2", {}, "Why Quant says this"),
      el("p", {}, "Quant has no score, because the model isn't trained yet or a price signal is missing."));
  }
  const pushes = [...quant.pushes].sort((a, b) => Math.abs(b.points) - Math.abs(a.points));
  return el("div", { class: "panel" },
    el("h2", {}, "Why Quant says this"),
    el("p", { class: "soft" }, "How far each signal moved Quant's answer, in percentage points. Select a fact to find it in the sheet."),
    el("table", { class: "pushes" }, el("tbody", {}, pushes.map((push) => el("tr", {},
      el("td", {}, el("button", {
        type: "button", class: "cite", "aria-label": `Show fact ${push.fact}`, onclick: () => highlightFact(push.fact),
      }, push.fact)),
      el("td", {}, push.name, el("br"), el("span", { class: "soft small" }, push.text)),
      el("td", { class: "num" }, `${push.points >= 0 ? "+" : "−"}${Math.abs(push.points).toFixed(1)}`))))));
}

function directionPanel(direction) {
  if (!direction) return null;
  return el("div", { class: "panel answer" },
    el("h2", {}, "Will the price go up?"),
    el("div", { class: "big" }, WAY[direction.direction]),
    el("p", {}, `${chance(direction.probability)} chance that the price is higher in 63 trading days. For the stocks on this site, the usual figure is ${chance(direction.usual)}.`),
    el("p", { class: "soft small" }, "In testing, this forecast was no better than always saying “up”. ",
      el("a", { href: "#/leaderboard" }, "See the test")));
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

// The short version: one signal and one paragraph.
function signalPanel(debate, limits, record, old) {
  const { signal, probability, result } = debate;
  return el("div", { class: "panel answer" },
    el("div", { class: "signal-row" },
      el("div", { class: `signal ${signal.buy ? "buy" : "dont"}` }, signal.buy ? "✓ Buy" : "✕ Don't buy"),
      el("b", {}, signal.strength[0].toUpperCase() + signal.strength.slice(1))),
    old ? el("p", { class: "notice" }, `This is from ${niceDate(debate.as_of)}. Newer prices have arrived since.`) : null,
    el("p", {}, `${chance(probability)} chance of beating the S&P 500 over the ${old ? "following" : "next"} 3 months. The site says buy at ${Math.round(limits.good * 100)}% or more.`),
    el("p", {}, result.summary || result.judge.why || "No summary is available. The full debate is below."),
    result.strong_disagreement ? el("p", { class: "notice" }, "The bots strongly disagree.") : null,
    el("p", { class: "soft small" }, `This is a learning project's score, not financial advice. ${record.accuracy == null ? "These signals have no track record yet."
      : `Past verdicts were right ${chance(record.accuracy)} of the time.`}`));
}

function verdictPanel(quant, debate, limits, record, old) {
  const final = debate?.status === "done" ? debate : null;
  const answer = quant;
  const labels = [[0, "0%"], [limits.bad * 100], [limits.good * 100], [100, "100%"]];
  if (final) return signalPanel(final, limits, record, old);
  return el("div", { class: "panel answer" },
    el("h2", {}, "Will it beat the S&P 500?"),
    el("div", { class: "big" }, verdictLabel(answer?.verdict)),
    el("p", {}, answer ? `${chance(answer.probability)} chance of beating SPY over the next 63 trading days, according to the Quant model alone.`
      : "There is no score for this stock."),
    answer ? [scale(answer, limits), el("div", { class: "scale-labels", "aria-hidden": "true" },
      labels.map(([at, text]) => el("span", { style: `left: ${at}%` }, text ?? `${Math.round(at)}%`)))] : null,
    el("p", { class: "soft small" }, "Run a debate below to get a buy or don't buy signal. In testing, Quant alone did not beat simple guessing."));
}

async function stockPage(ticker) {
  const address = `/api/stocks/${encodeURIComponent(ticker)}`;
  const { limits } = await getJson("/api/stocks");
  const [{ name, sheet, quant, direction, failed }, state] = await Promise.all([
    getJson(`${address}/facts`), getJson(`${address}/debate`)]);
  ticker = sheet.ticker;
  const isOld = (debate) => debate.as_of < sheet.as_of; // it used older prices than we have now
  if (state.debate && isOld(state.debate) && state.debate.status !== "done") state.debate = null;
  const watch = el("button", { type: "button", onclick: () => label(toggleWatch(ticker)) });
  const label = (on) => {
    watch.textContent = on ? "★ On watchlist" : "☆ Add to watchlist";
    watch.setAttribute("aria-pressed", String(on));
  };
  label(watchlist().includes(ticker));

  // The top panel and fact sheet change when a debate starts or finishes.
  const verdictBox = el("div");
  const factsBox = el("div");
  function update(debate) {
    verdictBox.replaceChildren(verdictPanel(quant, debate, limits, state.track_record, debate && isOld(debate)));
    factsBox.replaceChildren(factSheet({ ...sheet, facts: debate?.facts ?? sheet.facts }, failed));
  }
  update(state.debate);

  return [
    el("div", { class: "stock-top" },
      el("div", {}, el("h1", {}, `${name} `, el("span", { class: "soft" }, ticker)),
        el("p", { class: "soft" }, `$${sheet.price.toFixed(2)} at the close on ${niceDate(sheet.as_of)}`)),
      watch),
    el("div", { class: "columns" }, verdictBox, directionPanel(direction)),
    chartPanel(ticker),
    debatePanel(ticker, state, { limits, isOld, onCite: highlightFact, onChange: update }),
    el("section", { class: "columns" }, quantPanel(quant), factsBox),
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

const HELPS = {
  waiting: "It is too early to say whether the debate helps.",
  yes: "The debate helps: its verdicts were closer to the truth than the simple average.",
  no: "The debate makes answers worse than a simple average. It is entertaining but not useful.",
  unclear: "The debate has not beaten a simple average of the bots. So far it is entertaining but not useful.",
};

function scoreTable(rows) {
  const head = ["Who", "Graded", "Brier score", "Accuracy"];
  return el("div", { class: "table-wrap" }, el("table", { class: "plain" },
    el("thead", {}, el("tr", {}, head.map((h, i) => el("th", { class: i ? "num" : null }, h)))),
    el("tbody", {}, rows.map(([name, s]) => el("tr", {}, el("td", {}, name),
      el("td", { class: "num" }, String(s.graded)),
      s.brier == null ? el("td", { class: "soft num", colspan: "2" }, "Not enough data yet")
        : [el("td", { class: "num" }, s.brier.toFixed(4)), el("td", { class: "num" }, chance(s.accuracy))])))));
}

async function leaderboardPage() {
  const board = await getJson("/api/leaderboard");
  const { scores, signals, forecasts, needed, backtest: t, direction_backtest: d } = board;
  const waiting = board.debates_waiting;
  const run = board.last_run;
  const page = [
    el("h1", {}, "Leaderboard"),
    el("section", { class: "panel" },
      el("h2", {}, "Real debates"),
      el("p", {}, el("b", {}, HELPS[board.debate_helps])),
      el("p", {}, `Each prediction is graded 63 trading days after it is made, and scores appear after ${needed} graded debates. `,
        waiting ? `${waiting} ${waiting === 1 ? "debate is" : "debates are"} waiting for a grade. The next grade is due around ${niceDate(board.next_grade)}.` : "Run a debate to add one."),
      board.best_track_record ? el("p", {}, "Best track record: ", el("b", {}, `${NAMES[board.best_track_record]}.`)) : null,
      scoreTable([["Quant alone", scores.quant], ["Average of the bots before the debate", scores.average],
        ["Final verdict after the debate", scores.verdict], ["Always guessing the more common outcome", scores.usual],
        ["Value bot", scores.value], ["News bot", scores.news], ["Risk bot", scores.risk]]),
      el("p", { class: "soft small" }, "A lower Brier score is better. Always saying 50% scores 0.2500. “Always guessing” is a tough rival, because it uses the real rate that nobody knew in advance.")),
    el("section", { class: "panel" },
      el("h2", {}, "Were the buy signals right?"),
      el("div", { class: "table-wrap" }, el("table", { class: "plain" },
        el("thead", {}, el("tr", {}, ["Signal", "Graded", "Beat the S&P 500", "Average vs S&P 500"].map((h, i) => el("th", { class: i ? "num" : null }, h)))),
        el("tbody", {}, [["Buy", signals.buy], ["Don't buy", signals.dont]].map(([name, s]) => el("tr", {}, el("td", {}, name),
          el("td", { class: "num" }, String(s.graded)),
          s.beat_rate == null ? el("td", { class: "soft num", colspan: "2" }, "Not enough data yet")
            : [el("td", { class: "num" }, chance(s.beat_rate)),
              el("td", { class: "num" }, `${percent(s.average_excess)} (middle ${percent(s.middle_excess)})`)])))))),
    el("section", { class: "panel" },
      el("h2", {}, "Weekly forecasts for every stock"),
      el("p", {}, "About once a week the site saves the free Quant and up/down forecasts for every stock, without a debate. "
        + (forecasts.quant.started ? `The first ones are from ${niceDate(forecasts.quant.started)}.` : "None are saved yet.")),
      scoreTable([["Quant: will it beat the S&P 500?", forecasts.quant.model], ["Always guessing the more common outcome", forecasts.quant.usual],
        ["Up or down: will the price rise?", forecasts.direction.model], ["Always guessing the more common outcome", forecasts.direction.usual]]),
      forecasts.quant.model.graded ? el("p", { class: "soft small" }, `Made on ${forecasts.quant.model.dates} different ${forecasts.quant.model.dates === 1 ? "day" : "days"}. Stocks move together, so forecasts from one day count as little more than one test.`) : null,
      el("p", { class: "soft small" }, run ? `Prices and grades last checked ${new Date(run.finished_at).toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" })}${run.ok ? "." : ", with problems. The site will try again within about an hour."}`
        : "Prices and grades have not been checked yet.")),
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
  if (!d) return page;
  const better = d.brier < d.usual_rate_brier && d.accuracy > d.always_up_accuracy;
  const directionRows = [
    ["Accuracy", chance(d.accuracy), `Always saying “up” scored ${chance(d.always_up_accuracy)}`],
    ["AUC", d.auc.toFixed(3), "0.500 is random, and lower is worse than random"],
    ["Brier score", d.brier.toFixed(4), `Lower is better. Always giving the usual rate scored ${d.usual_rate_brier.toFixed(4)}`],
    ["How often it said “likely up”", chance(d.up_share), "Most stocks rise over most 3-month periods"]];
  page.push(el("section", { class: "panel" },
    el("h2", {}, "Up or down forecast on past data"),
    el("p", {}, el("b", {}, better ? "The forecast beat always saying “up”. " : "The forecast did not beat always saying “up”. "),
      "It was tested the same way as Quant, on dates it had not seen."),
    el("div", { class: "table-wrap" }, el("table", { class: "plain" }, el("tbody", {}, directionRows.map(([name, value, note]) =>
      el("tr", {}, el("th", { scope: "row" }, name), el("td", {}, value), el("td", { class: "soft" }, note))))))));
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
    part("The debate", "Four bots with different methods each answer alone. Then they criticise each other, and a fifth bot, the Skeptic, attacks everyone's weakest claim. Finally each bot replies and gives its last answer. It may move by at most 10 points, and only for a stated reason.",
      "Code checks every claim. If a bot cites a fact that doesn't exist, or a number that isn't in the fact it cites, it gets one chance to fix it. After that the claim is removed.",
      "A judge scores the arguments without being told who made them. Code, not the judge, combines the answers into the final number."),
    part("Up or down", "The up or down forecast is a separate model that asks whether the price itself will be higher in 3 months. A stock can go up and still lose to the S&P 500. In testing, this forecast was no better than always saying “up”."),
    part("The verdict", "55% or more is good, 45% or less is bad, and anything between is neutral. Most stocks are neutral because nobody can predict 3 months ahead with much confidence."),
    part("What to be careful about",
      "Quant did not beat simple guessing in testing. Its scores are for learning, not for choosing investments.",
      "The stock list only has companies that still trade today. Companies that failed are missing, which makes the past look better than it was.",
      "Returns leave out dividends, for both the stocks and SPY.",
      "AI debates often do no better than one good AI answer. The leaderboard measures whether this site's debate helps, and says so if it doesn't."),
    part("Grading", "Every prediction is saved with its date and price, and never edited. After 63 trading days, code compares the stock with the S&P 500 and grades it. After 50 grades, a bot with a better record gets a little more say in the final number."),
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
