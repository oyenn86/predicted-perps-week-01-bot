"""Hourly run-once tick for Belang Perps Steady on predicted.gg.

One invocation = one tick: read account/positions, fetch hourly closes,
compute low-variance trend targets, send at most a few tagged market
orders, persist state, exit.  No loop, no sleep, no daemon; scheduling is
external (cron).  A lock file makes overlapping ticks harmless.

Safety rules baked in:
- crypto perpetuals only (<BASE>-PERP.HYPERLIQUID, asset_class crypto)
- every race order tagged mf1.<commit8>.<n>, n from a persisted counter
- the exact order body is persisted BEFORE it is sent; a transport
  failure is retried next tick with the identical body/client_order_id,
  never with a fresh id (no blind duplicate orders)
- GETs retry with Connection: close; POSTs are never blind-retried
- credentials live outside the repo (~/.predicted/...), never committed

Usage: python3 bot.py [--dry-run]
Env: PREDICTED_CRED, BOT_STATE, BOT_SEQ, RACE_COMMIT8 (or state commit8)
"""
import fcntl
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from strategy import CAPS, plan_orders, target_weights  # noqa: E402

BASES = ["https://predicted.gg", "https://api.predicted.gg"]
CRED_PATH = os.environ.get(
    "PREDICTED_CRED", os.path.expanduser("~/.predicted/predicted-perps-week-01.json"))
STATE_PATH = os.environ.get(
    "BOT_STATE", os.path.expanduser("~/.predicted/predicted-perps-week-01-state.json"))
SEQ_PATH = os.environ.get(
    "BOT_SEQ", os.path.expanduser("~/.predicted/predicted-perps-week-01-seq.txt"))
LOCK_PATH = STATE_PATH + ".lock"
UA = "belang-perps-steady/1.0"
COINS = {"BTC-PERP.HYPERLIQUID": "BTC", "ETH-PERP.HYPERLIQUID": "ETH",
         "SOL-PERP.HYPERLIQUID": "SOL"}


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, STATE_PATH)


def next_seq():
    try:
        n = int(open(SEQ_PATH).read().strip() or "0")
    except (OSError, ValueError):
        n = 0
    n += 1
    with open(SEQ_PATH, "w") as f:
        f.write(str(n))
    return n


class Api:
    def __init__(self, api_key):
        self.key = api_key

    def _once(self, base, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(base + path, data=data, method=method, headers={
            "Accept": "application/json", "Content-Type": "application/json",
            "User-Agent": UA, "Connection": "close",
            "Authorization": "Bearer " + self.key})
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read().decode() or "{}")

    def get(self, path):
        last = None
        for base in BASES:
            for _ in range(3):
                try:
                    return self._once(base, "GET", path)
                except Exception as exc:  # transport drops are common; GET is safe
                    last = exc
                    time.sleep(1)
        raise RuntimeError(f"GET {path} failed: {last}")

    def post_order(self, body):
        """Single attempt. Caller persisted the body; identical retry only."""
        return self._once(BASES[0], "POST", "/v1/orders", body)


