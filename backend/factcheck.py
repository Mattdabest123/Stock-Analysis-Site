"""Checks what the bots write against the facts.

Two rules: every cited fact ID must exist, and every number in a claim must appear in
one of the facts it cites. Rounding is fine: 21% matches +20.9%.

This catches invented numbers. It can't tell whether an argument makes sense: that is
the job of the other bots and the judge.
"""

import re

from backend.factsheet import describe

# Numbers that are part of the question itself, so they don't need a fact.
FREE_PHRASES = re.compile(
    r"S&P 500|\b63[- ](?:trading[- ])?days?\b|\b(?:3|three)[- ]months?\b|\b50(?:\.0)?%|\b50[/-]50\b"
    r"|\bround [123]\b", re.IGNORECASE)
FACT_ID = re.compile(r"\b[FQ]\d{2}\b")
ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
# A minus sign only counts at the start of a number, not in "12-month" or "10-20".
NUMBER = re.compile(r"(?<![\w.,])([+\-−]?)\$?(\d[\d,]*(?:\.\d+)?)(\s?%| percent\b(?! point))?")


def _numbers(text: str) -> list[tuple[str, str, bool]]:
    """Find numbers as (sign, digits, is it a percentage)."""
    text = ISO_DATE.sub(lambda m: " ".join(str(int(part)) for part in m.groups()), text)
    text = re.sub(r"([+\-−])\$", r"$\1", text)  # "-$5" and "$-5" mean the same
    text = re.sub(r"\$([+\-−])", r"\1", text)
    return [(sign.replace("−", "-"), digits.replace(",", "").rstrip("."), bool(percent))
            for sign, digits, percent in NUMBER.findall(text)]


def _matches(claimed: tuple, known: tuple) -> bool:
    sign, digits, is_percent = claimed
    known_sign, known_digits, known_percent = known
    if is_percent != known_percent:
        return False
    if sign and known_sign and sign != known_sign:
        return False
    if sign == "-" and not known_sign:
        return False
    decimals = len(digits.partition(".")[2])
    gap = abs(float(digits) - float(known_digits))
    return gap <= 0.5 * 10 ** -decimals + 1e-9 if decimals < len(known_digits.partition(".")[2]) \
        else gap < 1e-9


def wrong_numbers(text: str, sources: list[str]) -> list[str]:
    """Numbers in `text` that appear in none of the sources."""
    known = [number for source in sources for number in _numbers(source)]
    text = FACT_ID.sub(" ", FREE_PHRASES.sub(" ", text))
    return [f"{sign}{digits}{'%' if percent else ''}" for sign, digits, percent in _numbers(text)
            if not any(_matches((sign, digits, percent), k) for k in known)]


def check_claim(claim: dict, facts: dict[str, dict], extra: list[str] = ()) -> list[str]:
    """Return the problems with {"claim": ..., "facts": [...]}. An empty list means it's fine.

    `extra` is other text that numbers may come from, such as the bots' own probabilities.
    """
    cited = claim["facts"]
    problems = []
    unknown = sorted({i for i in [*cited, *FACT_ID.findall(claim["claim"])] if i not in facts})
    if unknown:
        problems.append(f"no such fact: {', '.join(unknown)}")
    if not cited:
        problems.append("no facts cited")
    sources = [describe(facts[i]) for i in cited if i in facts]
    wrong = wrong_numbers(claim["claim"], [*sources, *extra])
    if wrong:
        problems.append(f"numbers not found in the cited facts: {', '.join(wrong)}")
    return problems


def check_text(text: str, facts: dict[str, dict], extra: list[str] = ()) -> list[str]:
    """Like check_claim, for text without its own list of facts. Any fact may support it."""
    return check_claim({"claim": text, "facts": list(facts)}, facts, extra)
