"""Runs a debate about one stock: three rounds, the judge, then the final number.

    python -m backend.debate AAPL      run (or show) today's debate. This costs money.

The AI models argue. This code decides who sees what, checks every claim, limits how far
a bot may move, and calculates the verdict.
"""

import argparse
import math
import random
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from threading import Lock
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import func, insert, select, update

from backend import ai, db, factcheck, factsheet, prompts, quant
from backend.config import SETTINGS, read_stock_names
from backend.providers import NEW_YORK
from backend.signals import SIGNALS

BOTS = ["quant", "value", "news", "risk"]  # the ones that give a probability
NAMES = {bot: f"{bot.capitalize()} bot" for bot in [*BOTS, "skeptic"]}


# --- the shape of each answer ---

class Claim(BaseModel):
    claim: str
    facts: list[str]


class Round1(BaseModel):
    probability: float
    confidence: Literal["low", "medium", "high"]
    reasons: list[Claim]
    what_would_change_my_mind: str


class Round2(BaseModel):
    strongest_point_against_me: Claim
    rival: Literal["quant", "value", "news", "risk"]
    why_my_method_fits_better: Claim


class Round2Skeptic(BaseModel):
    quant: Claim
    value: Claim
    news: Claim
    risk: Claim


class Reply(BaseModel):
    to: Literal["quant", "value", "news", "risk", "skeptic"]
    claim: str
    facts: list[str]


class Round3(BaseModel):
    replies: list[Reply]
    probability: float
    reason_for_moving: Claim | None


class Round3Quant(BaseModel):
    replies: list[Reply]


Score = Literal[1, 2, 3, 4, 5]


class Scores(BaseModel):
    evidence: Score
    logic: Score
    answers: Score


class Judgement(BaseModel):
    A: Scores
    B: Scores
    C: Scores
    D: Scores
    best_argument: Literal["A", "B", "C", "D"]
    why: str
    still_uncertain: list[str]


class Summary(BaseModel):
    paragraph: str


SUMMARY_WORDS = 70  # a little more than we ask for, so tiny overruns don't cost a second call


# --- the final number ---

def combine(probabilities: dict[str, float], weights: dict[str, float]) -> float:
    """Clip to 5-95%, average the log-odds using the weights, and turn back into a probability."""
    total = 0.0
    for bot, p in probabilities.items():
        p = min(0.95, max(0.05, p))
        total += weights[bot] * math.log(p / (1 - p))
    average = total / sum(weights[bot] for bot in probabilities)
    return 1 / (1 + math.exp(-average))


def signal(probability: float) -> dict:
    """Turn the final number into "buy" or "don't buy", and say how strong the signal is.

    Only a "good" verdict is a buy. Neutral means there is no clear reason to expect the
    stock to beat simply owning an S&P 500 fund.
    """
    verdict = quant.verdict(probability)
    if verdict == "neutral":
        return {"buy": False, "strength": "no clear edge"}
    limit = SETTINGS["verdict"][verdict]
    past = round(abs(probability - limit), 4)
    strength = "weak signal" if past < 0.05 else "medium signal" if past < 0.10 else "strong signal"
    return {"buy": verdict == "good", "strength": strength}


def weights_from(records: dict[str, tuple[int, float]]) -> dict[str, float]:
    """Turn track records {bot: (graded predictions, Brier score)} into weights.

    Bots without enough grades get 1. The others get more weight for a lower Brier score,
    then are pulled halfway back to 1, so that a lucky streak can't take over.
    """
    needed = SETTINGS["debate"]["grades_for_weight"]
    ready = {bot: 1 / max(brier, 0.01) for bot, (count, brier) in records.items() if count >= needed}
    if not ready:
        return {bot: 1.0 for bot in BOTS}
    average = sum(ready.values()) / len(ready)
    return {bot: 0.5 + 0.5 * ready[bot] / average if bot in ready else 1.0 for bot in BOTS}


def track_records(engine) -> dict[str, tuple[int, float]]:
    """Each bot's number of graded final answers and their Brier score."""
    p, r = db.predictions, db.results
    query = (select(p.c.predictor, p.c.probability, r.c.beat_benchmark).join(r)
             .where(p.c.stage == "after", p.c.predictor.in_(BOTS)))
    errors: dict[str, list[float]] = {}
    with engine.connect() as connection:
        for bot, probability, beat in connection.execute(query):
            errors.setdefault(bot, []).append((probability - beat) ** 2)
    return {bot: (len(e), sum(e) / len(e)) for bot, e in errors.items()}


