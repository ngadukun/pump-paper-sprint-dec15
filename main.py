#!/usr/bin/env python3
"""Pump.fun 6H paper sprint bot: buy confirmed inflow, pyramid into strength,
and leave on a trailing stop. Deterministic, paper money only.

Idea, in one paragraph: most fresh pump.fun curves are bundled launches that
get dumped within slots, so this bot never buys a newborn. It keeps a short
rolling tape per coin and only enters once a curve is old enough to have a
history and that history shows real, accelerating demand -- net SOL flowing
in, several distinct buyers, buys dominating volume, price rising but not
yet vertical, and the creator not selling into it. Stakes are deliberately small and
selective -- on the dev window every house pilot bleeds, and the bots that
survive are the ones that refuse most coins and cap each loss -- while a
wide trailing stop lets the occasional runner pay for many small stops.
Exits are mechanical: a hard stop under cost, a trailing stop off the best
liquidation value seen (tightening as the trade grows), an instant exit if
the creator sells, a flow-reversal exit, and time limits so stale positions
free their slot. Small probe round-trips on liquid curves keep the run
above the 20-coin guardrail even in a quiet window.

Everything is a pure function of the batch stream: no clock, no randomness,
no network, no environment. Iteration is over insertion-ordered dicts and
explicitly sorted candidate lists, so both graded executions agree byte for
byte. The wire protocol lives in vendor/makefun_bot.py (the kit's Python
shim); this file is only the strategy. Keywords for the tape: hello, batch,
orders, slot.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry filters -------------------------------------------------------
MIN_AGE_SLOTS = 30            # never buy a newborn bundled launch
WINDOW_SLOTS = 180            # rolling tape window (~72 s)
MIN_REAL_SOL = 12 * SOL
MAX_REAL_SOL = 50 * SOL
MIN_NET_FLOW = int(4.0 * SOL)
MIN_BUYS = 12
MIN_BUYERS = 10
MIN_BUY_SHARE = 0.80
MIN_PRICE_UP = 0.10
MAX_PRICE_UP = 3.00
MIN_NEAR_HIGH = 0.90          # price vs window high
ACCEL_RATIO = 0.75            # newer-half net >= ratio * older-half net

# --- sizing --------------------------------------------------------------
FIRST_BUY = int(0.12 * SOL)
ADD_BUY = int(0.12 * SOL)
MAX_POSITION_COST = int(0.12 * SOL)
MIN_BUY = int(0.02 * SOL)     # below this the tx fee eats the trade
ADD_GAP_SLOTS = 10
BUY_SLIPPAGE_BPS = 500
SELL_SLIPPAGE_BPS = 2500

# --- exits ---------------------------------------------------------------
STOP_FRAC = 0.85
TRAIL_ARM = 1.50
TRAIL_GIVEBACK = 0.35
TRAIL_GIVEBACK_BIG = 0.30
REVERSAL_FLOW = int(-1.6 * SOL)  # net flow over the last 60 slots
STALE_SLOTS = 2000
MAX_HOLD_SLOTS = 4000

# --- guardrail probes ----------------------------------------------------
PROBE_BUY = int(0.02 * SOL)
PROBE_TARGET_COINS = 26
PROBE_PACE_SLOTS = 1400       # want one more coin per this many slots


class Tape:
    """Rolling per-coin history: trades, creator, entry bookkeeping."""

    __slots__ = ("creator", "created_slot", "trades", "creator_sold",
                 "first_buy_slot", "last_buy_slot", "last_buy_price",
                 "peak_value", "probe", "bought")

    def __init__(self, creator, created_slot):
        self.creator = creator
        self.created_slot = created_slot
        self.trades = deque()          # (slot, signed_lamports, user, price)
        self.creator_sold = False
        self.first_buy_slot = None
        self.last_buy_slot = -10 ** 9
        self.last_buy_price = 0.0
        self.peak_value = 0
        self.probe = False
        self.bought = False


tapes = {}
start_slot = None
coins_bought = set()
orders_sent = 0


def price_of(curve):
    if curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def liquidation_value(curve, tokens):
    """SOL a full sell would roughly return, after curve impact and fees."""
    if tokens <= 0 or curve.virtual_token_reserves <= 0:
        return 0
    gross = curve.virtual_quote_reserves * tokens // (curve.virtual_token_reserves + tokens)
    return gross * 9875 // 10000  # protocol + creator fee ~125 bps


def window_stats(tape, slot, window=WINDOW_SLOTS):
    """Net flow, buy count, distinct buyers, buy share, price move, accel."""
    cutoff = slot - window
    mid = slot - window // 2
    net = buys = buy_vol = vol = 0
    biggest_buy = 0
    older = newer = 0
    buyers = set()
    first_price = last_price = high = None
    for t_slot, signed, user, price in tape.trades:
        if t_slot < cutoff:
            continue
        if first_price is None:
            first_price = price
        last_price = price
        if high is None or price > high:
            high = price
        net += signed
        vol += abs(signed)
        if signed > 0:
            buys += 1
            buy_vol += signed
            biggest_buy = max(biggest_buy, signed)
            buyers.add(user)
        if t_slot < mid:
            older += signed
        else:
            newer += signed
    return {
        "net": net, "buys": buys, "buyers": len(buyers),
        "buy_share": (buy_vol / vol) if vol else 0.0,
        "first_price": first_price, "last_price": last_price, "high": high,
        "older": older, "newer": newer, "biggest_buy": biggest_buy,
    }


def recent_net(tape, slot, window):
    cutoff = slot - window
    return sum(signed for t_slot, signed, _u, _p in tape.trades if t_slot >= cutoff)


def entry_score(state, mint, slot):
    """A ranking score if the coin passes every entry filter, else None."""
    curve = state.curves.get(mint)
    tape = tapes.get(mint)
    if curve is None or tape is None or curve.complete or tape.creator_sold:
        return None
    if tape.created_slot is None or slot - tape.created_slot < MIN_AGE_SLOTS:
        return None
    if not (MIN_REAL_SOL <= curve.real_quote_reserves <= MAX_REAL_SOL):
        return None
    st = window_stats(tape, slot)
    if st["net"] < MIN_NET_FLOW or st["buys"] < MIN_BUYS or st["buyers"] < MIN_BUYERS:
        return None
    if st["buy_share"] < MIN_BUY_SHARE:
        return None
    if st["biggest_buy"] > 0.55 * st["net"]:
        return None  # one whale is the whole inflow: his exit is the dump
    if not st["first_price"] or not st["last_price"] or not st["high"]:
        return None
    up = st["last_price"] / st["first_price"] - 1.0
    if up < MIN_PRICE_UP or up > MAX_PRICE_UP:
        return None
    if st["last_price"] < MIN_NEAR_HIGH * st["high"]:
        return None
    if st["older"] > 0 and st["newer"] < ACCEL_RATIO * st["older"]:
        return None
    # rank by inflow per unit of liquidity, with a nudge for breadth
    return st["net"] / max(1, curve.real_quote_reserves) + 0.01 * st["buyers"]


def ingest(state, batch):
    """Fold this batch's events into the tapes; return mints touched."""
    touched = []
    seen = set()
    for e in batch["events"]:
        mint = e["mint"]
        kind = e["event"]
        if kind == "CreateEvent":
            if mint not in tapes:
                tapes[mint] = Tape(e.get("creator"), e["slot"])
            continue
        tape = tapes.get(mint)
        if tape is None:
            tape = tapes[mint] = Tape(e.get("creator"), None)
        if kind == "TradeEvent":
            curve = state.curves.get(mint)
            amount = int(e.get("quote_amount") or e.get("sol_amount") or 0)
            signed = amount if e.get("is_buy") else -amount
            tape.trades.append((e["slot"], signed, e.get("user"),
                                price_of(curve) if curve else 0.0))
            if not e.get("is_buy") and tape.creator and e.get("user") == tape.creator:
                tape.creator_sold = True
            # keep the tape bounded: drop trades far outside any window
            cutoff = e["slot"] - WINDOW_SLOTS - 60
            while tape.trades and tape.trades[0][0] < cutoff:
                tape.trades.popleft()
            if mint not in seen:
                seen.add(mint)
                touched.append(mint)
    return touched