def _get_json(url, payload=None, tries=2):
    """Public price GET/POST with retry; 429/451/5xx are source failures."""
    last = None
    for attempt in range(tries):
        try:
            data = json.dumps(payload).encode() if payload is not None else None
            req = urllib.request.Request(url, data=data, headers={
                "Accept": "application/json", "Content-Type": "application/json",
                "User-Agent": UA, "Connection": "close"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode())
        except Exception as exc:
            last = exc
            if attempt + 1 < tries:
                time.sleep(1.5 * (attempt + 1))
    raise last


def hyperliquid_closes(coin, hours=96):
    end = int(time.time() * 1000)
    rows = _get_json("https://api.hyperliquid.xyz/info",
                     {"type": "candleSnapshot",
                      "req": {"coin": coin, "interval": "1h",
                              "startTime": end - hours * 3600_000, "endTime": end}})
    return [float(row["c"]) for row in rows]


def coinbase_closes(coin, hours=96):
    rows = _get_json("https://api.exchange.coinbase.com/products/"
                     f"{coin}-USD/candles?granularity=3600")
    # [time, low, high, open, close, volume], newest first
    return [float(row[4]) for row in reversed(rows)][-hours:]


def okx_closes(coin, hours=96):
    body = _get_json("https://www.okx.com/api/v5/market/candles"
                     f"?instId={coin}-USDT&bar=1H&limit={hours}")
    # [ts, open, high, low, close, ...], newest first
    return [float(row[4]) for row in reversed(body.get("data") or [])]


def kraken_closes(coin, hours=96):
    pair = {"BTC": "XBTUSD", "ETH": "ETHUSD", "SOL": "SOLUSD"}[coin]
    body = _get_json("https://api.kraken.com/0/public/OHLC"
                     f"?pair={pair}&interval=60")
    if body.get("error"):
        raise RuntimeError(f"kraken error {body['error']}")
    rows = next(v for k, v in (body.get("result") or {}).items() if k != "last")
    return [float(row[4]) for row in rows][-hours:]


def bitstamp_closes(coin, hours=96):
    body = _get_json(f"https://www.bitstamp.net/api/v2/ohlc/{coin.lower()}usd/"
                     f"?step=3600&limit={hours}")
    return [float(row["close"]) for row in body["data"]["ohlc"]]


def binance_closes(coin, hours=96):
    rows = _get_json(f"https://api.binance.com/api/v3/klines?symbol={coin}USDT"
                     f"&interval=1h&limit={hours}", tries=1)
    return [float(row[4]) for row in rows]


PRICE_SOURCES = (("hyperliquid", hyperliquid_closes),
                 ("coinbase", coinbase_closes),
                 ("okx", okx_closes),
                 ("kraken", kraken_closes),
                 ("bitstamp", bitstamp_closes),
                 ("binance", binance_closes))


def fetch_closes():
    closes, source = {}, {}
    for sym, coin in COINS.items():
        for name, fn in PRICE_SOURCES:
            try:
                series = [p for p in fn(coin) if p > 0]
                if len(series) >= 50:
                    closes[sym], source[sym] = series, name
                    break
                print(f"price source {name} {coin} short: {len(series)} bars",
                      flush=True)
            except Exception as exc:
                print(f"price source {name} {coin} failed: {exc}", flush=True)
    return closes, source


def position_prices(positions):
    """Mark price implied by open positions: last-resort price so a forced
    order can still be sized when every public candle source is down."""
    out = {}
    for p in positions.get("items", []):
        sym = p.get("symbol")
        if sym not in COINS:
            continue
        mark = p.get("mark_price") or p.get("entry_price")
        if mark:
            out[sym] = abs(float(mark))
            continue
        qty, value = p.get("qty"), p.get("market_value") or p.get("notional")
        if qty and value:
            out[sym] = abs(float(value) / float(qty))
    return {s: p for s, p in out.items() if p > 0}


def account_equity(account):
    for domain in account.get("domains", []):
        if domain.get("domain") == "crypto_perp":
            return float(domain["domain_equity"])
    return float(account.get("equity") or account.get("cash") or 0)


def position_notionals(positions):
    out = {}
    for p in positions.get("items", []):
        sym = p.get("symbol")
        if sym not in CAPS:
            continue
        value = None
        for key in ("market_value", "notional", "value"):
            if p.get(key) is not None:
                value = float(p[key])
                break
        if value is None and p.get("qty") is not None:
            mark = float(p.get("mark_price") or p.get("entry_price") or 0)
            value = float(p["qty"]) * mark
        if value is None:
            continue
        side = str(p.get("side") or "").lower()
        if side in ("short", "sell") and value > 0:
            value = -value
        out[sym] = value
    return out


QTY_DECIMALS = {"BTC-PERP.HYPERLIQUID": 4, "ETH-PERP.HYPERLIQUID": 4,
                "SOL-PERP.HYPERLIQUID": 2}


def fmt_qty(qty, symbol=None):
    # Venue qty increments differ per perp (SOL steps 0.01, ETH 0.0001);
    # floor to the symbol's decimals so orders are accepted and never
    # exceed the planned notional.
    import math
    decimals = QTY_DECIMALS.get(symbol, 4)
    floored = math.floor(qty * 10 ** decimals) / 10 ** decimals
    return f"{floored:.{decimals}f}".rstrip("0").rstrip(".") or "0"


def send(api, state, body, dry_run):
    if dry_run:
        print("DRY-RUN order", json.dumps(body), flush=True)
        return True
    state["pending"] = body
    save_state(state)  # persist exact body before sending
    try:
        result = api.post_order(body)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        print(f"order {body['client_order_id']} refused HTTP {exc.code}: {detail}",
              flush=True)
        state["pending"] = None
        save_state(state)
        return "refused"
    except Exception as exc:
        print(f"order {body['client_order_id']} transport error, kept pending "
              f"for identical retry: {exc}", flush=True)
        return False
    print(f"order {body['client_order_id']} {body['side']} {body['symbol']} "
          f"qty {body['qty']}: {json.dumps(result)[:240]}", flush=True)
    state["pending"] = None
    state["last_order_at"] = now_iso()
    state["orders_sent"] = state.get("orders_sent", 0) + 1
    save_state(state)
    return True


def tick(dry_run=False):
    cred = load_json(CRED_PATH, {})
    if not cred.get("api_key"):
        raise RuntimeError(f"no api_key in {CRED_PATH}")
    state = load_json(STATE_PATH, {})
    commit8 = os.environ.get("RACE_COMMIT8") or state.get("commit8")
    if not commit8:
        raise RuntimeError("commit8 unknown: set RACE_COMMIT8 or state.commit8")
    api = Api(cred["api_key"])

    # Identical retry of a previously persisted, unconfirmed order first.
    if state.get("pending"):
        print("retrying pending order identically:", state["pending"]["client_order_id"],
              flush=True)
        if not send(api, state, state["pending"], dry_run):
            return state

    account = api.get("/v1/account")
    equity = account_equity(account)
    positions = api.get("/v1/positions")
    current = position_notionals(positions)
    closes, source = fetch_closes()
    prices = {s: c[-1] for s, c in closes.items() if c}
    for sym, mark in position_prices(positions).items():
        prices.setdefault(sym, mark)
        source.setdefault(sym, "position-mark")
    weights = target_weights(closes, equity)
    hours_since = None
    if state.get("last_order_at"):
        last = datetime.fromisoformat(state["last_order_at"])
        hours_since = (datetime.now(timezone.utc) - last).total_seconds() / 3600
    plan = plan_orders(equity, current, weights, prices,
                       force_after_hours=6, hours_since_order=hours_since)
    print(f"{now_iso()} equity={equity:.2f} positions={current} "
          f"weights={{ {', '.join(f'{s}:{w:+.3f}' for s, w in weights.items())} }} "
          f"prices={prices} source={source} plan={len(plan)}", flush=True)
    for sym, side, notional, qty in plan:
        body = {"client_order_id": f"mf1.{commit8}.{next_seq() if not dry_run else 0}",
                "symbol": sym, "asset_class": "crypto", "side": side,
                "type": "market", "time_in_force": "gtc", "qty": fmt_qty(qty, sym)}
        outcome = send(api, state, body, dry_run)
        if outcome is False:
            break  # transport error: pending kept, next tick retries identically
        # a venue refusal of one leg does not block the other legs
    state["last_tick"] = now_iso()
    state["last_equity"] = equity
    if not dry_run:
        save_state(state)
    return state


def main():
    dry_run = "--dry-run" in sys.argv
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    lock = open(LOCK_PATH, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another tick holds the lock; exiting", flush=True)
        return 0
    tick(dry_run=dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
