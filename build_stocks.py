#!/usr/bin/env python3
"""Send the Markets table to a reTerminal E1001 e-paper display.

Every run: read tickers.txt, get the quotes from Twelve Data,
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

ROWS = 8                     # rows in each of the two columns
SLOTS = ROWS * 2
BATCH = 8                    # tickers the free plan allows per minute
MINUTE = 65                  # seconds to wait before asking for more
NAME_WIDTH = 20              # room for a name, in average letters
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

# ------------------------------------------------------------- ticker list


def parse_symbol(text: str) -> str | None:
    """The ticker to ask for, or None if this cannot be one."""
    word = re.sub(r"\s+", "", text.upper()).lstrip("^$")
    word = ALIASES.get(word, word)
    # Only these characters may ever reach a web address.
    return word if re.fullmatch(r"[A-Z0-9]{1,10}([.-][A-Z0-9]{1,4})?", word) else None


def parse_tickers(text: str) -> tuple[list[tuple[str, list[tuple[str, str]]]], list[str]]:
    """Two columns of (title, [(ticker, chosen name)]), and what is wrong with the list.

    A line ending in a colon, such as "Stocks:", starts a column. Without any,
    the tickers simply fill the left column and then the right.
    """
    columns: list[tuple[str, list[tuple[str, str]]]] = []
    problems: list[str] = []
    seen: set[str] = set()
    for number_, line in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        line = "".join(c for c in line.split("#")[0].strip() if c.isprintable())
        if not line:
            continue
        if line.endswith(":"):
            columns.append((" ".join(line[:-1].split())[:24], []))
            continue
        typed, _, name = line.partition(",")
        symbol = parse_symbol(typed)
        if symbol in NOT_AVAILABLE:
            problems.append(f"{symbol} is not in the free data plan")
        elif not symbol:
            problems.append(f"Line {number_} of tickers.txt is not a ticker")
        elif symbol not in seen:
            seen.add(symbol)
            if not columns:
                columns.append(("", []))
            columns[-1][1].append((symbol, " ".join(name.split())))
    if len(columns) == 1:
        title, tickers = columns[0]
        columns = [(title, tickers[:ROWS]), ("", tickers[ROWS:])]
    columns = (columns + [("", []), ("", [])])[:2] if len(columns) < 2 else [
        columns[0], (columns[1][0], [t for _, tickers in columns[1:] for t in tickers])]
    shown = [(title, tickers[:ROWS]) for title, tickers in columns]
    extra = len(seen) - sum(len(tickers) for _, tickers in shown)
    if extra:
        problems.append(f"No room for {extra} more (8 per column)")
    return shown, problems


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


def fetch_all(symbols: list[str], key: str) -> dict[str, dict]:
    """All quotes, a batch per minute. Fails as a whole, so rows never mix old and new."""
    quotes: dict[str, dict] = {}
    for start in range(0, len(symbols), BATCH):
        if start:
            time.sleep(MINUTE)
        batch = symbols[start:start + BATCH]
        try:
            quotes.update(fetch(batch, key))
        except ServiceError as error:
            print(f"Twelve Data: {error}, trying once more")
            time.sleep(MINUTE)
            quotes.update(fetch(batch, key))
    return quotes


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


def make_row(symbol: str, name: str, quote: dict | None) -> dict[str, str]:
    q = quote or {}
    name = name or INDEX_FUNDS.get(symbol, ("",))[0]
    price, previous = number(q.get("close")), number(q.get("previous_close"))
    percent = (price / previous - 1) * 100 if price and previous else None
    return {
        # Funds that stand in for an index say so: "S&P 500 (SPY)".
        "name": fit_name(f"{name} ({symbol})" if name else symbol),
        "price": money(price),
        "change": signed(percent, unit="%"),
    }


def table(columns: list[tuple[str, list[tuple[str, str]]]], problems: list[str],
          quotes: dict[str, dict], now: datetime) -> dict[str, str]:
    """Every value on the page under a simple name: r1 to r8 on the left, r9 to r16 on the right."""
    missing = [s for _, tickers in columns for s, _ in tickers if s not in quotes]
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
    for side, (title, tickers) in enumerate(columns):
        values[f"title{side + 1}"] = title
        for n in range(ROWS):
            row = (make_row(*tickers[n], quotes.get(tickers[n][0])) if n < len(tickers)
                   else {"name": "", "price": "", "change": ""})
            values.update({f"r{side * ROWS + n + 1}_{k}": v for k, v in row.items()})
    # A space, not nothing, so an unused box does not show its old value.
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
    columns, problems = parse_tickers(text)
    symbols = [symbol for _, tickers in columns for symbol, _ in tickers]
    if not symbols:
        print("tickers.txt has no tickers, so the display keeps its last figures")
        return 1
    try:
        quotes = fetch_all(symbols, settings["TWELVE_DATA_API_KEY"])
    except ServiceError as error:
        print(f"Twelve Data: {error}")
        quotes = {}
    if not quotes:
        print("No quotes, so the display keeps its last figures")
        return 1
    values = table(columns, problems, quotes, datetime.now(timezone.utc))
    if preview:
        print(json.dumps(values, ensure_ascii=False, indent=1))
        return 0
    try:
        push(values, settings["SENSECRAFT_API_KEY"], settings["SENSECRAFT_DEVICE_ID"])
    except ServiceError as error:
        print(f"SenseCraft: {error}")
        return 1
    # Counts and tickers only: these logs are public.
    print(f"Sent {len(quotes)} of {len(symbols)} tickers: {', '.join(quotes)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
