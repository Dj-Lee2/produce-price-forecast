"""두 결과 폴더(results)의 모델별·품목별 MAPE 차이 — 특징 위생(D2·D3)+휴장일 달력 적용(lab-dev) vs 현행(lab).
사용: python compare_mape.py <A results> <B results>  (B − A 를 %p로)
"""
import json, sys
from pathlib import Path
import numpy as np
A, Bp = Path(sys.argv[1]), Path(sys.argv[2])
meta = json.loads((A / "meta.json").read_text()); items = [x["key"] for x in meta["items"]]; models = [x["id"] for x in meta["models"]]
def load(p):
    D = {}
    for k in items:
        it = json.loads((p / f"item_{k}.json").read_text())
        T = np.array(it["target"], float); P = {m: np.array(it["pred"][m], float) for m in models}
        mask = np.isfinite(T) & (T > 0) & np.logical_and.reduce([np.isfinite(P[m]) for m in models])
        L = {m: np.array(it["lo"][m], float) for m in ("ens_final",)}; U = {m: np.array(it["hi"][m], float) for m in ("ens_final",)}
        D[k] = (T, P, mask, L, U, it["origins"])
    return D
DA, DB = load(A), load(Bp)
def mape(D, k, m, cols):
    T, P, mask = D[k][0], D[k][1], D[k][2]
    ok = mask.copy(); ok[:, [c for c in range(12) if c not in cols]] = False
    return float(np.mean(np.abs(P[m][ok] / T[ok] - 1)) * 100)
def cov(D, k, cols):
    T, _, mask, L, U, _ = D[k]
    ok = mask.copy(); ok[:, [c for c in range(12) if c not in cols]] = False; ok &= np.isfinite(L["ens_final"])
    return float(np.mean((T[ok] >= L["ens_final"][ok]) & (T[ok] <= U["ens_final"][ok])) * 100)
S, M = list(range(10)), [10, 11]
same_origins = all(DA[k][5] == DB[k][5] for k in items)
print("origins same:", same_origins, {k: (len(DA[k][5]), len(DB[k][5])) for k in items})
print(f"{'model':12s} {'A 1~10':>7s} {'B 1~10':>7s} {'Δ':>6s} | {'A 2·3순':>7s} {'B 2·3순':>7s} {'Δ':>6s} | 품목별 Δ(1~10일) / Δ(2·3순)")
for m in models:
    a_s = np.mean([mape(DA, k, m, S) for k in items]); b_s = np.mean([mape(DB, k, m, S) for k in items])
    a_m = np.mean([mape(DA, k, m, M) for k in items]); b_m = np.mean([mape(DB, k, m, M) for k in items])
    ds = {k: round(mape(DB, k, m, S) - mape(DA, k, m, S), 2) for k in items}; dm = {k: round(mape(DB, k, m, M) - mape(DA, k, m, M), 2) for k in items}
    flag = "" if abs(b_s - a_s) < 1e-9 and abs(b_m - a_m) < 1e-9 else " *"
    print(f"{m:12s} {a_s:7.3f} {b_s:7.3f} {b_s-a_s:+6.3f} | {a_m:7.3f} {b_m:7.3f} {b_m-a_m:+6.3f} | {ds} / {dm}{flag}")
print("ens_final coverage 1~10일 A/B:", round(np.mean([cov(DA, k, S) for k in items]), 2), round(np.mean([cov(DB, k, S) for k in items]), 2),
      "| 2·3순 A/B:", round(np.mean([cov(DA, k, M) for k in items]), 2), round(np.mean([cov(DB, k, M) for k in items]), 2))
