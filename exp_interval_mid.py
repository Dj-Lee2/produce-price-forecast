"""2·3순 예측구간 변형 비교 — 같은 점예측(최종 예측 ens_final)에 구간 방법만 바꿔 포함률·폭·interval score를 본다(재학습 없음).

배경(2026-10-17 재검토): 3순 포함률이 양파 74.5·깐마늘 75.9·무 76.4%로 목표 80%에 못 미친다. 절단·유한 창은 작은 원인(창 최대 잔차를
넘는 이탈 3%)이고, 2·3순은 정답 확정이 35~45일 늦고 같은 순을 공유하는 기준일 10개가 함께 이탈(군집)하는 구조가 주원인으로 추정됐다.
변형
  V0 현행 ACI(gamma 0.01, 창 12개월)      V1 고정 분위수(창 12개월)
  V2 ACI, 2·3순은 '같은 순 정답'마다 alpha를 한 번만 갱신(군집 이탈을 1회로 셈)   V3 gamma 0.02   V4 gamma 0.005
  V5 창 6개월   V6 창 24개월   V7 V2 + gamma 0.02
지표(2022~, 정답 있는 칸): h별 포함률(%), 상대폭(%), IS_0.2/가격(%). 합격(재검토 E4): 3순 포함률 모든 품목 ≥78% 이면서 상대폭 증가 ≤10%, IS 악화 없음.
사용: .venv/bin/python exp_interval_mid.py → results/exp_interval.json
"""
import json, math, sys
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import backtest as B


def intervals_v(c, P, coverage=0.8, window=12, gamma=0.01, method="aci", group_soon=False):
    d, tgt, tgt_end, sids = c["d"], c["tgt"], c["tgt_end"], c["sids"]
    L = np.full_like(P, np.nan); U = np.full_like(P, np.nan)
    lr = np.log(tgt / P)
    a_target = 1 - coverage
    dv = d.dates.values
    for j in range(len(B.H_ALL)):
        alpha = a_target
        q = 0
        order = np.argsort(tgt_end[:, j])  # 원본 intervals()와 같은 정렬(동점 순서까지 같게)
        known_sorted = order[~np.isnat(tgt_end[order, j])]
        pending = {}  # group_soon: 순 id → [miss...] (같은 순 정답은 확정일이 같아 한 묶음으로 처리)
        for m0, test in B._month_tests(c):
            cutoff = np.datetime64(m0 - pd.Timedelta(days=1))
            lo_day = np.datetime64(m0 - pd.DateOffset(months=window))
            known = (tgt_end[:, j] <= cutoff) & (dv >= lo_day)
            e = lr[known, j]; e = e[~np.isnan(e)]
            if len(e) < 30:
                continue
            for i in test:
                if method == "aci":
                    while q < len(known_sorted) and tgt_end[known_sorted[q], j] < dv[i]:
                        k = known_sorted[q]; q += 1
                        if np.isnan(L[k, j]) or np.isnan(tgt[k, j]):
                            continue
                        miss = 1.0 if (tgt[k, j] < L[k, j] or tgt[k, j] > U[k, j]) else 0.0
                        if group_soon and j >= 10:
                            gid = int(sids[k]) + (2 if j == 10 else 3)
                            pending.setdefault(gid, []).append(miss)
                        else:
                            alpha = float(np.clip(alpha + gamma * (a_target - miss), 0.002, 0.8))
                    if group_soon and j >= 10 and pending:
                        # 확정된 순 묶음을 한 번씩 반영(묶음 평균 이탈률)
                        for gid in sorted(pending):
                            ms = pending[gid]
                            alpha = float(np.clip(alpha + gamma * (a_target - float(np.mean(ms))), 0.002, 0.8))
                        pending = {}
                    a = alpha
                else:
                    a = a_target
                ql, qh = np.quantile(e, [a / 2, 1 - a / 2])
                L[i, j] = P[i, j] * math.exp(ql); U[i, j] = P[i, j] * math.exp(qh)
    return L, U


def score(c, P, L, U, ev):
    T = c["tgt"][ev]; Pe, Le, Ue = P[ev], L[ev], U[ev]
    out = []
    for j in range(12):
        ok = ~np.isnan(T[:, j]) & ~np.isnan(Le[:, j])
        t, p, lo, hi = T[ok, j], Pe[ok, j], Le[ok, j], Ue[ok, j]
        hit = (t >= lo) & (t <= hi)
        IS = (hi - lo) + 10 * (lo - t) * (t < lo) + 10 * (t - hi) * (t > hi)
        out.append({"cov": round(float(hit.mean() * 100), 2), "width": round(float(np.mean((hi - lo) / p) * 100), 2), "is": round(float(np.mean(IS / t) * 100), 2), "n": int(ok.sum())})
    return out