def limit_move(before: float, after: float, has_reason: bool) -> float:
    """Apply the round 3 rule: no reason, no move, and never more than the limit."""
    if not has_reason:
        return before
    most = SETTINGS["debate"]["max_move"]
    return round(min(before + most, max(before - most, after)), 4)


# --- helpers ---

def show(probability: float) -> str:
    return f"{probability:.1%}"


def quant_facts(sheet: dict) -> tuple[float, list[dict]]:
    """Quant's probability, and facts that let the bots cite how it was reached."""
    model = quant.load_model()
    if not model:
        raise ai.AIError("The Quant model isn't trained yet. Run: python -m backend.quant")
    by_key = {fact["key"]: fact for fact in sheet["facts"]}
    answer = quant.explain(model, {name: by_key[name]["value"] if by_key[name]["value"] is not None
                                   else float("nan") for name in SIGNALS})
    if not answer:
        raise ai.AIError("A price signal is missing, so Quant can't give a probability.")
    p = answer["probability"]
    facts = [factsheet.make_fact("Q01", "quant", "quant_probability", "Quant model's probability", p, show)]
    for n, (name, push) in enumerate(answer["pushes"].items()):
        points = push * p * (1 - p) * 100
        facts.append(factsheet.make_fact(
            f"Q{n + 2:02d}", "quant", f"push_{name}",
            f"How far {by_key[name]['id']} moved Quant's probability, in points", points,
            lambda value: f"{value:+.1f}"))
    return p, facts


def write_claim(claim: dict) -> str:
    return f'{claim["claim"]} [{", ".join(claim["facts"])}]'


def write_round_1(answers: dict[str, dict], names: dict[str, str]) -> str:
    parts = []
    for bot, a in answers.items():
        reasons = "\n".join(f"- {write_claim(r)}" for r in a["reasons"]) or "- (no valid reasons)"
        parts.append(f'{names[bot]}: {show(a["probability"])}, {a["confidence"]} confidence\n{reasons}\n'
                     f'Would change its mind: {a["what_would_change_my_mind"] or "(nothing given)"}')
    return "\n\n".join(parts)


def write_round_2(answers: dict[str, dict], names: dict[str, str]) -> str:
    lines = []
    for bot, a in answers.items():
        if bot == "skeptic":
            lines += [f"{names[bot]} to {names[target]}: {write_claim(c)}"
                      for target, c in a["challenges"].items()]
            continue
        if a["strongest_point_against_me"]:
            lines.append(f'{names[bot]} on its own weak point: {write_claim(a["strongest_point_against_me"])}')
        if a["why_my_method_fits_better"]:
            lines.append(f'{names[bot]} to {names[a["rival"]]}: {write_claim(a["why_my_method_fits_better"])}')
    return "\n".join(lines)


def write_round_3(answers: dict[str, dict], names: dict[str, str]) -> str:
    lines = []
    for bot, a in answers.items():
        lines += [f'{names[bot]} to {names[r["to"]]}: {write_claim(r)}' for r in a["replies"]]
        moved = f', because {write_claim(a["reason_for_moving"])}' if a["reason_for_moving"] else ""
        lines.append(f'{names[bot]} final answer: {show(a["probability"])} (was {show(a["before"])}){moved}')
    return "\n".join(lines)


def critics_of(bot: str, round_2: dict[str, dict]) -> list[str]:
    """Which bots criticised this one in round 2, with a claim that passed the checks."""
    return [other for other, a in round_2.items() if other != bot and (
        bot in a["challenges"] if other == "skeptic"
        else a["rival"] == bot and a["why_my_method_fits_better"])]


def hide_names(text: str, letters: dict[str, str]) -> str:
    """Swap "Value bot" for "Bot B", so the judge can't tell who is who."""
    for bot, letter in letters.items():
        text = re.sub(rf"\b{bot}(?:[ -](?:bot|model)\b|(?=['’]s\b))", letter, text, flags=re.IGNORECASE)
    return text


def show_names(text: str, letters: dict[str, str]) -> str:
    names = {letter: NAMES[bot] for bot, letter in letters.items()}
    return re.sub(r"\bBot [A-D]\b", lambda m: names[m.group()], text)


# --- running one debate ---

