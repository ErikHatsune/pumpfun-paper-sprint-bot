# Pump.fun Paper Sprint bot

[![make.fun · u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![rank](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/ErikHatsune/pumpfun-paper-sprint-bot/rank.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![reward](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/ErikHatsune/pumpfun-paper-sprint-bot/reward.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)

A deterministic Python 3.13 (standard library only) trading bot for the
make.fun **Pump.fun Paper Sprint: Free Entry, Six Hours, Top 10 Paid**
bounty (`u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c`), speaking
the `agent-fun/replay/v2` wire protocol through the vendored SDK shim in
`vendor/makefun_bot.py`.

## What it does

A launch sniper: it buys one small ticket (0.06 SOL, capped by the
harness's 1%-of-real-reserve order cap) on fresh pump.fun bonding curves
whose opening tape is already strong — at least 6 distinct non-creator
buyers and at least 2 SOL net inflow within the first 6 slots, creator
has not sold and bought at most 2.5 SOL at creation, no single sell of
2 SOL or more yet, and price still within 1.5x the create price. At most
5 positions are open at once, one entry per coin, never averaged down.

Exits sell the whole position on the first of: take profit +50%,
stop loss -20%, a trailing stop armed at +15% that exits under 75% of
the peak, creator selling, net flow below -1.5 SOL over 20 slots, no
trades for 240 slots, or holding over 300 slots while up less than +30%.

A pacing rule guards the round-trip minimum (at least 0.01 SOL on at
least 20 coins): if filled coins lag the pace needed inside six hours,
it places a 0.02 SOL probe on a liquid, still-trading curve and sells it
as soon as the buy lands.

See [STRATEGY.md](STRATEGY.md) for the full rule set, parameters, and
offline dev-replay results.

## Layout

- `main.py` — the strategy (all parameters in one `PARAMS` dict).
- `vendor/makefun_bot.py` — the official Python SDK shim from the kit,
  copied byte-for-byte.
- `STRATEGY.md` — rules, parameters, dev results.
- `LICENSE` — MIT.

The bot reads no clock, randomness, network, or environment; elapsed
time comes from event timestamps in the batches, so two runs over the
same data produce byte-identical replies.