VARIANTS = {
    "V0 ACI g0.01 w12(현행)": dict(method="aci", gamma=0.01, window=12),
    "V1 고정 분위수 w12": dict(method="fixed", window=12),
    "V2 ACI 순묶음 갱신": dict(method="aci", gamma=0.01, window=12, group_soon=True),
    "V3 ACI g0.02": dict(method="aci", gamma=0.02, window=12),
    "V4 ACI g0.005": dict(method="aci", gamma=0.005, window=12),
    "V5 ACI w6": dict(method="aci", gamma=0.01, window=6),
    "V6 ACI w24": dict(method="aci", gamma=0.01, window=24),
    "V7 ACI 순묶음 g0.02": dict(method="aci", gamma=0.02, window=12, group_soon=True),
}
report = {"variants": {}, "pass_rule": "3순 포함률 모든 품목 ≥78%, 상대폭 증가 ≤10%(현행 대비), IS 악화 없음(현행 대비 품목 평균)"}
for key in B.ITEMS:
    r = B.finish(key, write=False, intervals_for=[])
    c = {k_: r[k_] for k_ in ("d", "tgt", "tgt_end", "sids", "origins", "months", "key", "f", "tgt_date")}
    P = r["preds"]["ens_final"]; ev = r["eval"]
    # 현행 구간이 원본 intervals()와 같은지(V0 = 원본) 확인
    L0, U0 = B.intervals(c, P, method="aci", coverage=0.8, window=12, gamma=0.01)
    for name, kw in VARIANTS.items():
        L, U = intervals_v(c, P, **kw)
        if name.startswith("V0"):
            assert np.allclose(np.nan_to_num(L), np.nan_to_num(L0)) and np.allclose(np.nan_to_num(U), np.nan_to_num(U0)), "V0 != 원본 intervals"
        report["variants"].setdefault(name, {})[key] = score(c, P, L, U, ev)
    print(key, "done", flush=True)

items = list(B.ITEMS)
base = report["variants"]["V0 ACI g0.01 w12(현행)"]
summary = {}
for name, per in report["variants"].items():
    row = {}
    for j, lab in ((10, "h11"), (11, "h12")):
        row[lab] = {k: per[k][j] for k in items}
    row["h1_10_cov_macro"] = round(float(np.mean([np.mean([per[k][j]["cov"] for j in range(10)]) for k in items])), 2)
    row["h12_cov_min"] = round(min(per[k][11]["cov"] for k in items), 2)
    row["h11_12_cov_macro"] = round(float(np.mean([per[k][j]["cov"] for k in items for j in (10, 11)])), 2)
    row["h11_12_width_macro"] = round(float(np.mean([per[k][j]["width"] for k in items for j in (10, 11)])), 2)
    row["h11_12_is_macro"] = round(float(np.mean([per[k][j]["is"] for k in items for j in (10, 11)])), 2)
    bw = float(np.mean([base[k][j]["width"] for k in items for j in (10, 11)])); bi = float(np.mean([base[k][j]["is"] for k in items for j in (10, 11)]))
    row["width_change_pct"] = round((row["h11_12_width_macro"] / bw - 1) * 100, 1)
    row["is_change_pct"] = round((row["h11_12_is_macro"] / bi - 1) * 100, 1)
    row["pass_E4"] = bool(row["h12_cov_min"] >= 78 and row["width_change_pct"] <= 10 and row["h11_12_is_macro"] <= bi + 1e-9)
    summary[name] = row
report["summary"] = summary
(ROOT / "results" / "exp_interval.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
print(f"{'변형':26s} {'1~10일 포함':>10s} {'2·3순 포함':>9s} {'3순 최저':>8s} {'폭':>6s} {'폭변화':>6s} {'IS':>6s} {'IS변화':>6s} 합격  3순 품목별 포함률")
for name, row in summary.items():
    print(f"{name:26s} {row['h1_10_cov_macro']:10.2f} {row['h11_12_cov_macro']:9.2f} {row['h12_cov_min']:8.2f} {row['h11_12_width_macro']:6.2f} {row['width_change_pct']:+6.1f} {row['h11_12_is_macro']:6.2f} {row['is_change_pct']:+6.1f} {'O' if row['pass_E4'] else 'X'}   "
          + str({k: row['h12'][k]['cov'] for k in items}))
print("EXP_INTERVAL_DONE")