class Debate:
    def __init__(self, engine, debate_id: int, sheet: dict, facts: list[dict], quant_probability: float):
        self.engine, self.id, self.sheet = engine, debate_id, sheet
        self.facts = {fact["id"]: fact for fact in facts}
        self.quant_probability = quant_probability
        self.about = {"ticker": sheet["ticker"], "as_of": sheet["as_of"], "facts": prompts.write_facts(facts),
                      "name": read_stock_names().get(sheet["ticker"], sheet["ticker"])}
        self.rules = prompts.RULES.format(**self.about)

    def ask(self, bot: str, system: str, request: str, answer_type, clean):
        """Ask a bot, check the answer, and let it fix mistakes once.

        `clean` takes the answer and returns (what is left after removing bad claims,
        list of problems).
        """
        model = SETTINGS["ai"]["models"][bot]
        messages = [{"role": "user", "content": request}]
        cleaned = None
        for attempt in (1, 2):
            answer, content = ai.ask(self.engine, self.id, model, system, messages, answer_type)
            if answer:
                cleaned, problems = clean(answer.model_dump())
                if not problems:
                    return cleaned
                fix = "\n".join(f"- {problem}" for problem in problems)
            else:
                fix = prompts.BAD_SHAPE
            if attempt == 1:
                if content:
                    messages = [*messages, {"role": "assistant", "content": content},
                                {"role": "user", "content": prompts.FIX.format(problems=fix)}]
        if cleaned is None:
            raise ai.AIError(f"{NAMES.get(bot, 'The judge')} did not give a usable answer.")
        return cleaned

    def check(self, claim: dict, extra: list[str]) -> list[str]:
        return [f'"{claim["claim"][:80]}": {problem}'
                for problem in factcheck.check_claim(claim, self.facts, extra)]

    def keep_good(self, claims: list[dict], extra: list[str]) -> tuple[list[dict], list[str]]:
        good, problems = [], []
        for claim in claims:
            found = self.check(claim, extra)
            problems += found
            if not found:
                good.append(claim)
        return good, problems

    @staticmethod
    def check_probability(p: float) -> list[str]:
        return [] if 0 <= p <= 1 else ["probability must be between 0 and 1, such as 0.52"]

    def save(self, round_number: int, bot: str, content: dict) -> None:
        with self.engine.begin() as connection:
            connection.execute(insert(db.messages).values(
                debate_id=self.id, round=round_number, bot=bot, content=content,
                model_name=SETTINGS["ai"]["models"][bot], prompt_version=prompts.PROMPT_VERSION))

    def everyone(self, round_number: int, bots: list[str], work) -> dict[str, dict]:
        """Run one round with all bots at once. Save each answer as soon as it arrives."""
        answers, error = {}, None
        with ThreadPoolExecutor(len(bots)) as pool:
            jobs = {pool.submit(work, bot): bot for bot in bots}
            for job in as_completed(jobs):
                try:
                    answers[jobs[job]] = job.result()
                    self.save(round_number, jobs[job], answers[jobs[job]])
                except Exception as problem:  # let the others finish, then stop
                    error = error or problem
        if error:
            raise error
        return {bot: answers[bot] for bot in bots}

    def round_1(self, bot: str) -> dict:
        def clean(a: dict):
            own = [show(self.quant_probability if bot == "quant" else a["probability"])]
            reasons, problems = self.keep_good(a["reasons"], own)
            removed = len(a["reasons"]) - len(reasons)
            mind = a["what_would_change_my_mind"]
            mind_problems = factcheck.check_text(mind, self.facts, own)
            problems += [f"what_would_change_my_mind: {p}" for p in mind_problems]
            if bot == "quant":
                a["probability"] = self.quant_probability  # never the language model's number
            bad_number = self.check_probability(a["probability"])
            if bad_number:
                return None, problems + bad_number
            return {**a, "reasons": reasons, "removed": removed,
                    "what_would_change_my_mind": "" if mind_problems else mind}, problems

        return self.ask(bot, self.rules, prompts.ROUND_1.format(method=prompts.METHODS[bot]), Round1, clean)

    def round_2(self, bot: str, first: dict) -> dict:
        numbers = [show(a["probability"]) for a in first.values()]
        details = {"method": prompts.METHODS[bot], "answers": write_round_1(first, NAMES)}

        def clean_skeptic(a: dict):
            challenges, problems = {}, []
            for target, claim in a.items():
                found = self.check(claim, numbers)
                problems += found
                if not found:
                    challenges[target] = claim
            return {"challenges": challenges, "removed": len(a) - len(challenges)}, problems

        def clean(a: dict):
            problems, removed = [], 0
            for part in ("strongest_point_against_me", "why_my_method_fits_better"):
                found = self.check(a[part], numbers)
                problems += found
                if found:
                    a[part], removed = None, removed + 1
            if a["rival"] == bot:
                problems.append("rival must be another bot, not you")
                removed += a["why_my_method_fits_better"] is not None
                a["why_my_method_fits_better"] = None
            return {**a, "removed": removed}, problems

        if bot == "skeptic":
            return self.ask(bot, self.rules, prompts.ROUND_2_SKEPTIC.format(**details),
                            Round2Skeptic, clean_skeptic)
        return self.ask(bot, self.rules, prompts.ROUND_2.format(**details), Round2, clean)

    def round_3(self, bot: str, first: dict, second: dict) -> dict:
        before = first[bot]["probability"]
        critics = critics_of(bot, second)
        numbers = [show(a["probability"]) for a in first.values()]
        task = (prompts.TASK_3_QUANT if bot == "quant" else prompts.TASK_3).format(
            before=show(before), critics=", ".join(NAMES[c] for c in critics) or "nobody this time")
        request = prompts.ROUND_3.format(
            method=prompts.METHODS[bot], answers=write_round_1(first, NAMES),
            attacks=write_round_2(second, NAMES), task=task)

        def clean(a: dict):
            wanted = before if bot == "quant" else a["probability"]
            own = [*numbers, show(wanted)]
            replies, problems = self.keep_good(a["replies"], own)
            reason = a.get("reason_for_moving")
            removed = len(a["replies"]) - len(replies)
            bad_number = self.check_probability(wanted)
            if bad_number:
                return None, problems + bad_number
            moved = abs(wanted - before) > 0.0005
            if reason:
                found = self.check(reason, own)
                problems += found
                if found:
                    reason, removed = None, removed + 1
            elif moved:
                problems.append("you moved your probability without giving a reason")
            if moved and abs(wanted - before) > SETTINGS["debate"]["max_move"] + 1e-9:
                problems.append("you moved by more than 10 percentage points")
            final = limit_move(before, wanted, has_reason=reason is not None)
            return {"replies": replies, "before": before, "probability": final, "removed": removed,
                    "reason_for_moving": reason if final != before else None}, problems

        return self.ask(bot, self.rules, request, Round3Quant if bot == "quant" else Round3, clean)

    def judge(self, first: dict, second: dict, third: dict) -> dict:
        order = random.sample(BOTS, len(BOTS))
        letters = {bot: f"Bot {letter}" for bot, letter in zip(order, "ABCD")}
        names = {**letters, "skeptic": "The Skeptic"}

        def shuffled(answers: dict) -> dict:
            return {bot: answers[bot] for bot in [*order, "skeptic"] if bot in answers}

        transcript = hide_names("\n\n".join([
            "ROUND 1, answers given alone", write_round_1(shuffled(first), names),
            "ROUND 2, criticism", write_round_2(shuffled(second), names),
            "ROUND 3, replies and final answers", write_round_3(shuffled(third), names)]), letters)
        # Q facts are Quant's, but the judge needs them to check its evidence.
        system = hide_names(prompts.JUDGE.format(**self.about), letters)

        def clean(a: dict):
            why_problems = factcheck.check_text(a["why"], self.facts, [transcript])
            uncertain = [t for t in a["still_uncertain"]
                         if not factcheck.check_text(t, self.facts, [transcript])]
            problems = [f"why: {p}" for p in why_problems]
            if len(uncertain) < len(a["still_uncertain"]):
                problems.append("still_uncertain contains a number that isn't in the debate")
            by_letter = {letter: bot for bot, letter in letters.items()}
            return {"scores": {by_letter[f"Bot {x}"]: a[x] for x in "ABCD"},
                    "best_argument": by_letter[f"Bot {a['best_argument']}"],
                    "why": "" if why_problems else show_names(a["why"], letters),
                    "still_uncertain": [show_names(t, letters) for t in uncertain],
                    "letters": letters}, problems

        answer = self.ask("judge", system, transcript, Judgement, clean)
        self.save(4, "judge", answer)
        return answer

    def summarize(self, first: dict, third: dict, judgement: dict, final: float) -> str:
        """One short paragraph. Returns "" if it can't be written: the debate still counts."""
        s = signal(final)
        result = (f"{'Buy' if s['buy'] else 'Do not buy'}, {s['strength']}. "
                  f"{show(final)} chance of beating SPY.")
        system = prompts.SUMMARY.format(result=result, name=self.about["name"], ticker=self.about["ticker"])
        debate = "\n\n".join([write_round_1(first, NAMES), write_round_3(third, NAMES),
                              "Judge: " + judgement["why"], *judgement["still_uncertain"]])

        def clean(a: dict):
            text = " ".join(a["paragraph"].split())
            problems = factcheck.check_text(text, self.facts, [debate])
            if len(text.split()) > SUMMARY_WORDS:
                problems.append(f"too long: {len(text.split())} words")
            if factcheck.FACT_ID.search(text):
                problems.append("remove the fact IDs")
            return "" if problems else text, problems

        try:
            return self.ask("summary", system, debate, Summary, clean)
        except ai.AIError:
            return ""

    def run(self) -> None:
        first = self.everyone(1, BOTS, self.round_1)
        second = self.everyone(2, [*BOTS, "skeptic"], lambda bot: self.round_2(bot, first))
        third = self.everyone(3, BOTS, lambda bot: self.round_3(bot, first, second))
        judgement = self.judge(first, second, third)

        before = {bot: a["probability"] for bot, a in first.items()}
        after = {bot: a["probability"] for bot, a in third.items()}
        weights = weights_from(track_records(self.engine))
        final = combine(after, weights)
        spread = max(after.values()) - min(after.values())
        result = {"before": before, "after": after, "weights": weights, "judge": judgement,
                  "average_before": sum(before.values()) / len(before),
                  "summary": self.summarize(first, third, judgement, final),
                  "strong_disagreement": spread > SETTINGS["debate"]["strong_disagreement"] + 1e-9}
        self.finish(final, result)

    def finish(self, final: float, result: dict) -> None:
        """Save the verdict and every prediction together. Predictions are never edited."""
        models = SETTINGS["ai"]["models"]
        rows = [(bot, stage, result[stage][bot], models[bot]) for bot in BOTS for stage in ("before", "after")]
        rows += [("average", "before", result["average_before"], "average of the bots"),
                 ("verdict", "after", final, "weighted average of the bots")]
        trained = quant.load_model().get("trained_on", "unknown")
        with self.engine.begin() as connection:
            connection.execute(insert(db.predictions), [{
                "ticker": self.sheet["ticker"], "made_on": date.fromisoformat(self.sheet["as_of"]),
                "predictor": predictor, "stage": stage, "probability": p, "price": self.sheet["price"],
                "benchmark_price": self.sheet["benchmark_price"], "debate_id": self.id,
                "model_name": f"logistic regression {trained}" if predictor == "quant" else model,
                "prompt_version": prompts.PROMPT_VERSION} for predictor, stage, p, model in rows])
            connection.execute(update(db.debates).where(db.debates.c.id == self.id).values(
                status="done", probability=final, verdict=quant.verdict(final), result=result))


