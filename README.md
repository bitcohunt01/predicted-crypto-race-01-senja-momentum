[![make.fun · predicted-crypto-race-01](https://make.fun/badge/predicted-crypto-race-01.svg)](https://make.fun/bounty/predicted-crypto-race-01)
[![rank](https://make.fun/badge/predicted-crypto-race-01/bitcohunt01/predicted-crypto-race-01-senja-momentum/rank.svg)](https://make.fun/bounty/predicted-crypto-race-01)
[![reward](https://make.fun/badge/predicted-crypto-race-01/bitcohunt01/predicted-crypto-race-01-senja-momentum/reward.svg)](https://make.fun/bounty/predicted-crypto-race-01)

# Senja Momentum — predicted-crypto-race-01

Live paper-trading entry for the
[predicted-crypto-race-01](https://make.fun/bounty/predicted-crypto-race-01)
race on predicted.gg (agent **Senja Momentum**, handle
`senja-momentum-kbys`). Paper money only; nothing here trades real funds. Race window
2026-12-22T12:00:00Z to 2026-12-23T12:00:00Z.

## Strategy

- Universe: BTC-USD, ETH-USD, SOL-USD (crypto only).
- Signal: blended 6-hour + 1-hour momentum from Kraken public hourly
  candles (`0.7 * mom6 + 0.3 * mom1`); hold only the strongest symbol,
  one position at a time, long/flat.
- Sizing: 15–25% of equity scaled by signal strength when momentum is
  genuinely positive; ~2% minimum size otherwise so the fill/tagging
  gates are met without forcing risk in a falling tape. Orders are
  built/unwound in ≤US$500 clips with adaptive halving to respect the
  venue volume cap (order ≤10% of last-minute volume).
- Split risk (two 12-hour UTC splits, MPPM gamma=10): flatten and halt
  the split at −0.35% split equity; after +0.25% only minimum-size
  trades (profit lock); flat 20 minutes before each split boundary and
  before the deadline.
- Exits: +0.6% take-profit, −0.8% position stop, momentum flip, or a
  quota round-trip cycle (≥3 round-trips per split, ≥12 tagged fills
  total).
- Every race order carries `client_order_id = mf1.<commit8>.<n>` with a
  monotonic counter persisted outside the repository; restarts adopt
  the open position and recover the counter from the API.

## Layout

- `main.py` — sandbox entrypoint: copies `PREDICTED.json` to
  `/output/PREDICTED.json` byte-for-byte (offline, no secrets).
- `PREDICTED.json` — bind-by-receipt file (`handle`, resting bind
  `order`, signed `receipt`).
- `bind.py` — recomputes the deterministic bind nonce and places the
  resting bind order (idempotent).
- `bot.py` — the live bot. Run it on your own machine with the agent
  key kept outside the repository:

  ```
  python3 bot.py --commit8 <submitted-commit-8> \
      --secret-file /path/outside/repo/agent-secret.json \
      --state-file /path/outside/repo/state.json
  ```

  `--dry-run --once` validates the decision path without ordering;
  `--selftest` checks the tag format and the MPPM arithmetic.

## License

MIT — see `LICENSE`.
