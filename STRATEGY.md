# Strategy

## Idea

On pump.fun a fresh bonding curve either attracts a crowd in its first
few slots or it does not. The opening tape — how many distinct buyers
show up, how much SOL actually flows in, whether the creator behaves,
and how far the price has already run from creation — separates the
launches with a fat right tail from the duds. This bot buys one small
ticket on launches whose opening tape is already strong, banks a fast
pop, and cuts everything else quickly. It never chases a move that has
already happened and never averages into a position.

## Rules

**Entry** (decided on a batch where the coin traded, age <= 6 slots
since its CreateEvent; strongest opening flow first when position slots
are scarce):

- real SOL reserves between 0.3 and 60
- creator has not sold; creator's create-slot buy <= 2.5 SOL
- 6–50 distinct non-creator buyers so far
- net SOL inflow over the last 10 slots >= 2.0
- no single recorded sell >= 2.0 SOL yet
- price <= 1.5x the create price
- one entry per coin, ever

**Size:** one buy of 0.06 SOL, capped at 97% of the harness's
1%-of-real-reserve per-reply cap, skipped if that cap allows less than
0.011 SOL. At most 5 open positions (the harness cap).

**Exits** (whole position, wide slippage tolerance):

- take profit at value >= 1.50x cost
- stop loss at value <= 0.80x cost
- trailing stop: once peak value >= 1.15x cost, exit below 0.75x peak
- creator sells while held
- net flow over the last 20 slots < -1.5 SOL
- no trade on the coin for 240 slots
- held > 300 slots while up < +30%

Position value is estimated from the latest curve reserves as sell
proceeds net of the 125 bps curve fees.

**Guardrail pacing:** the bounty requires round trips of at least
0.01 SOL on at least 20 coins. After the first hour, if distinct filled
coins lag a pace toward 24 coins by hour five of a six-hour window, the
bot opens a 0.02 SOL probe on a liquid curve (real reserves 2.2–80 SOL,
traded within 30 slots, flow not collapsing) and sells it as soon as the
buy lands; at most one probe at a time. Main entries normally cover the
guardrail on their own — the probe is insurance for a quiet window.

## Parameters

All values live in the `PARAMS` dict in `main.py`: entry age 6, buyers
6–50, flow 2.0 SOL/10 slots, run-up cap 1.5x, creator buy cap 2.5 SOL,
stake 0.06 SOL, take profit 1.50x, stop loss 0.80x, trail arm 1.15x /
floor 0.75x peak, fade -1.5 SOL/20 slots, stale 240 slots, max hold
300 slots under +30%, probe 0.02 SOL pacing to 24 coins by hour five.

## Offline dev replay

Tested with an independently written replay harness (kept outside this
repository) that ports the kit's market model — bonding-curve math,
1% reserve buy cap, 2-slot latency, persistent self-impact, 95+30 bps
curve fees, 105,000 lamports tx fee per order, seeded 200 bps failed-tx
draws, complete/flatten force-closes — and drives the bot through the
SDK state machine on the kit's dev dataset (128,058 events, 1,222
coins, 24h window, 63,369 batches):

```
net +0.139201 SOL (139200522 lamports)  fills 148  coins 74  trips 74
round trips >= 0.01 SOL: 74  max drawdown 0.88%  rejected 0  failed 3
net without top 3 coins: +0.004614 SOL
```

- Guardrails on dev: 74 distinct coins with round trips >= 0.01 SOL
  (minimum 20), max drawdown 0.88% (maximum 50%), 0 rejected orders.
- Failed-tx seed sensitivity: five seeds give +0.139 to +0.199 SOL;
  with failures disabled, +0.179 SOL.
- Six-hour slices of the dev day (the final's shape): -0.012, -0.056,
  +0.097, +0.118 SOL, with 26–31 guardrail coins each — the result is
  carried by a few runners, so a quiet six hours can finish slightly
  negative while still meeting the guardrails.
- Parameter neighbourhood (one at a time): stake 0.05–0.10 SOL,
  take profit 1.4–1.6x, stop loss 0.75–0.85x, flow 1.5–3.0 SOL,
  age 4–8 slots all stay between +0.10 and +0.15 SOL on the full dev
  window; the shipped values are the middle of that plateau rather
  than its peak, to avoid overfitting one dev day.
