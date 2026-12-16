"""Polar Night SOL hourly bot.

Cross-sectional momentum rotation on hourly bars: every 6 bars rank the
universe by risk-adjusted momentum (24h return over realised vol, with a
12h trend filter), hold the top names that clear a positive hurdle, size
by inverse vol, cap total exposure, and step aside to cash when nothing
trends. Deterministic, stdlib only, no clock or network.
"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

HISTORY = {}
REBALANCE_EVERY = 6
MAX_NAMES = 3
EXPOSURE = 0.75
HURDLE = 0.002
MIN_TRADE = 25_000_000


def momentum_score(series):
    if len(series) < 25:
        return None
    ret24 = series[-1] / series[-25] - 1.0
    ret12 = series[-1] / series[-13] - 1.0
    if ret12 <= 0:
        return None
    rets = [math.log(series[i] / series[i - 1]) for i in range(len(series) - 24, len(series))]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    vol = math.sqrt(var) * math.sqrt(24)
    if vol <= 0:
        return None
    return (ret24 / vol, vol)


def on_batch(state, batch):
    for bar in batch.get("bars", []):
        symbol = bar.get("symbol")
        close = bar.get("c")
        if symbol and close:
            HISTORY.setdefault(symbol, []).append(float(close))
            if len(HISTORY[symbol]) > 96:
                HISTORY[symbol] = HISTORY[symbol][-96:]
    if state.warming_up or state.seq % REBALANCE_EVERY != 0:
        return []
    scored = []
    for symbol in list(HISTORY):
        result = momentum_score(HISTORY[symbol])
        if result and result[0] > HURDLE:
            scored.append((result[0], result[1], symbol))
    scored.sort(reverse=True)
    picks = scored[:MAX_NAMES]
    target = {}
    if picks:
        inv = [1.0 / max(vol, 0.01) for _, vol, _ in picks]
        total_inv = sum(inv)
        for (_, _, symbol), weight in zip(picks, inv):
            target[symbol] = int(state.equity * EXPOSURE * weight / total_inv)
    orders = []
    for symbol, held in list(state.positions.items()):
        value = state.value(symbol, held.qty)
        want = target.get(symbol, 0)
        if value - want > max(MIN_TRADE, value // 4) and held.qty > 0:
            sell_qty = held.qty if want == 0 else int(held.qty * (value - want) / value)
            if sell_qty > 0:
                orders.append({"side": "sell", "symbol": symbol, "qty": sell_qty,
                               "max_slippage_bps": 150})
    cash = state.cash
    for symbol, want in target.items():
        held = state.positions.get(symbol)
        value = state.value(symbol, held.qty) if held else 0
        need = want - value
        room = state.weight_room(symbol)
        buy = min(need, room, int(cash * 0.98))
        if buy > MIN_TRADE:
            orders.append({"side": "buy", "symbol": symbol,
                           "notional_quote_units": buy,
                           "max_slippage_bps": 150})
            cash -= buy
    return orders[:16]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
