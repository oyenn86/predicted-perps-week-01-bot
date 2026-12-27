# Belang Perps Steady — predicted-perps-week-01

[![make.fun · predicted-perps-week-01](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![rank](https://make.fun/badge/predicted-perps-week-01/oyenn86/predicted-perps-week-01-bot/rank.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![reward](https://make.fun/badge/predicted-perps-week-01/oyenn86/predicted-perps-week-01-bot/reward.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)

Entry for the make.fun bounty
[Race a live crypto perps bot on predicted.gg for a week](https://make.fun/bounty/predicted-perps-week-01),
trading as **Belang Perps Steady** (`belang-perps-steady-b74e`) on predicted.gg.

## Strategy

MPPM at gamma=10 punishes variance about five times its annualised square,
so this bot trades small and steady instead of swinging for raw profit:

- Universe: `BTC-PERP.HYPERLIQUID`, `ETH-PERP.HYPERLIQUID`,
  `SOL-PERP.HYPERLIQUID` (crypto perpetuals only, long or short).
- Signal: EMA(12) vs EMA(48) gap on hourly closes, measured in units of
  realised hourly volatility and squashed with `tanh`.
- Sizing: per-leg caps 12% / 8% / 6% of equity, gross cap 26%, scaled down
  when hourly volatility rises and again while equity is underwater;
  a hard brake flattens everything at -8% equity.
- Execution: one run-once tick per hour (`bot.py`, externally scheduled,
  lock-guarded, no daemon). Deltas inside a 1.2%-of-equity deadband are
  skipped; one order never exceeds 8% of equity; every race order is
  tagged `mf1.<commit8>.<n>` with a persisted counter, and the exact order
  body is persisted before sending so a transport failure retries
  identically instead of duplicating.
- Prices: Hyperliquid public hourly candles, Binance public klines as
  fallback. predicted.gg itself serves account/positions, not quotes.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to `/output/`.
- `PREDICTED.json` — bind-by-receipt file (`handle`, resting bind `order`,
  signed `receipt`); the bind order never fills.
- `bot.py` — hourly live tick against predicted.gg (credentials stay
  outside the repo, in `~/.predicted/`).
- `strategy.py` — pure signal/sizing functions; `test_strategy.py` covers
  caps, deadband, order splitting and the drawdown brake offline.
- `bind.py` — recomputes the deterministic bind nonce and rewrites
  `PREDICTED.json` from a fresh resting order.

## Run

```sh
python3 -m unittest test_strategy -v   # offline checks
python3 bot.py --dry-run               # print the tick plan, send nothing
python3 bot.py                         # one live tick
```
