#!/usr/bin/env python3
"""Send the Markets table to a reTerminal E1001 e-paper display.

Every run: read tickers.txt, get all quotes from Twelve Data in one request,
then push the finished table to the display through SenseCraft's push API.

Prices go only to the owner's own device. They are never written to this public
repository or its logs, because the free data plan is for personal use.

Uses only the Python standard library. Needs two secrets in the environment:
TWELVE_DATA_API_KEY and SENSECRAFT_API_KEY, plus SENSECRAFT_DEVICE_ID.
`python3 build_stocks.py --preview` prints the table instead of sending it.
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from build_news import load_env

# ---------------------------------------------------------------- settings

ROWS = 8                     # table rows on the display, and the free plan's limit per minute
NAME_WIDTH = 16.5            # room for a name, in average letters
NOTE_MAX = 66                # characters that fit the line under the table
UNKNOWN = "–"
MINUS = "−"

TIMEZONE = ZoneInfo(os.environ.get("DISPLAY_TIMEZONE") or "America/Los_Angeles")
QUOTE_URL = "https://api.twelvedata.com/quote"
PUSH_URL = "https://sensecraft-hmi-api.seeed.cc/api/v1/user/device/push_data"

# The free plan has US stocks and ETFs but not the indices themselves, so an
# index name becomes the best-known fund that follows it.
INDEX_FUNDS = {
    "SPY": ("S&P 500", "SPX GSPC INX SP500 S&P500"),
    "QQQ": ("Nasdaq 100", "NDX NASDAQ100"),
    "ONEQ": ("Nasdaq Comp.", "IXIC NASDAQ NASDAQCOMPOSITE"),
    "DIA": ("Dow Jones", "DJI DJIA INDU DOWJONES"),
    "IWM": ("Russell 2000", "RUT RUSSELL2000"),
}
ALIASES = {word: fund for fund, (_, words) in INDEX_FUNDS.items() for word in words.split()}
NOT_AVAILABLE = {"VIX"}
DEFAULT_TICKERS = "\n".join(INDEX_FUNDS)

# ------------------------------------------------------------- ticker list


def parse_symbol(text: str) -> str | None:
    """The ticker to ask for, or None if this cannot be one."""
    word = re.sub(r"\s+", "", text.upper()).lstrip("^$")
    word = ALIASES.get(word, word)
    # Only these characters may ever reach a web address.
    return word if re.fullmatch(r"[A-Z0-9]{1,10}([.-][A-Z0-9]{1,4})?", word) else None


def parse_tickers(text: str) -> tuple[list[tuple[str, str]], list[str]]:
    """(ticker, chosen name) pairs, and what is wrong with the list."""
    tickers: dict[str, str] = {}
    problems = []
    for number_, line in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        line = line.split("#")[0].strip()
        if not line:
            continue
        typed, _, name = line.partition(",")
        symbol = parse_symbol(typed)
        if symbol in NOT_AVAILABLE:
            problems.append(f"{symbol} is not in the free data plan")
        elif symbol:
            name = "".join(c for c in " ".join(name.split()) if c.isprintable())
            tickers.setdefault(symbol, name)
        else:
            problems.append(f"Line {number_} of tickers.txt is not a ticker")
    if len(tickers) > ROWS:
        problems.append(f"Showing the first {ROWS} of {len(tickers)} tickers")
    return list(tickers.items())[:ROWS], problems


# ------------------------------------------------------------------ quotes


class ServiceError(Exception):
    """A service could not be used. The message never holds a key."""


def call(url: str, headers: dict, body: dict | None = None):
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers={
        "Content-Type": "application/json", "User-Agent": "SeeedStudioDashboard/1.0", **headers})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read(2_000_000) or b"{}")
    except urllib.error.HTTPError as error:
        raise ServiceError(f"HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        raise ServiceError(type(error).__name__) from None


def number(value) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def fetch(symbols: list[str], key: str) -> dict[str, dict]:
    """Quotes by ticker. A ticker the service does not know is left out."""
    query = urllib.parse.urlencode({"symbol": ",".join(symbols)})
    data = call(f"{QUOTE_URL}?{query}", {"Authorization": f"apikey {key}"})
    if not isinstance(data, dict):
        raise ServiceError("unexpected answer")
    if data.get("status") == "error" and (len(symbols) > 1 or data.get("code") != 404):
        raise ServiceError(f"error {data.get('code')}")
    # One ticker comes back on its own, several come back by ticker.
    found = {symbols[0]: data} if len(symbols) == 1 else data
    return {s: q for s, q in found.items()
            if s in symbols and isinstance(q, dict) and number(q.get("close"))}


# ----------------------------------------------------------------- display


def money(value: float | None) -> str:
    """7,012.35 · 0.0421 · 742,000"""
    if value is None:
        return UNKNOWN
    size = abs(value)
    return f"{value:,.{4 if 0 < size < 1 else 0 if size >= 100_000 else 2}f}"


def signed(value: float | None, places: int = 2, unit: str = "") -> str:
    if value is None:
        return UNKNOWN
    text = f"{abs(value):,.{places}f}"
    sign = "" if not text.strip("0.,") else "+" if value > 0 else MINUS
    return f"{sign}{text}{unit}"


def width(text: str) -> float:
    """Rough width of a text, in average letters."""
    return sum(1.6 if c in "MWmw@%" else 1.25 if c.isupper() or c == "&"
               else 0.55 if c in " .,'ijlt()|" else 1 for c in text)


def fit_name(text: str) -> str:
    text = " ".join(text.split())
    if width(text) <= NAME_WIDTH:
        return text
    while text and width(text) > NAME_WIDTH - 1:
        text = text[:-1]
    return text.rstrip(" ,.&-(") + "…"


COLUMNS = ("name", "symbol", "price", "change", "change_pct", "open", "prev_close",
           "day_high", "day_low", "high_52w", "low_52w", "range_52w")


def make_row(symbol: str, name: str, quote: dict | None) -> dict[str, str]:
    q = quote or {}
    year = q.get("fifty_two_week") or {}
    price, previous = number(q.get("close")), number(q.get("previous_close"))
    high, low = number(year.get("high")), number(year.get("low"))
    change = price - previous if price and previous else None
    place = (price - low) / (high - low) * 100 if price and high and low and high > low else None
    return {
        "name": fit_name(name or INDEX_FUNDS.get(symbol, ("",))[0] or q.get("name") or symbol),
        "symbol": symbol,
        "price": money(price),
        "change": signed(change, 4 if price and price < 1 else 2),
        "change_pct": signed(change / previous * 100 if change is not None else None, unit="%"),
        "open": money(number(q.get("open"))), "prev_close": money(previous),
        "day_high": money(number(q.get("high"))), "day_low": money(number(q.get("low"))),
        "high_52w": money(high), "low_52w": money(low),
        "range_52w": UNKNOWN if place is None else f"{max(0, min(100, place)):.0f}%",
    }


def table(tickers: list[tuple[str, str]], problems: list[str], quotes: dict[str, dict],
          now: datetime) -> dict[str, str]:
    """Every value on the page under a simple name such as r1_price."""
    missing = [s for s, _ in tickers if s not in quotes]
    if missing:
        problems = [f"Not found: {', '.join(missing)}", *problems]
    is_open = any(q.get("is_market_open") is True for q in quotes.values())
    note = ". ".join(problems)
    days = [str(q.get("datetime") or "")[:10] for q in quotes.values()]
    if not note and not is_open and max(days, default=""):
        day = datetime.fromisoformat(max(days))
        note = f"Prices from {day:%a}, {day:%b} {day.day}"
    local = now.astimezone(TIMEZONE)
    values = {
        "updated": f"Updated {local:%b} {local.day}, {local.strftime('%I:%M %p').lstrip('0')}",
        "market": "Market open" if is_open else "Market closed",
        "note": note if len(note) <= NOTE_MAX else note[: NOTE_MAX - 1].rstrip(" ,") + "…",
    }
    rows = [make_row(symbol, name, quotes.get(symbol)) for symbol, name in tickers]
    rows += [dict.fromkeys(COLUMNS, "") for _ in range(ROWS - len(rows))]
    for n, row in enumerate(rows, 1):
        # A space, not nothing, so an unused row does not show its old values.
        values.update({f"r{n}_{column}": row[column] or " " for column in COLUMNS})
    return {k: v or " " for k, v in values.items()}


# --------------------------------------------------------------------- run


def push(values: dict[str, str], key: str, device: str) -> None:
    answer = call(PUSH_URL, {"api-key": key}, {"device_id": int(device), "data": values})
    code = answer.get("code") if isinstance(answer, dict) else None
    if code not in (None, 0, 200, "0", "200"):
        raise ServiceError(f"error {code}")


def main() -> int:
    here = Path(__file__).resolve().parent
    load_env(here / ".env")
    preview = "--preview" in sys.argv
    needed = ["TWELVE_DATA_API_KEY"]
    needed += [] if preview else ["SENSECRAFT_API_KEY", "SENSECRAFT_DEVICE_ID"]
    settings = {name: os.environ.get(name, "").strip() for name in needed}
    absent = [name for name, value in settings.items() if not value]
    if absent:
        print(f"Nothing to do yet: {' and '.join(absent)} not set")
        return 0
    text = (here / "tickers.txt").read_text(encoding="utf-8", errors="replace")
    tickers, problems = parse_tickers(text)
    if not tickers:
        tickers, _ = parse_tickers(DEFAULT_TICKERS)
        problems.append("No tickers in tickers.txt, showing the main ones")

    quotes: dict[str, dict] = {}
    for attempt in (1, 2):
        try:
            quotes = fetch([s for s, _ in tickers], settings["TWELVE_DATA_API_KEY"])
            break
        except ServiceError as error:
            print(f"Twelve Data: {error}")
            if attempt == 1:
                time.sleep(65)  # the free plan counts requests per minute
    if not quotes:
        print("No quotes, so the display keeps its last figures")
        return 1
    values = table(tickers, problems, quotes, datetime.now(timezone.utc))
    if preview:
        print(json.dumps(values, ensure_ascii=False, indent=1))
        return 0
    try:
        push(values, settings["SENSECRAFT_API_KEY"], settings["SENSECRAFT_DEVICE_ID"])
    except ServiceError as error:
        print(f"SenseCraft: {error}")
        return 1
    # Counts and tickers only: these logs are public.
    print(f"Sent {len(quotes)} of {len(tickers)} tickers: {', '.join(quotes)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
