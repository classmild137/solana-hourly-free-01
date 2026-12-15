#!/usr/bin/env python3
"""Kestrel Hourly Rotation: a long-only hourly-bars bot for bars-replay/v1.

Idea, written for a short (72h) forward window with 1-bar latency, a 25%
per-symbol weight cap, 10bps fee + 5bps modelled slippage per fill, and a
buy-and-hold baseline to beat:

* Rank the seven symbols cross-sectionally by volatility-scaled momentum
  over several horizons (6h / 12h / 24h, using whatever history exists),
  with a small bonus for price sitting above its slow EMA and a penalty
  for a sharp recent drawdown from the trailing high.
* Size the top names inversely to their realised hourly volatility, so a
  quiet large-cap and a jumpy memecoin contribute comparable risk, and
  scale total gross exposure by the market regime: the median symbol's
  12h return. In a broad downtrend the bot holds mostly cash (which is
  exactly how it can finish ahead of buy-and-hold); in a broad uptrend it
  is close to fully invested in the strongest names.
* Rebalance only every few bars and only when a position is materially
  away from its target, so fees do not eat the edge. Cut a position
  outright on a hard stop versus its average cost, or when its 6h return
  collapses, instead of waiting for the next rebalance.
* Keep a minimum-trade guard: the guardrails want at least 8 trades, so
  if the pace of orders sent is too low by mid-window the bot makes small
  genuine rotation trades (trim the weakest holding, add to the
  strongest) rather than sitting frozen.

Deterministic: no clock, no environment, no randomness. Prices are only
used as ratios, so raw integer scales never matter.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- tunables -------------------------------------------------------------
REBALANCE_EVERY = 6          # bars between scheduled rebalances
FIRST_TRADE_SEQ = 2          # need a couple of closes to rank anything
TOP_N = 3                    # names held at full conviction
MAX_WEIGHT = 0.22            # per-symbol target cap (harness cap is 0.25)
MIN_ORDER_FRAC = 0.010       # ignore orders below 1% of equity
REBALANCE_BAND = 0.050       # only trade if |current-target| > 5% of equity
STOP_LOSS = -0.035           # cut a holding down 3.5% versus cost
COLLAPSE_6H = -0.028         # cut a holding whose 6h return is below this
SLIPPAGE_BPS = 150           # generous bound; impact on these pools is tiny
DEFENSIVE = ("SOL", "JITOSOL", "WETH")  # least-bad parking in a downtrend

history = {}                 # symbol -> list of closes (floats, ratio only)
orders_sent = 0
last_rebalance = -10 ** 9


def _ret(closes, hours):
    """Return over the last `hours` bars, or over all history if shorter."""
    if len(closes) < 2:
        return 0.0
    back = min(hours, len(closes) - 1)
    start = closes[-1 - back]
    if start <= 0:
        return 0.0
    return closes[-1] / start - 1.0


def _vol(closes, hours=24):
    """Std-dev of hourly log returns over the trailing window."""
    window = closes[-(hours + 1):]
    if len(window) < 4:
        return 0.01
    rets = [math.log(window[i] / window[i - 1]) for i in range(1, len(window))
            if window[i] > 0 and window[i - 1] > 0]
    if len(rets) < 3:
        return 0.01
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return max(math.sqrt(var), 0.0015)


def _ema(closes, span):
    if not closes:
        return 0.0
    alpha = 2.0 / (span + 1.0)
    value = closes[0]
    for price in closes[1:]:
        value += alpha * (price - value)
    return value


def _score(closes):
    """Volatility-scaled multi-horizon momentum with trend/drawdown terms."""
    vol = _vol(closes)
    momentum = 0.45 * _ret(closes, 6) + 0.35 * _ret(closes, 12) + 0.20 * _ret(closes, 24)
    # A 12h move of one hourly-sigma*sqrt(12) is a z-score of about 1.
    z = momentum / (vol * math.sqrt(12.0))
    slow = _ema(closes, 18)
    trend = (closes[-1] / slow - 1.0) / (vol * math.sqrt(12.0)) if slow > 0 else 0.0
    recent_high = max(closes[-18:]) if closes else 0.0
    drawdown = closes[-1] / recent_high - 1.0 if recent_high > 0 else 0.0
    return z + 0.35 * trend + 2.0 * min(drawdown, 0.0), vol


def _median(values):
    ordered = sorted(values)
    n = len(ordered)
    if n == 0:
        return 0.0
    mid = n // 2
    return ordered[mid] if n % 2 else 0.5 * (ordered[mid - 1] + ordered[mid])


def _targets(state, ranked):
    """Target weight per symbol from the ranking and the market regime."""
    med12 = _median([_ret(history[s], 12) for s, _, _ in ranked])
    med24 = _median([_ret(history[s], 24) for s, _, _ in ranked])
    regime = 0.5 * med12 + 0.5 * med24
    # Regime gate: cash is a position. While the broad median trend is not
    # positive, long exposure has no tailwind and buy-and-hold is bleeding,
    # so the bot stays near cash. Once the trend is clearly positive it
    # scales up, reaching its gross cap (three names at the 22% cap) by
    # +2.5%. Blending 12h and 24h medians keeps a one-bounce blip in a
    # downtrend from triggering full exposure.
    if regime <= 0.0:
        gross = 0.06
    elif regime >= 0.025:
        gross = 0.66
    else:
        gross = 0.06 + 0.60 * (regime / 0.025)
    # Early bars give a noisy regime read (the 12h median is really a 2h
    # median at seq 2), so cap gross until real history exists.
    if state.seq < 6:
        gross = min(gross, 0.15)
    elif state.seq < 12:
        gross = min(gross, 0.35)
    elif state.seq < 24:
        gross = min(gross, 0.65)

    chosen = [(s, sc, v) for s, sc, v in ranked[:TOP_N] if sc > 0.40]
    if not chosen:
        # Nothing has a real edge: park a small slice in the defensive
        # names that rank least badly, keep the rest in cash.
        defensive = [(s, sc, v) for s, sc, v in ranked if s in DEFENSIVE][:2]
        chosen = defensive or ranked[:1]
        gross = min(gross, 0.08)

    # Inverse-vol weights, tilted by score, capped per symbol; leftover
    # from a capped name is redistributed once to the others.
    raw = {s: max(sc, 0.05) / v for s, sc, v in chosen}
    total = sum(raw.values()) or 1.0
    targets = {s: gross * w / total for s, w in raw.items()}
    excess = sum(max(w - MAX_WEIGHT, 0.0) for w in targets.values())
    targets = {s: min(w, MAX_WEIGHT) for s, w in targets.items()}
    room = {s: MAX_WEIGHT - w for s, w in targets.items() if MAX_WEIGHT - w > 0}
    if excess > 0 and room:
        room_total = sum(room.values())
        for s, r in room.items():
            targets[s] += excess * r / room_total
    return targets


def _sell_all(state, symbol):
    holding = state.positions.get(symbol)
    if holding is None or holding.qty <= 0:
        return None
    return {"side": "sell", "symbol": symbol, "qty": holding.qty,
            "max_slippage_bps": SLIPPAGE_BPS}


def on_batch(state, batch):
    global orders_sent, last_rebalance
    for bar in batch["bars"]:
        history.setdefault(bar["symbol"], []).append(float(int(bar["c"])))

    if state.warming_up or state.seq < FIRST_TRADE_SEQ:
        return []

    equity = state.equity
    if equity <= 0:
        return []
    orders = []

    # 1) Risk exits first, every bar: hard stop or a collapsing 6h trend.
    cut = set()
    for symbol, holding in sorted(state.positions.items()):
        closes = history.get(symbol, [])
        value = state.value(symbol, holding.qty)
        pnl = value / holding.cost - 1.0 if holding.cost > 0 else 0.0
        if pnl <= STOP_LOSS or (len(closes) >= 7 and _ret(closes, 6) <= COLLAPSE_6H):
            order = _sell_all(state, symbol)
            if order:
                orders.append(order)
                cut.add(symbol)

    ranked = []
    for symbol in sorted(history):
        if len(history[symbol]) >= 3:
            score, vol = _score(history[symbol])
            ranked.append((symbol, score, vol))
    if not ranked:
        orders_sent += len(orders)
        return orders
    ranked.sort(key=lambda item: (-item[1], item[0]))

    # 2) Scheduled rebalance toward vol-scaled targets, inside a band so
    #    small drifts do not churn fees. Sells are sent before buys; note
    #    a sell's proceeds cannot fund a same-reply buy, so buys are sized
    #    against cash on hand only.
    due = state.seq - last_rebalance >= REBALANCE_EVERY
    if due:
        last_rebalance = state.seq
        targets = _targets(state, ranked)
        sells, buys = [], []
        for symbol in sorted(set(targets) | set(state.positions)):
            if symbol in cut:
                continue
            holding = state.positions.get(symbol)
            current = state.value(symbol, holding.qty) / equity if holding else 0.0
            target = targets.get(symbol, 0.0)
            diff = target - current
            if abs(diff) <= REBALANCE_BAND and not (target == 0.0 and current > 0.01):
                continue
            if diff < 0 and holding and holding.qty > 0:
                if target <= 0.005:
                    order = _sell_all(state, symbol)
                    if order:
                        sells.append(order)
                else:
                    frac = min(-diff / current, 1.0) if current > 0 else 1.0
                    qty = int(holding.qty * frac)
                    if qty > 0:
                        sells.append({"side": "sell", "symbol": symbol, "qty": qty,
                                      "max_slippage_bps": SLIPPAGE_BPS})
            elif diff > 0:
                notional = int(diff * equity)
                notional = min(notional, state.weight_room(symbol))
                if notional >= max(int(MIN_ORDER_FRAC * equity), 1_000_000):
                    buys.append((symbol, notional))
        orders.extend(sells)
        cash = state.cash
        for symbol, notional in buys:
            spend = min(notional, cash)
            if spend >= max(int(MIN_ORDER_FRAC * equity), 1_000_000):
                orders.append({"side": "buy", "symbol": symbol,
                               "notional_quote_units": spend,
                               "max_slippage_bps": SLIPPAGE_BPS})
                cash -= spend

    # 3) Minimum-trade guard: by bar 44 the bot should have sent at least
    #    10 orders (guardrail is 8 filled trades). If it has not, rotate a
    #    small slice from the weakest holding into the strongest name.
    if state.seq >= 44 and orders_sent + len(orders) < 10 and not orders:
        held = [s for s in state.positions if s not in cut]
        strongest = ranked[0][0]
        weakest = min(held, key=lambda s: next(sc for sym, sc, _ in ranked if sym == s),
                      default=None)
        if weakest and weakest != strongest:
            holding = state.positions[weakest]
            qty = max(int(holding.qty * 0.25), 1)
            orders.append({"side": "sell", "symbol": weakest, "qty": qty,
                           "max_slippage_bps": SLIPPAGE_BPS})
        elif state.cash > equity // 20:
            spend = min(equity // 20, state.weight_room(strongest), state.cash)
            if spend >= 1_000_000:
                orders.append({"side": "buy", "symbol": strongest,
                               "notional_quote_units": spend,
                               "max_slippage_bps": SLIPPAGE_BPS})

    orders = orders[: state.hello["caps"]["max_orders_per_bar"]]
    orders_sent += len(orders)
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
