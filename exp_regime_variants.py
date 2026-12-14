"""국면 규칙 변형 비교(lab-dev 결과 JSON 기준, 재학습 없음): 현행(비 < 0.7) vs + 분리 조건(두 요일군 중앙값 차이 > 2×(MAD_a+MAD_b)) vs 깐마늘 한정.
1~10일 최종 = gate, 국면이면 dow. 품목별 발동 비율과 MAPE(2022~2026 전체·2023~ 합산)."""
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import backtest as B

def flags_variant(d, weeks=3, thr=0.7, sep=None, min_n=3):
    n = len(d.dates); out = np.zeros(n, bool); dow = d.dates.dayofweek.to_numpy()
    for i in range(n):
        lo = d.dates.searchsorted(d.dates[i] - pd.Timedelta(days=7 * weeks), side="right")
        px, dw = d.price[lo:i + 1], dow[lo:i + 1]
        a = px[np.isin(dw, (1, 3, 5))]; b = px[np.isin(dw, (0, 2, 4))]
        if len(a) < min_n or len(b) < min_n:
            continue
        ma, mb = np.median(a), np.median(b)
        ok = min(ma, mb) / max(ma, mb) < thr
        if ok and sep is not None:
            mad = lambda x: np.median(np.abs(x - np.median(x)))
            ok = abs(ma - mb) > sep * (mad(a) + mad(b))
        out[i] = ok
    return out

variants = {"현행(비<0.7)": dict(), "비<0.7 + 분리 2×MAD": dict(sep=2.0), "비<0.7 + 분리 3×MAD": dict(sep=3.0), "비<0.7, 표본≥4": dict(min_n=4), "비<0.6": dict(thr=0.6)}
res = {v: {} for v in variants}
for k in B.ITEMS:
    it = json.loads((ROOT / "results" / f"item_{k}.json").read_text())
    d = B.prepare(k)
    T = np.array(it["target"], float); G = np.array(it["pred"]["ens_gate"], float); W = np.array(it["pred"]["dow"], float)
    oi = np.array(it["origin_idx"]); yrs = np.array([s[:4] for s in it["origins"]])
    mask = np.isfinite(T) & (T > 0); mask[:, 10:] = False
    for v, kw in variants.items():
        fl = flags_variant(d, **kw)[oi]
        P = G.copy(); P[fl, :10] = W[fl, :10]
        e = np.abs(P / T - 1)
        res[v][k] = {"share": round(100 * fl.mean(), 1), "mape_all": round(float(np.mean(e[mask])) * 100, 2), "mape_23_26": round(float(np.mean(e[mask & (yrs[:, None] >= "2023")])) * 100, 2)}
    # 기준: gate만
    e = np.abs(G / T - 1); res.setdefault("gate만", {})[k] = {"share": 0.0, "mape_all": round(float(np.mean(e[mask])) * 100, 2), "mape_23_26": round(float(np.mean(e[mask & (yrs[:, None] >= "2023")])) * 100, 2)}
items = list(B.ITEMS)
for v, per in res.items():
    print(f"{v:22s} macro_all {np.mean([per[k]['mape_all'] for k in items]):6.3f} macro_23_26 {np.mean([per[k]['mape_23_26'] for k in items]):6.3f} | " + "  ".join(f"{k}:{per[k]['share']}%/{per[k]['mape_all']}" for k in items))
