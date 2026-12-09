"""P1-P2 method backtest (taught interactively by the user).

SHORT setup (LONG is the exact mirror):
  P1  green candle with body (close - open) >= 1.5 x ATR(14)   [ATR measured on the candles BEFORE P1]
  P2  the next candle, red, closing below P1's close
  After P2 closes: SELL LIMIT at P1 close, valid for the next 5 candles, otherwise cancelled.
  Stop loss   = P1 high (top of P1's upper wick)          -> 1R = P1 high - P1 close
  Take profit = entry - RR x 1R   (RR tested: 2, 3, 4, 5)
LONG mirror: P1 red with body >= 1.5 x ATR, P2 green closing above P1 close, BUY LIMIT at P1 close,
  stop at P1 low, TP above.

Fill and exit rules (conservative):
  * the limit fills when a candle trades through P1 close; a candle that opens beyond the stop is skipped
  * on the fill candle only the stop is checked (the order of high/low inside one candle is unknown)
  * later candles: if stop and target are both touched in one candle, the stop counts
  * costs: that candle's real spread (MT5 <SPREAD>) + 0.05 USD slippage on stop exits; swap not modelled
  * one position at a time
  * setups whose 1R is smaller than MIN_R_ATR x ATR are skipped (a P1 that closes at its high has no room
    for a stop; reported separately)

Usage: python backtest/p1p2_bt.py --csv XAUUSD_H1.csv [--rule 4h]
"""
import argparse
import os

import numpy as np
import pandas as pd

import gold_bt as gb

BODY_ATR = 1.5
VALID_BARS = 5
MIN_R_ATR = 0.2
RRS = (2.0, 3.0, 4.0, 5.0)
STOP_SLIP = 0.05


def find_setups(x, min_r_atr=MIN_R_ATR):
    o, h, l, c, atr = x["o"], x["h"], x["l"], x["c"], x["atr"]
    out, skipped = [], 0
    for i in range(15, len(c) - 2):
        a = atr[i - 1]                     # ATR before P1
        if not np.isfinite(a) or a <= 0:
            continue
        body = c[i] - o[i]
        j = i + 1                          # P2
        if body >= BODY_ATR * a and c[j] < o[j] and c[j] < c[i]:
            side, entry, stop = -1, c[i], h[i]
        elif -body >= BODY_ATR * a and c[j] > o[j] and c[j] > c[i]:
            side, entry, stop = 1, c[i], l[i]
        else:
            continue
        R = abs(stop - entry)
        if R < min_r_atr * a:
            skipped += 1
            continue
        out.append({"p1": i, "p2": j, "side": side, "entry": entry, "stop": stop, "R": R, "atr": a})
    return out, skipped


def run(x, setups, rr):
    o, h, l, c, t, spr = x["o"], x["h"], x["l"], x["c"], x["t"], x["spread"]
    n = len(c)
    trades, free, cancelled = [], 0, 0
    for s in setups:
        if s["p2"] < free:
            continue
        side, entry, stop, R = s["side"], s["entry"], s["stop"], s["R"]
        tp = entry + side * rr * R          # short (side -1): below entry, long: above
        fill = None
        for k in range(s["p2"] + 1, min(n, s["p2"] + 1 + VALID_BARS)):
            if side == -1:
                if o[k] >= stop:
                    break
                if h[k] >= entry:
                    fill = k
                    break
            else:
                if o[k] <= stop:
                    break
                if l[k] <= entry:
                    fill = k
                    break
        if fill is None:
            cancelled += 1
            continue
        # fill candle: stop only
        exit_k, px, reason = None, None, None
        if (side == -1 and h[fill] >= stop) or (side == 1 and l[fill] <= stop):
            exit_k, px, reason = fill, stop, "stop"
        else:
            for k in range(fill + 1, n):
                if side == -1:
                    if o[k] >= stop: exit_k, px, reason = k, o[k], "stop"; break
                    if h[k] >= stop: exit_k, px, reason = k, stop, "stop"; break
                    if o[k] <= tp: exit_k, px, reason = k, o[k], "tp"; break
                    if l[k] <= tp: exit_k, px, reason = k, tp, "tp"; break
                else:
                    if o[k] <= stop: exit_k, px, reason = k, o[k], "stop"; break
                    if l[k] <= stop: exit_k, px, reason = k, stop, "stop"; break
                    if o[k] >= tp: exit_k, px, reason = k, o[k], "tp"; break
                    if h[k] >= tp: exit_k, px, reason = k, tp, "tp"; break
        if exit_k is None:
            exit_k, px, reason = n - 1, c[n - 1], "open"
        cost = spr[fill] + (STOP_SLIP if reason == "stop" else 0.0)
        trades.append({"p1_time": t[s["p1"]], "entry_time": t[fill], "exit_time": t[exit_k], "side": "LONG" if side == 1 else "SHORT",
                       "entry": entry, "stop": stop, "tp": tp, "exit": px, "R_usd": R, "rr": rr,
                       "net_R": (side * (px - entry) - cost) / R, "reason": reason, "bars": exit_k - fill + 1})
        free = exit_k + 1
    return pd.DataFrame(trades), cancelled


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True)
    ap.add_argument("--rule", default=None, help="resample, e.g. 4h")
    ap.add_argument("--out", default="backtest/results")
    a = ap.parse_args()
    df = gb.load(a.csv, a.rule)
    x = gb.context(df)
    setups, skipped = find_setups(x)
    print(f"{len(df)} candles {df.index[0]} .. {df.index[-1]}")
    print(f"setups: {len(setups)} (short {sum(s['side'] == -1 for s in setups)}, long {sum(s['side'] == 1 for s in setups)}), "
          f"skipped because 1R < {MIN_R_ATR} ATR: {skipped}")
    cut = df.index[int(len(df) * 0.6)]
    rows, all_t = [], []
    for rr in RRS:
        T, cancelled = run(x, setups, rr)
        for side in ("ALL", "SHORT", "LONG"):
            g = T if side == "ALL" else T[T.side == side]
            if not len(g):
                continue
            s = gb.stats(g.rename(columns={"R_usd": "R_usd"}))
            o = gb.stats(g[g.entry_time > cut])
            yr = g.groupby(g.entry_time.dt.year).net_R.sum()
            rows.append({"rr": f"1:{rr:g}", "side": side, "trades": s["trades"], "cancelled": cancelled if side == "ALL" else "",
                         "win_pct": s["win_pct"], "breakeven_win_pct": 100 / (1 + rr), "avg_r": s["avg_r"], "pf": s["pf"],
                         "total_r": s["total_r"], "max_dd_r": s["max_dd_r"], "lose_streak": s["lose_streak"],
                         "oos_pf": o["pf"] if o else np.nan, "years_positive": f"{int((yr > 0).sum())}/{len(yr)}",
                         "avg_risk_usd": g.R_usd.mean()})
        all_t.append(T)
    res = pd.DataFrame(rows)
    tag = "h1" if not a.rule else a.rule
    os.makedirs(a.out, exist_ok=True)
    res.to_csv(os.path.join(a.out, f"p1p2_summary_{tag}.csv"), index=False)
    pd.concat(all_t).to_csv(os.path.join(a.out, f"p1p2_trades_{tag}.csv"), index=False)
    pd.set_option("display.width", 240)
    print(f"OOS (last 40%) from {cut}")
    print(res.round(2).to_string(index=False))


if __name__ == "__main__":
    main()
