"""Reads settings.toml, .env and the stock list."""

import os
import tomllib
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent

load_dotenv(ROOT / ".env")

with open(ROOT / "settings.toml", "rb") as f:
    SETTINGS = tomllib.load(f)


def secret(name: str) -> str:
    """Return an API key from .env, or explain how to add it."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is not set. Copy .env.example to .env and add your key.")
    return value


def read_stock_list() -> list[str]:
    """Return the tickers in the stock list file, in order, without repeats."""
    lines = (ROOT / SETTINGS["prices"]["stock_list"]).read_text().splitlines()
    tickers = [line.split("#")[0].strip().upper() for line in lines]
    return list(dict.fromkeys(t for t in tickers if t))