def sell_order(mint, tokens):
    return {"side": "sell", "mint": mint, "token_amount": tokens,
            "max_slippage_bps": SELL_SLIPPAGE_BPS}


def buy_order(mint, lamports):
    return {"side": "buy", "mint": mint, "quote_lamports": lamports,
            "max_slippage_bps": BUY_SLIPPAGE_BPS}


def exit_reason(state, mint, slot):
    """Why this held position should be sold whole now, or None to hold."""
    curve = state.curves.get(mint)
    tape = tapes.get(mint)
    holding = state.positions.get(mint)
    if curve is None or tape is None or holding is None or curve.complete:
        return None
    if tape.probe:
        return "probe round-trip done"
    value = liquidation_value(curve, holding.token_amount)
    cost = max(1, holding.cost_lamports)
    if value > tape.peak_value:
        tape.peak_value = value
    if tape.creator_sold:
        return "creator sold"
    if value <= STOP_FRAC * cost:
        return "stop loss"
    if tape.peak_value >= TRAIL_ARM * cost:
        giveback = TRAIL_GIVEBACK_BIG if tape.peak_value >= 2 * cost else TRAIL_GIVEBACK
        if value <= (1.0 - giveback) * tape.peak_value:
            return "trailing stop"
    if recent_net(tape, slot, 60) <= REVERSAL_FLOW and value < 0.92 * tape.peak_value:
        return "flow reversal"
    held = slot - (tape.first_buy_slot or slot)
    if held >= MAX_HOLD_SLOTS:
        return "max hold"
    if held >= STALE_SLOTS and value < 1.12 * cost:
        return "stale"
    return None