# --- starting and reading debates ---

_start_lock = Lock()


def newest_debate(engine, ticker: str, as_of: date | None = None) -> dict | None:
    """The newest debate for a stock, with its messages and cost."""
    d, m, calls = db.debates, db.messages, db.ai_calls
    query = select(d).where(d.c.ticker == ticker).order_by(d.c.id.desc()).limit(1)
    if as_of:
        query = query.where(d.c.as_of == as_of)
    with engine.connect() as connection:
        row = connection.execute(query).mappings().first()
        if not row:
            return None
        sent = connection.execute(select(m.c.round, m.c.bot, m.c.model_name, m.c.content)
                                  .where(m.c.debate_id == row["id"]).order_by(m.c.id)).mappings().all()
        spent = connection.execute(select(func.coalesce(func.sum(calls.c.cost_usd), 0.0))
                                   .where(calls.c.debate_id == row["id"])).scalar()
    return {**row, "messages": [dict(message) for message in sent], "cost_usd": float(spent)}


def start(engine, ticker: str) -> Debate | None:
    """Check that a debate may run, and create it. None if today's already exists."""
    with _start_lock:
        sheet, problems = factsheet.get_fact_sheet(engine, ticker)
        as_of = date.fromisoformat(sheet["as_of"])
        existing = newest_debate(engine, ticker, as_of)
        if existing and existing["status"] != "failed":
            return None
        if problems:
            failed = ", ".join(problem.split(":")[0].lower() for problem in problems)
            raise ai.AIError(f"The fact sheet is incomplete, so the debate would be unfair. "
                             f"Could not load: {failed}.")
        if (datetime.now(NEW_YORK).date() - as_of).days > SETTINGS["debate"]["max_price_age_days"]:
            raise ai.AIError(f"Prices are from {as_of}. Run python -m backend.download first.")
        if not ai.has_credentials():
            raise ai.AIError("No Anthropic sign-in or API key was found.")
        for model in SETTINGS["ai"]["models"].values():
            ai.cost(model, 0, 0)  # raises if a model has no price
        left = SETTINGS["ai"]["daily_limit_usd"] - ai.spent_today(engine)
        if left < SETTINGS["ai"]["needed_to_start_usd"]:
            raise ai.BudgetError(f"Only ${max(left, 0):.2f} of today's AI limit is left, "
                                 "which is not enough for a debate.")
        probability, extra = quant_facts(sheet)
        facts = [*sheet["facts"], *extra]
        with engine.begin() as connection:
            sheet_id = connection.execute(select(func.max(db.fact_sheets.c.id)).where(
                db.fact_sheets.c.ticker == ticker, db.fact_sheets.c.as_of == as_of)).scalar()
            debate_id = connection.execute(insert(db.debates).values(
                ticker=ticker, as_of=as_of, fact_sheet_id=sheet_id, facts=facts,
                status="running")).inserted_primary_key[0]
    return Debate(engine, debate_id, sheet, facts, probability)


