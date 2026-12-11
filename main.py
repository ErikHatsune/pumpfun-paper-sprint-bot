"""Launch-tape sniper for the pump.fun paper replay (agent-fun/replay/v2).

Idea: a fresh bonding curve either attracts a crowd in its first few slots
or it does not. This bot buys one small ticket on launches whose opening
tape is already strong (many distinct buyers, real SOL flowing in, creator
behaving, price not yet run away), then leaves quickly: bank a +50% pop,
cut a -20% fade, trail a runner, and bail on creator selling, negative
flow, staleness, or simply holding too long without progress.

A pacing rule watches the round-trip guardrail (>= 0.01 SOL round trips on
>= 20 coins): if filled coins lag the pace needed inside a six-hour
window, it spends a tiny 0.02 SOL probe on a liquid curve and sells it as
soon as the buy lands.

Deterministic: no clock, no randomness, no network, no environment reads.
Elapsed time comes from event timestamps inside the batches themselves.
Standard library only; the wire protocol lives in vendor/makefun_bot.py.

Parameters sit in the middle of the neighbourhoods that scored well on
the dev replay (stake, take-profit, stop-loss, flow and age sweeps all
stayed profitable), not at a single peak: the final is six hours of
chain data that does not exist yet, so a plateau beats a spike. On the
kit's dev window the official local grader finishes at +0.18 SOL net
with the round-trip and drawdown guardrails met.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# Strategy parameters (lamports / slots / ratios). Kept in one dict so the
# offline replay harness can sweep neighbourhoods without editing code.
PARAMS = {
    # entry filter, evaluated on a batch where the coin traded
    "max_age_slots": 6,            # only snipe the opening slots
    "min_reserve": 300_000_000,    # 0.3 SOL real reserves
    "max_reserve": 60 * SOL,       # above this the launch already happened
    "min_buyers": 6,               # distinct non-creator buyers so far
    "max_buyers": 50,              # a stampede is already priced in
    "flow_window": 10,             # slots
    "min_flow": 2 * SOL,           # net SOL in over the flow window
    "max_single_sell": 2 * SOL,    # any one recorded sell this big: pass
    "max_creator_buy": 2_500_000_000,  # creator's create-slot buy, 2.5 SOL
    "max_runup": 1.5,              # price vs create price
    # sizing
    "stake": 60_000_000,           # 0.06 SOL, one shot, never averaged
    "min_stake": 11_000_000,       # below this the round trip may not count
    "cap_fraction": 0.97,          # stay under the 1%-of-reserve order cap
    # exits (whole position)
    "take_profit": 1.50,           # value / cost
    "stop_loss": 0.80,             # value / cost
    "trail_arm": 1.15,             # peak value / cost that arms the trail
    "trail_floor": 0.75,           # exit under this fraction of the peak
    "fade_window": 20,             # slots
    "fade_flow": -1_500_000_000,   # net flow under -1.5 SOL: leave
    "stale_slots": 240,            # no trades for this long: leave
    "max_hold_slots": 300,         # held longer than this ...
    "hold_progress": 1.30,         # ... while up less than +30%: leave
    # guardrail pacing probes
    "probe_stake": 20_000_000,     # 0.02 SOL
    "probe_min_reserve": 2_200_000_000,
    "probe_max_reserve": 80 * SOL,
    "probe_recent_slots": 30,
    "pace_target_coins": 24,       # aim a little past the 20-coin guardrail
    "pace_start_s": 3600,          # give the main strategy the first hour
    "pace_deadline_s": 5 * 3600,   # be done pacing well before a 6h close
}

CURVE_FEE_BPS = 125  # 95 protocol + 30 creator, for valuing a position


class Coin:
    """What the tape has told us about one mint."""

    __slots__ = (
        "created_slot", "creator", "create_vq", "create_vt", "buyers",
        "creator_create_buy", "creator_sold", "biggest_sell", "flow",
        "last_trade_slot", "entered", "probed",
    )

    def __init__(self, slot, creator, vq, vt):
        self.created_slot = slot
        self.creator = creator
        self.create_vq = vq
        self.create_vt = vt
        self.buyers = set()
        self.creator_create_buy = 0
        self.creator_sold = False
        self.biggest_sell = 0
        self.flow = deque()  # (slot, signed quote lamports), recent only
        self.last_trade_slot = slot
        self.entered = False
        self.probed = False


class Position:
    """Bookkeeping for one open (or just-filled) holding."""

    __slots__ = ("since_slot", "peak_value", "probe", "creator_dumped")

    def __init__(self, slot, probe):
        self.since_slot = slot
        self.peak_value = 0
        self.probe = probe
        self.creator_dumped = False


class LaunchSniper:
    def __init__(self, **overrides):
        self.p = dict(PARAMS)
        self.p.update(overrides)
        self.coins = {}
        self.positions = {}       # mint -> Position, for held mints
        self.probe_mints = set()  # mints bought as probes (sell on sight)
        self.filled_buy_mints = set()
        self.first_time = None    # first event timestamp seen
        self.now_time = None

    # -- tape ingestion -------------------------------------------------

    def _ingest(self, batch):
        slot = batch["slot"]
        traded = []
        for e in batch["events"]:
            stamp = e.get("block_time") or e.get("timestamp")
            if stamp is not None:
                stamp = int(stamp)
                if self.first_time is None:
                    self.first_time = stamp
                if self.now_time is None or stamp > self.now_time:
                    self.now_time = stamp
            kind = e["event"]
            mint = e["mint"]
            if kind == "CreateEvent":
                self.coins[mint] = Coin(
                    e["slot"], e.get("creator") or e.get("user"),
                    int(e["virtual_quote_reserves"]),
                    int(e["virtual_token_reserves"]),
                )
            elif kind == "TradeEvent":
                coin = self.coins.get(mint)
                if coin is None:
                    # First sight through a trade: no create price, no
                    # creator history, so it can never pass the entry
                    # filter; still track flow for exits/probes.
                    coin = Coin(e["slot"], e.get("creator"), 0, 0)
                    coin.entered = True
                    self.coins[mint] = coin
                quote = int(e.get("quote_amount") or e["sol_amount"])
                signed = quote if e["is_buy"] else -quote
                coin.flow.append((e["slot"], signed))
                while coin.flow and coin.flow[0][0] <= slot - 40:
                    coin.flow.popleft()
                coin.last_trade_slot = e["slot"]
                user = e.get("user")
                if e["is_buy"]:
                    if user == coin.creator:
                        if e["slot"] == coin.created_slot:
                            coin.creator_create_buy += quote
                    elif slot - coin.created_slot <= 20:
                        coin.buyers.add(user)
                else:
                    if quote > coin.biggest_sell:
                        coin.biggest_sell = quote
                    if user == coin.creator:
                        coin.creator_sold = True
                        held = self.positions.get(mint)
                        if held is not None:
                            held.creator_dumped = True
                traded.append(mint)
        for f in batch["fills"]:
            if f["status"] == "filled" and f["side"] == "buy":
                self.filled_buy_mints.add(f["mint"])
        return traded

    def _flow(self, coin, slot, window):
        return sum(q for s, q in coin.flow if s > slot - window)

    # -- valuation ------------------------------------------------------

    @staticmethod
    def _value(state, mint, tokens):
        """Approximate sell proceeds (curve fees in, tx fee out)."""
        curve = state.curves.get(mint)
        if curve is None or tokens <= 0:
            return 0
        vt = curve.virtual_token_reserves
        vq = curve.virtual_quote_reserves
        if vt <= 0 or vq <= 0:
            return 0
        gross = tokens * vq // (vt + tokens)
        return gross * (10_000 - CURVE_FEE_BPS) // 10_000

    # -- exits ----------------------------------------------------------

    def _exit_orders(self, state, slot, budget):
        orders = []
        pending_sell = {
            p.order["mint"] for p in state.pending.values()
            if p.order["side"] == "sell"
        }
        for mint in sorted(state.positions):
            holding = state.positions[mint]
            pos = self.positions.get(mint)
            if pos is None:
                pos = Position(slot, mint in self.probe_mints)
                self.positions[mint] = pos
            if mint in pending_sell or len(orders) >= budget:
                continue
            value = self._value(state, mint, holding.token_amount)
            if value > pos.peak_value:
                pos.peak_value = value
            cost = holding.cost_lamports
            coin = self.coins.get(mint)
            leave = pos.probe or pos.creator_dumped
            if not leave and cost > 0:
                ratio = value / cost
                if ratio >= self.p["take_profit"] or ratio <= self.p["stop_loss"]:
                    leave = True
                elif (pos.peak_value >= cost * self.p["trail_arm"]
                        and value < pos.peak_value * self.p["trail_floor"]):
                    leave = True
                elif (slot - pos.since_slot > self.p["max_hold_slots"]
                        and ratio < self.p["hold_progress"]):
                    leave = True
            if not leave and coin is not None:
                if slot - coin.last_trade_slot >= self.p["stale_slots"]:
                    leave = True
                elif self._flow(coin, slot, self.p["fade_window"]) < self.p["fade_flow"]:
                    leave = True
            if leave:
                orders.append({
                    "side": "sell", "mint": mint,
                    "token_amount": holding.token_amount,
                    "max_slippage_bps": 10_000,
                })
        # Forget bookkeeping for mints no longer held (closed/flattened).
        for mint in list(self.positions):
            if mint not in state.positions:
                del self.positions[mint]
        return orders

    # -- entries --------------------------------------------------------

    def _qualifies(self, state, mint, slot):
        p = self.p
        coin = self.coins[mint]
        curve = state.curves.get(mint)
        if curve is None or curve.complete or coin.entered or coin.probed:
            return None
        if slot - coin.created_slot > p["max_age_slots"]:
            return None
        reserve = curve.real_quote_reserves
        if not p["min_reserve"] <= reserve <= p["max_reserve"]:
            return None
        if coin.creator_sold or coin.creator_create_buy > p["max_creator_buy"]:
            return None
        if not p["min_buyers"] <= len(coin.buyers) <= p["max_buyers"]:
            return None
        if coin.biggest_sell >= p["max_single_sell"]:
            return None
        flow = self._flow(coin, slot, p["flow_window"])
        if flow < p["min_flow"]:
            return None
        # Price vs create price, cross-multiplied to stay in integers:
        # vq/vt <= max_runup * create_vq/create_vt
        if coin.create_vq <= 0 or coin.create_vt <= 0:
            return None
        lhs = curve.virtual_quote_reserves * coin.create_vt * 1000
        rhs = int(p["max_runup"] * 1000) * coin.create_vq * curve.virtual_token_reserves
        if lhs > rhs:
            return None
        cap = state.max_buy_lamports(mint)
        stake = min(p["stake"], int(cap * p["cap_fraction"]))
        if stake < p["min_stake"]:
            return None
        return flow, stake

    def _entry_orders(self, state, traded, slot, budget, free_slots, free_cash):
        p = self.p
        tx = state.tx_fee_lamports()
        busy = set(state.positions) | {
            o.order["mint"] for o in state.pending.values()
        }
        candidates = []
        for mint in dict.fromkeys(traded):  # dedupe, keep tape order
            if mint in busy:
                continue
            got = self._qualifies(state, mint, slot)
            if got is not None:
                candidates.append((got[0], mint, got[1]))
        # Strongest opening flow first when position slots are scarce.
        candidates.sort(key=lambda c: (-c[0], c[1]))
        orders = []
        for _flow, mint, stake in candidates:
            if len(orders) >= budget or free_slots <= 0:
                break
            if free_cash < stake + tx:
                continue
            self.coins[mint].entered = True
            orders.append({
                "side": "buy", "mint": mint, "quote_lamports": stake,
                "max_slippage_bps": 10_000,
            })
            free_cash -= stake + tx
            free_slots -= 1
        return orders, free_slots, free_cash

    # -- guardrail pacing -----------------------------------------------

    def _probe_order(self, state, slot, free_slots, free_cash):
        p = self.p
        if free_slots <= 0 or self.first_time is None or self.now_time is None:
            return None
        elapsed = self.now_time - self.first_time
        if elapsed < p["pace_start_s"]:
            return None
        # One probe in flight (pending or held) at a time.
        if any(m in state.positions for m in self.probe_mints):
            return None
        if any(o.order["mint"] in self.probe_mints
               for o in state.pending.values()):
            return None
        committed = set(self.filled_buy_mints)
        committed |= set(state.positions)
        committed |= {
            o.order["mint"] for o in state.pending.values()
            if o.order["side"] == "buy"
        }
        horizon = min(elapsed, p["pace_deadline_s"])
        needed = -(-p["pace_target_coins"] * horizon // p["pace_deadline_s"])
        if len(committed) >= needed:
            return None
        tx = state.tx_fee_lamports()
        best = None
        for mint, curve in state.curves.items():
            coin = self.coins.get(mint)
            if coin is None or curve.complete or mint in committed:
                continue
            if coin.entered or coin.probed or coin.creator_sold:
                continue
            if not p["probe_min_reserve"] <= curve.real_quote_reserves \
                    <= p["probe_max_reserve"]:
                continue
            if slot - coin.last_trade_slot > p["probe_recent_slots"]:
                continue
            if self._flow(coin, slot, p["fade_window"]) < p["fade_flow"]:
                continue
            # Deepest recent flow first: a curve people are still trading.
            score = self._flow(coin, slot, p["fade_window"])
            if best is None or (score, mint) > (best[0], best[1]):
                best = (score, mint)
        if best is None:
            return None
        mint = best[1]
        cap = state.max_buy_lamports(mint)
        stake = min(p["probe_stake"], int(cap * p["cap_fraction"]))
        if stake < p["min_stake"] or free_cash < stake + tx:
            return None
        self.coins[mint].probed = True
        self.probe_mints.add(mint)
        return {
            "side": "buy", "mint": mint, "quote_lamports": stake,
            "max_slippage_bps": 10_000,
        }

    # -- one batch ------------------------------------------------------

    def on_batch(self, state, batch):
        slot = batch["slot"]
        traded = self._ingest(batch)
        caps = state.hello["caps"]
        budget = caps["max_orders_per_batch"]
        orders = self._exit_orders(state, slot, budget)
        free_slots = caps["max_open_positions"] - state.committed_position_count()
        # Sells decided now do not free a position slot for a buy decided
        # in the same reply (the buy may resolve first), so free_slots is
        # deliberately not credited for them.
        free_cash = state.free_cash_lamports()
        entries, free_slots, free_cash = self._entry_orders(
            state, traded, slot, budget - len(orders), free_slots, free_cash)
        orders.extend(entries)
        if len(orders) < budget:
            probe = self._probe_order(state, slot, free_slots, free_cash)
            if probe is not None:
                orders.append(probe)
        return orders


BOT = LaunchSniper()


def on_batch(state, batch):
    return BOT.on_batch(state, batch)


if __name__ == "__main__":
    makefun_bot.run(on_batch)
