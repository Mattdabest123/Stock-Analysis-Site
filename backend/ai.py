"""Talks to the AI models, counts the cost, and enforces the daily spending limit.

ask() is the only function that spends money. To add another company's models, make
ask() choose which company to call from the model's name.
"""

from datetime import datetime, time, timezone
from threading import Lock

import anthropic
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, insert, select

from backend import db
from backend.config import SETTINGS
from backend.providers import NEW_YORK


class AIError(Exception):
    """An AI call didn't work. The message is safe to show on the site."""


class BudgetError(AIError):
    """The call was not made, because it could pass today's limit."""


_lock = Lock()
_reserved = 0.0  # the most that calls still in progress could cost


def spent_today(engine) -> float:
    midnight = datetime.combine(datetime.now(NEW_YORK).date(), time(), NEW_YORK)
    query = select(func.coalesce(func.sum(db.ai_calls.c.cost_usd), 0.0)).where(
        db.ai_calls.c.created_at >= midnight.astimezone(timezone.utc))
    with engine.connect() as connection:
        return float(connection.execute(query).scalar())


def cost(model: str, input_tokens: int, output_tokens: int) -> float:
    prices = SETTINGS["ai"]["prices"]
    if model not in prices:
        raise AIError(f"{model} has no price in settings.toml, so its cost can't be counted.")
    price_in, price_out = prices[model]
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000


def client() -> anthropic.Anthropic:
    return anthropic.Anthropic(timeout=300)


def has_credentials() -> bool:
    """True if there is an API key or sign-in to try. Doesn't check that it works."""
    c = client()
    return bool(c.api_key or c.auth_token or c.credentials)


def _send(model: str, system: str, messages: list, schema: dict):
    """Make one call, turning the SDK's errors into plain messages."""
    try:
        return client().messages.create(
            model=model, system=system, messages=messages,
            max_tokens=SETTINGS["ai"]["max_output_tokens"],
            output_config={"effort": SETTINGS["ai"]["effort"],
                           "format": {"type": "json_schema", "schema": schema}})
    except anthropic.AuthenticationError as error:
        raise AIError("The Anthropic API key was not accepted.") from error
    except anthropic.NotFoundError as error:
        raise AIError(f"The model {model} was not found.") from error
    except anthropic.RateLimitError as error:
        raise AIError("Too many AI requests right now. Try again in a few minutes.") from error
    except anthropic.APIStatusError as error:
        raise AIError(f"The AI service returned an error: {error.message[:200]}") from error
    except anthropic.APIConnectionError as error:
        raise AIError("Could not reach the AI service. Check your internet connection.") from error
    except TypeError as error:  # the SDK raises this when it finds no key
        raise AIError("No Anthropic API key is set.") from error


def ask(engine, debate_id: int | None, model: str, system: str, messages: list,
        answer_type: type[BaseModel]):
    """Ask once and return (answer, reply content).

    The answer is None if the reply didn't fit the required shape.
    """
    global _reserved
    # English is about 4 characters per token. Counting 2 keeps the estimate on the high side.
    size = len(system) + sum(len(str(message["content"])) for message in messages)
    worst_case = cost(model, size // 2 + 2000, SETTINGS["ai"]["max_output_tokens"])
    with _lock:
        if spent_today(engine) + _reserved + worst_case > SETTINGS["ai"]["daily_limit_usd"]:
            raise BudgetError("Today's AI spending limit was reached.")
        _reserved += worst_case
    try:
        reply = _send(model, system, messages, anthropic.transform_schema(answer_type))
        used = reply.usage
        tokens_in = (used.input_tokens + (used.cache_creation_input_tokens or 0)
                     + (used.cache_read_input_tokens or 0))
        with engine.begin() as connection:
            connection.execute(insert(db.ai_calls).values(
                debate_id=debate_id, model_name=model, input_tokens=tokens_in,
                output_tokens=used.output_tokens,
                cost_usd=cost(model, tokens_in, used.output_tokens)))
    finally:
        with _lock:
            _reserved -= worst_case

    if reply.stop_reason == "refusal":
        raise AIError(f"{model} declined to answer.")
    texts = [block.text for block in reply.content if block.type == "text"]
    if reply.stop_reason != "end_turn" or not texts:
        return None, reply.content
    try:
        return answer_type.model_validate_json(texts[-1]), reply.content
    except ValidationError:
        return None, reply.content