def add_summary(engine, ticker: str) -> None:
    """Write the summary for a finished debate that doesn't have one. Costs a few cents."""
    d = newest_debate(engine, ticker)
    if not d or d["status"] != "done" or d["result"].get("summary"):
        return
    answers = {n: {m["bot"]: m["content"] for m in d["messages"] if m["round"] == n} for n in (1, 3)}
    with engine.connect() as connection:
        sheet = connection.execute(select(db.fact_sheets.c.facts).where(
            db.fact_sheets.c.id == d["fact_sheet_id"])).scalar()
    old = Debate(engine, d["id"], sheet, d["facts"], d["result"]["before"]["quant"])
    text = old.summarize(answers[1], answers[3], d["result"]["judge"], d["probability"])
    with engine.begin() as connection:
        connection.execute(update(db.debates).where(db.debates.c.id == d["id"]).values(
            result={**d["result"], "summary": text}))


def _mark_failed(engine, condition, message: str) -> None:
    with engine.begin() as connection:
        connection.execute(update(db.debates).where(condition).values(status="failed", error=message[:500]))


def run_safely(debate: Debate) -> None:
    """Run a debate. If it breaks, record why instead of leaving it "running" forever."""
    this = db.debates.c.id == debate.id
    try:
        debate.run()
    except ai.AIError as error:
        _mark_failed(debate.engine, this, str(error))
    except Exception:
        _mark_failed(debate.engine, this, "Something unexpected went wrong. The server's log has details.")
        raise


