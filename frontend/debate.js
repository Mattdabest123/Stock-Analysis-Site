// Shows a debate as a conversation, and keeps it up to date while it runs.

import { chance, el, getJson, niceDate } from "./helpers.js";

export const NAMES = {
  quant: "Quant bot", value: "Value bot", news: "News bot", risk: "Risk bot", skeptic: "Skeptic bot",
};
const BOTS = ["quant", "value", "news", "risk"];
const ROUNDS = {
  1: ["Round 1: alone", "Each bot answers without seeing the others."],
  2: ["Round 2: attack", "Each bot admits its weakest point and challenges a rival. The Skeptic challenges everyone."],
  3: ["Round 3: final answers", "Each bot replies to its critics. It may move by at most 10 points, for a stated reason."],
};

export function debatePanel(ticker, state, { limits, isOld, onCite, onChange }) {
  const box = el("section", { class: "panel" });
  const address = `/api/stocks/${ticker}/debate`;

  // --- one bot's message ---

  function claim(c, lead) {
    return el("li", {}, lead ? el("b", {}, `${lead} `) : null, `${c.claim} `,
      c.facts.map((id) => [el("button", {
        type: "button", class: "cite", "aria-label": `Show fact ${id}`, onclick: () => onCite(id),
      }, id), " "]));
  }

  function message({ round, bot, content: c, model_name: model }) {
    let headline = null;
    let claims = [];
    if (round === 1) {
      headline = `${chance(c.probability)}, ${c.confidence} confidence`;
      claims = c.reasons.map((r) => claim(r));
      if (c.what_would_change_my_mind) claims.push(claim({ claim: c.what_would_change_my_mind, facts: [] }, "Would change my mind:"));
    } else if (round === 2 && bot === "skeptic") {
      claims = Object.entries(c.challenges).map(([target, r]) => claim(r, `To ${NAMES[target]}:`));
    } else if (round === 2) {
      if (c.strongest_point_against_me) claims.push(claim(c.strongest_point_against_me, "My weak point:"));
      if (c.why_my_method_fits_better) claims.push(claim(c.why_my_method_fits_better, `To ${NAMES[c.rival]}:`));
    } else {
      headline = c.probability === c.before ? `Stays at ${chance(c.probability)}` : `Moves from ${chance(c.before)} to ${chance(c.probability)}`;
      claims = c.replies.map((r) => claim(r, `To ${NAMES[r.to]}:`));
      if (c.reason_for_moving) claims.push(claim(c.reason_for_moving, "Why I moved:"));
    }
    return el("article", { class: "message" },
      el("header", {}, el("b", { title: model }, NAMES[bot]), headline ? el("span", {}, headline) : null),
      el("ul", {}, claims),
      c.removed ? el("p", { class: "soft small" }, `${c.removed} ${c.removed === 1 ? "claim was" : "claims were"} removed because the facts didn't support ${c.removed === 1 ? "it" : "them"}.`) : null);
  }

  // --- the result ---

  function moves({ before, after }) {
    const place = (p) => `left: ${p * 100}%`;
    return el("table", { class: "moves" },
      el("thead", {}, el("tr", {}, ["Bot", "Round 1", "Final", "0 to 100%"].map((t) => el("th", {}, t)))),
      el("tbody", {}, BOTS.map((bot) => el("tr", {},
        el("th", { scope: "row" }, NAMES[bot]),
        el("td", {}, chance(before[bot])), el("td", {}, el("b", {}, chance(after[bot]))),
        el("td", { class: "wide" }, el("div", { class: "scale", "aria-hidden": "true" },
          el("div", { class: "band", style: `left: ${limits.bad * 100}%; width: ${(limits.good - limits.bad) * 100}%` }),
          el("div", { class: "dot start", style: place(before[bot]) }),
          el("div", { class: "dot", style: place(after[bot]) })))))));
  }

  function judgement({ judge }) {
    const marks = ["evidence", "logic", "answers"];
    return [
      el("h3", {}, "The judge"),
      el("p", { class: "soft" }, "The judge saw the arguments without the bots' names. It doesn't choose the final number."),
      el("div", { class: "columns" },
        el("div", {}, el("p", { class: "soft small" }, "Best argument today"),
          el("p", { class: "winner" }, NAMES[judge.best_argument]),
          el("p", {}, judge.why || "The judge's explanation was removed because it used a number that wasn't in the debate.")),
        el("div", {}, el("p", { class: "soft small" }, "Best track record"),
          el("p", { class: "winner" }, NAMES[state.track_record.best] ?? "Not enough data yet"),
          el("p", { class: "soft" }, state.track_record.best ? "The lowest average error on real, graded predictions."
            : "This needs 50 graded debates, and each grade takes about 3 months."))),
      el("table", { class: "moves" },
        el("thead", {}, el("tr", {}, ["Score out of 5", "Evidence", "Logic", "Answers"].map((t) => el("th", {}, t)))),
        el("tbody", {}, BOTS.map((bot) => el("tr", {}, el("th", { scope: "row" }, NAMES[bot]),
          marks.map((m) => el("td", {}, String(judge.scores[bot][m]))))))),
      judge.still_uncertain.length ? [el("h3", {}, "Still uncertain"),
        el("ul", { class: "claims" }, judge.still_uncertain.map((t) => el("li", {}, t)))] : null,
    ];
  }

  // --- the whole panel ---

  const money = (amount) => `$${amount.toFixed(2)}`;

  function startArea(problem) {
    const { ready, typical_cost: typical, spent_today: spent, daily_limit: limit } = state;
    const button = el("button", { type: "button", class: "main-button", disabled: !ready, onclick: begin },
      state.debate?.status === "failed" ? "Try again" : state.debate ? "Run a new debate" : "Start the debate");
    return [
      problem ? el("p", { class: "notice", role: "alert" }, problem) : null,
      el("p", {}, state.debate?.status === "done" ? `This debate used prices from ${niceDate(state.debate.as_of)}. You can run a new one with the latest prices.`
        : "Four bots will argue about this stock, a skeptic will attack their reasoning, and a judge will score them. It takes a few minutes."),
      button,
      el("p", { class: "soft small" }, ready
        ? `This uses your Anthropic account. ${typical ? `Debates have cost ${money(typical)} on average.` : "The cost will be shown when it finishes."} Today: ${money(spent)} of your ${money(limit)} limit.`
        : "Sign in to Anthropic or add an API key first, then restart the site. The README explains how."),
    ];
  }

  function draw(problem) {
    const { debate } = state;
    const running = debate?.status === "running";
    const messages = debate?.messages ?? [];
    const nextRound = [4, 5, 4].reduce((round, size, i) => (messages.filter((m) => m.round === i + 1).length === size ? i + 2 : round), 1);
    const parts = [el("h2", {}, "The debate")];
    const full = []; // everything long goes behind "Read the full debate"
    if (!debate || debate.status === "failed") parts.push(startArea(problem ?? debate?.error));
    if (debate?.status === "done") {
      parts.push(el("p", {}, `Best argument: ${NAMES[debate.result.judge.best_argument]}. The short version is at the top of the page.`));
      full.push(moves(debate.result), judgement(debate.result));
      if (isOld(debate)) parts.push(startArea(problem));
    }
    for (const [round, [title, about]] of Object.entries(ROUNDS)) {
      const said = messages.filter((m) => m.round === Number(round));
      if (!said.length && !(running && Number(round) === nextRound)) continue;
      full.push(el("h3", {}, title), el("p", { class: "soft" }, about), said.map(message));
    }
    if (running) {
      parts.push(el("p", { class: "thinking", role: "status" },
        nextRound === 4 ? "Last step: the judge is reading the debate…" : `Round ${nextRound} of 3: the bots are thinking…`));
    }
    if (full.length) {
      const open = box.querySelector("details")?.open ?? false; // stay open while messages arrive
      parts.push(el("details", { open }, el("summary", {}, running ? "Watch the bots argue" : "Read the full debate"), full));
    }
    if (debate && !running) parts.push(el("p", { class: "soft small" }, `This debate cost ${money(debate.cost_usd)}. Today: ${money(state.spent_today)} of ${money(state.daily_limit)}.`));
    // Keep the reader's place when new messages arrive.
    box.replaceChildren(...parts.flat(Infinity).filter(Boolean));
  }

  async function begin(event) {
    event.target.disabled = true;
    try {
      state = await getJson(address, { method: "POST", headers: { "X-From-Site": "1" } });
    } catch (error) {
      draw(error.message);
      return;
    }
    onChange(state.debate);
    draw();
    follow();
  }

  function follow() {
    if (state.debate?.status !== "running") return;
    setTimeout(async () => {
      if (!box.isConnected) return; // the visitor left this page
      const before = JSON.stringify(state.debate);
      try {
        state = await getJson(address);
      } catch { /* a short network problem: try again on the next turn */ }
      if (JSON.stringify(state.debate) !== before) {
        draw();
        if (state.debate.status !== "running") onChange(state.debate);
      }
      follow();
    }, 2000);
  }

  draw();
  follow();
  return box;
}
