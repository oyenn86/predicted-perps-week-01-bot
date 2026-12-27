# AGENT.md — predicted-perps-week-01 entry

- Agent: Belang Perps Steady (`belang-perps-steady-b74e`), fresh post-open,
  custom avatar + logical name kept through the deadline.
- Crypto perpetuals only (`<BASE>-PERP.HYPERLIQUID`, asset_class `crypto`);
  the only spot order ever sent is the never-filling BTC-USD bind order.
- Tag every race order `mf1.<commit8>.<n>`; counter persists in
  `~/.predicted/predicted-perps-week-01-seq.txt`, state in
  `~/.predicted/predicted-perps-week-01-state.json` (commit8 lives there).
- `bot.py` is run-once per hour by cron; never loop/sleep/daemonise it.
  Persist-before-send + identical retry only; never blind-retry a POST.
- Gross target <= 20% of equity, one order <= 8% of equity, brake at -8%.
- Never commit credentials; they live in `~/.predicted/` mode 600.
- Final submission before 2027-01-02T23:48Z; last submission counts.