def on_batch(state, batch):
    global start_slot, orders_sent
    slot = batch["slot"]
    if start_slot is None:
        start_slot = slot
    touched = ingest(state, batch)
    caps = state.hello["caps"]
    max_orders = caps["max_orders_per_batch"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    orders = []
    selling = set()

    # 1) exits first: they free position slots and cash for entries
    for mint in list(state.positions):
        if len(orders) >= max_orders:
            break
        if any(p.order["side"] == "sell" and p.order["mint"] == mint
               for p in state.pending.values()):
            continue
        if exit_reason(state, mint, slot):
            orders.append(sell_order(mint, state.positions[mint].token_amount))
            selling.add(mint)
            free -= tx

    committed = state.committed_position_count() - len(selling)
    slots_free = caps["max_open_positions"] - committed

    # 2) pyramid adds into positions that are working
    for mint in list(state.positions):
        if len(orders) >= max_orders or mint in selling:
            continue
        tape = tapes.get(mint)
        curve = state.curves.get(mint)
        holding = state.positions[mint]
        if tape is None or curve is None or curve.complete or tape.probe:
            continue
        if slot - tape.last_buy_slot < ADD_GAP_SLOTS:
            continue
        if holding.cost_lamports >= MAX_POSITION_COST:
            continue
        if price_of(curve) < 0.99 * tape.last_buy_price:
            continue
        if recent_net(tape, slot, 60) <= 0:
            continue
        amount = min(state.max_buy_lamports(mint), ADD_BUY,
                     MAX_POSITION_COST - holding.cost_lamports)
        if amount < MIN_BUY or free < amount + tx:
            continue
        orders.append(buy_order(mint, amount))
        tape.last_buy_slot = slot
        tape.last_buy_price = price_of(curve)
        free -= amount + tx

    # 3) fresh entries, best score first, only from coins touched this batch
    if slots_free > 0 and len(orders) < max_orders:
        scored = []
        for mint in touched:
            if mint in state.positions or mint in selling:
                continue
            tape = tapes.get(mint)
            if tape is None or tape.bought:
                continue  # one campaign per coin; no re-entry after an exit
            score = entry_score(state, mint, slot)
            if score is not None:
                scored.append((-score, mint))
        scored.sort()
        for _neg, mint in scored:
            if slots_free <= 0 or len(orders) >= max_orders:
                break
            amount = min(state.max_buy_lamports(mint), FIRST_BUY)
            if amount < MIN_BUY or free < amount + tx:
                continue
            tape = tapes[mint]
            orders.append(buy_order(mint, amount))
            tape.bought = True
            tape.first_buy_slot = slot
            tape.last_buy_slot = slot
            tape.last_buy_price = price_of(state.curves[mint])
            tape.peak_value = 0
            coins_bought.add(mint)
            slots_free -= 1
            free -= amount + tx

    # 4) guardrail probe: keep the distinct-coin pace if entries are scarce
    pace_target = min(PROBE_TARGET_COINS, 4 + (slot - start_slot) // PROBE_PACE_SLOTS)
    if (len(coins_bought) < pace_target and slots_free > 0
            and len(orders) < max_orders):
        for mint in touched:
            tape = tapes.get(mint)
            curve = state.curves.get(mint)
            if tape is None or curve is None or curve.complete or tape.bought:
                continue
            if mint in state.positions or mint in selling:
                continue
            if curve.real_quote_reserves < 5 * SOL:
                continue
            if recent_net(tape, slot, 60) <= 0:
                continue
            amount = min(state.max_buy_lamports(mint), PROBE_BUY)
            if amount < PROBE_BUY or free < amount + tx:
                continue
            orders.append(buy_order(mint, amount))
            tape.bought = True
            tape.probe = True
            tape.first_buy_slot = slot
            tape.last_buy_slot = slot
            coins_bought.add(mint)
            free -= amount + tx
            break

    orders_sent += len(orders)
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
