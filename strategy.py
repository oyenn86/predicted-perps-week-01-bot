"""Low-variance trend sizing for BTC/ETH/SOL perpetuals.

The race is scored by MPPM at gamma=10, which punishes variance roughly
five times its annualised square.  This module therefore keeps gross
exposure near a fifth of equity, sizes each leg by trend strength, and
shrinks every leg when realised hourly volatility rises.  Pure functions
only: no network, no clock, no state.
"""
import math

# symbol -> maximum absolute weight (fraction of equity, signed notional)
CAPS = {
    "BTC-PERP.HYPERLIQUID": 0.12,
    "ETH-PERP.HYPERLIQUID": 0.08,
    "SOL-PERP.HYPERLIQUID": 0.06,
}
GROSS_CAP = 0.26
DEADBAND = 0.012          # ignore drifts smaller than 1.2% of equity
MAX_ORDER_FRAC = 0.08     # one order never exceeds 8% of equity
MIN_ORDER_FRAC = 0.004    # dust floor: 0.4% of equity


def ema(values, span):
    if not values:
        raise ValueError("ema needs at least one value")
    k = 2.0 / (span + 1.0)
    out = values[0]
    for v in values[1:]:
        out += k * (v - out)
    return out


def hourly_vol(closes, window=48):
    """Stdev of hourly log returns over the trailing window."""
    rets = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
    rets = rets[-window:]
    if len(rets) < 8:
        return 0.01
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return max(math.sqrt(var), 1e-5)


def trend_score(closes):
    """Signed score in (-1, 1): EMA gap measured in volatility units."""
    if len(closes) < 50:
        return 0.0
    price = closes[-1]
    gap = (ema(closes, 12) - ema(closes, 48)) / price
    vol = hourly_vol(closes)
    # A gap of ~1.6 hourly sigmas is already a strong, mature trend.
    return math.tanh(gap / (1.6 * vol))


def vol_scale(closes):
    """Full size in calm tape, down to 35% size when hourly vol > ~1.4%."""
    return min(1.0, max(0.35, 0.005 / hourly_vol(closes)))


def target_weights(closes_by_symbol, equity, start_equity=100000.0):
    """Signed target weight per symbol; flat if the drawdown brake trips."""
    if equity <= 0.92 * start_equity:
        return {sym: 0.0 for sym in CAPS}
    # De-risk smoothly while underwater: at -4% equity, trade at half size;
    # the hard brake above still flattens everything at -8%.
    underwater = min(1.0, max(0.5, 1.0 - 12.5 * max(0.0, 1.0 - equity / start_equity)))
    weights = {}
    for sym, cap in CAPS.items():
        closes = closes_by_symbol.get(sym) or []
        weights[sym] = (cap * trend_score(closes) * vol_scale(closes) * underwater
                        if closes else 0.0)
    gross = sum(abs(w) for w in weights.values())
    if gross > GROSS_CAP:
        weights = {s: w * GROSS_CAP / gross for s, w in weights.items()}
    return weights


def plan_orders(equity, current_notional, weights, prices, force_after_hours=None,
                hours_since_order=None):
    """Return [(symbol, side, notional_usd, qty)] moving toward targets.

    Deltas inside the deadband are skipped unless no order has been sent
    for `force_after_hours` (keeps the >=10 fills gate reachable in a
    flat week) and the delta still clears the dust floor.
    """
    forced = (force_after_hours is not None and hours_since_order is not None
              and hours_since_order >= force_after_hours)
    orders = []
    for sym in CAPS:
        price = prices.get(sym)
        if not price or price <= 0 or equity <= 0:
            continue
        delta = weights.get(sym, 0.0) * equity - current_notional.get(sym, 0.0)
        if abs(delta) < MIN_ORDER_FRAC * equity:
            continue
        if abs(delta) < DEADBAND * equity and not forced:
            continue
        # Split into chunks of at most MAX_ORDER_FRAC, at most two per tick;
        # any remainder is picked up by the next hourly tick.
        remaining = delta
        for _ in range(2):
            if abs(remaining) < MIN_ORDER_FRAC * equity:
                break
            chunk = max(-MAX_ORDER_FRAC * equity,
                        min(MAX_ORDER_FRAC * equity, remaining))
            orders.append((sym, "buy" if chunk > 0 else "sell",
                           abs(chunk), abs(chunk) / price))
            remaining -= chunk
    if forced and not orders and equity > 0:
        # Guarantee the activity gate: one dust-floor order on the leg
        # closest to target, toward target (or trimming a long / covering
        # a short when already on target, never adding past the cap).
        priced = [s for s in CAPS if prices.get(s, 0) > 0]
        if priced:
            sym = max(priced, key=lambda s: abs(
                weights.get(s, 0.0) * equity - current_notional.get(s, 0.0)))
            delta = weights.get(sym, 0.0) * equity - current_notional.get(sym, 0.0)
            if delta != 0:
                chunk = math.copysign(MIN_ORDER_FRAC * equity, delta)
            else:
                chunk = (-MIN_ORDER_FRAC * equity
                         if current_notional.get(sym, 0.0) > 0
                         else MIN_ORDER_FRAC * equity)
            orders.append((sym, "buy" if chunk > 0 else "sell",
                           abs(chunk), abs(chunk) / prices[sym]))
    return orders
