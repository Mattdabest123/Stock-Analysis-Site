"""Reads settings.toml, .env and the stock list."""

import os
import tomllib
from pathlib import Path

from dotenv import dotenv_values, load_dotenv

ROOT = Path(__file__).resolve().parent.parent

load_dotenv(ROOT / ".env")
# A line left blank in .env, such as "ANTHROPIC_API_KEY=", means "not set".
for _name in dotenv_values(ROOT / ".env"):
    if not os.environ.get(_name, "").strip():
        os.environ.pop(_name, None)

with open(ROOT / "settings.toml", "rb") as f:
    SETTINGS = tomllib.load(f)


def secret(name: str) -> str:
    """Return an API key from .env, or explain how to add it."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is not set. Copy .env.example to .env and add your key.")
    return value


def read_stock_names() -> dict[str, str]:
    """Return {ticker: name} from the stock list file, in order."""
    names = {}
    for line in (ROOT / SETTINGS["prices"]["stock_list"]).read_text().splitlines():
        ticker, _, name = line.split("#")[0].strip().partition(" ")
        if ticker:
            names.setdefault(ticker.upper(), name.strip() or ticker.upper())
    return names


def read_stock_list() -> list[str]:
    return list(read_stock_names())