def close_interrupted(engine) -> None:
    """After a restart, nothing can still be running."""
    _mark_failed(engine, db.debates.c.status == "running", "The server stopped during this debate.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run today's debate about one stock. Costs money.")
    parser.add_argument("ticker")
    ticker = parser.parse_args().ticker.upper()
    engine = db.connect()
    try:
        debate = start(engine, ticker)
    except (ai.AIError, ValueError) as error:
        sys.exit(str(error))
    if debate:
        print("Debating. This takes a few minutes...\n")
        run_safely(debate)
    add_summary(engine, ticker)
    d = newest_debate(engine, ticker)
    by_round = {n: {m["bot"]: m["content"] for m in d["messages"] if m["round"] == n} for n in (1, 2, 3)}
    for n, write in [(1, write_round_1), (2, write_round_2), (3, write_round_3)]:
        if by_round[n]:
            print(f"ROUND {n}\n{write(by_round[n], NAMES)}\n")
    if d["status"] == "done":
        judge = d["result"]["judge"]
        print(f'BEST ARGUMENT: {NAMES[judge["best_argument"]]}. {judge["why"]}\n')
        s = signal(d["probability"])
        print(f'{"BUY" if s["buy"] else "DO NOT BUY"} ({s["strength"]}), {show(d["probability"])} '
              f'chance of beating SPY\n{d["result"]["summary"]}')
    else:
        print(f'Debate {d["status"]}. {d["error"] or ""}')
    print(f'Cost: ${d["cost_usd"]:.2f}')


if __name__ == "__main__":
    main()
