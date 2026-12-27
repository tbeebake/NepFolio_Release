"""Adds up NEPSE's floorsheet into what each broker bought and sold of each share, session by session.

Usage: python -I scripts/broker_totals.py OUT_FOLDER [--from 2024-01-01]

A year of single trades is over 100 MB, which is too much for a phone. The totals of one share for one year are about
50 KB packed. Trades come from the YONEPSE data set (MIT licence, github.com/Shubhamnpk/yonepse). A session is only used
when its number of trades is the number ShareHub gives, because a few files stop early. The app reads the sessions that
are left out from ShareHub itself.

OUT/index.json          {"days": [sessions that are complete], "brokers": {"58": "Naasa Securities Co. Ltd."}}
OUT/NABIL/2026.json     {"2026-12-22": [58, 1200, 660000, 300, 165000, ...]}  broker, bought, paid, sold, received
OUT/_market/1M.json     {"from", "to", "sessions", "shares": {"NABIL": [58, 1200, 660000, 300, 165000, ...]}} for 1W, 1M, 3M, 6M and 1Y
OUT/_market/candles.json  {"days": [the last 60 sessions], "series": {"NABIL": [[open, high, low, close, shares] or null, ...]}}
A "/" in a symbol becomes "_". Running it again only reads new sessions.
"""
import gzip
import json
import os
import re
import sys
import time
import urllib.request
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from functools import partial

SOURCE = "https://raw.githubusercontent.com/Shubhamnpk/yonepse/main/data/floor_sheet"
COUNTS = "https://sharehubnepal.com/live/api/v2/floorsheet?Size=1&date="
CANDLES = 60
SPANS = {"1W": 7, "1M": 30, "3M": 91, "6M": 182, "1Y": 365}
SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9./-]{0,19}")


def read(url):
    for attempt in range(4):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(request, timeout=60) as reply:
                body = reply.read()
                return json.loads(gzip.decompress(body) if reply.headers.get("Content-Encoding") == "gzip" else body)
        except Exception:
            if attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))


def day_totals(symbols, day):
    """Totals and the day's candle by symbol, or None when the file does not hold the whole session."""
    sheet = read(f"{SOURCE}/daily/{day}.json")
    trades = sheet["transactions"]
    answer = read(COUNTS + day)
    if len({t[0] for t in trades}) != answer.get("data", answer)["totalTrades"]:
        return day, None, None
    sums = defaultdict(lambda: [0, 0.0, 0, 0.0])
    candles = {}
    # Contract numbers grow through the day, so the first and last ones give the open and the close.
    for _, stock, buyer, seller, quantity, rate, amount, *_ in sorted(trades, key=lambda t: int(t[0])):
        symbol = symbols.get(str(stock))
        if symbol is None:
            continue
        c = candles.get(symbol)
        if c is None:
            candles[symbol] = [rate, rate, rate, rate, quantity]
        else:
            c[1] = max(c[1], rate); c[2] = min(c[2], rate); c[3] = rate; c[4] += quantity
        b = sums[symbol, buyer]; b[0] += quantity; b[1] += amount
        s = sums[symbol, seller]; s[2] += quantity; s[3] += amount
    out = defaultdict(list)
    for (symbol, broker), (bought, paid, sold, received) in sorted(sums.items()):
        out[symbol] += [int(broker), int(bought), round(paid), int(sold), round(received)]
    return day, out, candles


def write(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        json.dump(value, f, separators=(",", ":"), ensure_ascii=False)
    os.replace(path + ".tmp", path)


def market(out, days, known, found):
    """What the pages about the whole market read. Small enough to be written anew every time."""
    last = date.fromisoformat(days[-1])
    starts = {name: (last - timedelta(days=n - 1)).isoformat() for name, n in SPANS.items()}
    sums = {name: defaultdict(lambda: defaultdict(lambda: [0, 0, 0, 0])) for name in SPANS}
    for folder in os.listdir(out):
        if folder.startswith((".", "_")) or not os.path.isdir(os.path.join(out, folder)):
            continue
        for year in range(last.year - 1, last.year + 1):
            path = os.path.join(out, folder, f"{year}.json")
            if not os.path.exists(path):
                continue
            for day, cells in json.load(open(path, encoding="utf-8")).items():
                for name, start in starts.items():
                    if day < start:
                        continue
                    for i in range(0, len(cells), 5):
                        s = sums[name][folder.replace("_", "/")][cells[i]]
                        for k in range(4):
                            s[k] += cells[i + 1 + k]
    for name, start in starts.items():
        inside = [d for d in days if d >= start]
        shares = {symbol: [x for broker, s in sorted(rows.items()) for x in (broker, *s)] for symbol, rows in sorted(sums[name].items())}
        write(os.path.join(out, "_market", name + ".json"), {"from": inside[0], "to": inside[-1], "sessions": len(inside), "shares": shares})
    recent = [d for d in days[-CANDLES:] if d in known or d in found]
    names = sorted({s for d in recent for s in (found.get(d) or known[d])})
    series = {s: [(found.get(d) or known[d]).get(s) for d in recent] for s in names}
    write(os.path.join(out, "_market", "candles.json"), {"days": recent, "series": series})


def main():
    out = sys.argv[1]
    first = sys.argv[sys.argv.index("--from") + 1] if "--from" in sys.argv else "2024-01-01"
    index_path = os.path.join(out, "index.json")
    done = json.load(open(index_path, encoding="utf-8"))["days"] if os.path.exists(index_path) else []
    days = [d for d in read(f"{SOURCE}/manifest.json")["availableDates"] if d >= first and d not in set(done)]
    candles_path = os.path.join(out, "_market", "candles.json")
    known = {}
    if os.path.exists(candles_path):
        old = json.load(open(candles_path, encoding="utf-8"))
        known = {d: {s: row[i] for s, row in old["series"].items() if row[i]} for i, d in enumerate(old["days"])}
    # Sessions that were added up before candles were kept.
    again = [d for d in done[-CANDLES:] if d not in known]
    symbols = {k: v["symbol"].strip().upper() for k, v in read(f"{SOURCE}/lookups/stocks.json").items()}
    symbols = {k: v for k, v in symbols.items() if SYMBOL.fullmatch(v)}
    brokers = read(f"{SOURCE}/lookups/brokers.json")
    found, short, drawn = {}, [], {}
    with ProcessPoolExecutor(min(5, os.cpu_count() or 1)) as pool:
        for day, totals, candles in pool.map(partial(day_totals, symbols), days + again):
            if totals is None:
                short.append(day)
            else:
                drawn[day] = candles
                if day not in done:
                    found[day] = totals
    fresh = defaultdict(dict)
    for day, totals in found.items():
        for symbol, row in totals.items():
            fresh[symbol, day[:4]][day] = row
    for (symbol, year), rows in fresh.items():
        path = os.path.join(out, symbol.replace("/", "_"), year + ".json")
        old = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
        write(path, dict(sorted({**old, **rows}.items())))
    complete = sorted(set(done) | set(found))
    if complete:
        market(out, complete, known, drawn)
    # Last, so a run that stops halfway is done again.
    write(index_path, {"days": complete, "brokers": brokers})
    print(f"{len(found)} sessions added, {len(short)} left out as incomplete: {' '.join(short)}")


if __name__ == "__main__":
    main()
