"""친환경 농산물 소매가격(KAMIS, 주 1회 조사) 1~4주 뒤 예측과 과거 검증.

자료: cache/eco/<품목>_<등급>.json  {"YYYY-MM-DD": 원, ...}  (등급 07 유기농 · 08 무농약, 전국 평균 행)
      cache/eco/_units.json            {"<품목>_<등급>": "100g", ...}
      일반 도매가: backtest.prepare(<품목>) (농넷 전국도매 일별 원/kg)
결과: results/eco.json  (화면용: 계열·최근 예측·예측구간·모델별 성적)

예측 기간 h = 1~4 '조사 회차' 뒤(대개 1~4주 뒤). 기준가격 = 기준일 조사값.
기준일은 그 전 조사와 간격이 21일 이하인 조사일만(긴 공백 직후는 제외), 정답은 기준일 + 7h일 ±4일 안의 조사값.
모델(각 기준일에 그날까지의 자료만 사용):
  last      직전 조사값 그대로
  median4   최근 4회 조사값 중앙값(기준선)
  seasonal  최근 3년 같은 시기(±10일)의 h주 변화율 중앙값을 곱함
  ets       최근 104회 로그 가격 감쇠 추세 지수평활
  ridge     최근 친환경 가격 변화(1·2·4회)와 일반 도매가 변화(1·2·4주)·두 가격 차이로 h주 변화율을 맞추는 Ridge(분기마다 재학습)
  ens       seasonal·ets·ridge·median4의 중앙값(최종 예측)
예측구간(80%): 최종 예측의 지난 104회 기준일 로그 오차 분위(그 기준일 전까지 정답이 확정된 것만), 분위 수준은 적응형(ACI)으로 보정.
"""
from __future__ import annotations

import json
import sys
import time
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

ROOT = Path(__file__).resolve().parent
ECO = ROOT / "cache" / "eco"
OUT = ROOT / "results"
H = [1, 2, 3, 4]
RANKS = {"07": "유기농", "08": "무농약"}
EVAL_START = pd.Timestamp("2023-01-01")
TOL = 4
# 친환경 품목 → (화면 이름, 친환경 조사 품종, 비교할 일반 도매 품목 키)
ECO_ITEMS = {
    "cabbage": ("배추", "배추", "cabbage"), "radish": ("무", "무", "radish"), "onion": ("양파", "양파", "onion"),
    "garlic": ("깐마늘", "깐마늘(국산)", "garlic"), "greenonion": ("대파", "대파", "greenonion"),
    "cabbage_head": ("양배추", "양배추", "cabbage_head"), "carrot": ("당근", "당근", "carrot"),
    "potato": ("감자", "감자 수미", "potato"), "cucumber": ("오이", "오이 다다기", "cucumber"),
    "zucchini": ("애호박", "애호박", "zucchini"), "tomato": ("토마토", "토마토", "tomato"),
    "chili_green": ("풋고추", "풋고추(녹광 등)", "chili_green"), "lettuce": ("상추", "적상추", "lettuce"),
    "spinach": ("시금치", "시금치", "spinach"), "perilla": ("깻잎", "깻잎", "perilla"), "chive": ("부추", "부추", "chive"),
    "sweetpotato": ("고구마", "밤고구마", "sweetpotato"), "shiitake": ("표고버섯", "표고버섯", "shiitake"),
    "cherrytomato": ("방울토마토", "방울토마토", "cherrytomato"),
    "oyster_mushroom": ("느타리버섯", "느타리버섯", "oyster_mushroom"),
    "broccoli": ("브로콜리", "브로콜리", "broccoli"), "iceberg": ("양상추", "양상추", "iceberg"),
    "king_oyster": ("새송이버섯", "새송이버섯", "king_oyster"), "enoki": ("팽이버섯", "팽이버섯", "enoki"),
    "beansprout": ("콩나물", "콩나물", "beansprout"),
}
MODELS = [
    ("last", "단순 예측(직전 조사값)", "직전 조사값이 그대로 간다고 본다."),
    ("median4", "기준선(최근 4회 중앙값)", "최근 4회 조사값의 중앙값을 그대로 쓴다."),
    ("seasonal", "계절 단순 예측", "최근 3년 같은 시기(±10일)에 h주 동안 가격이 움직인 비율의 중앙값을 곱한다."),
    ("ets", "지수평활(ETS)", "최근 104회 조사의 로그 가격에 감쇠 추세 지수평활을 맞춰 이어 그린다."),
    ("ridge", "릿지 회귀(+일반 도매가)", "최근 친환경 가격 변화와 같은 품목 일반 도매가의 1·2·4주 변화, 두 가격의 평소 대비 차이로 h주 변화율을 맞춘다. 분기마다 다시 학습."),
    ("ens", "최종 예측(중앙값 조합)", "계절 단순 예측·ETS·릿지 회귀·기준선의 중앙값."),
]
MIN_RIDGE_TRAIN = 60
ALPHA, GAMMA = 0.2, 0.02  # 예측구간 80%, ACI 보정 속도


def load_eco(key: str, rank: str) -> pd.Series:
    f = ECO / f"{key}_{rank}.json"
    if not f.exists():
        return pd.Series(dtype=float)
    d = json.loads(f.read_text())
    s = pd.Series({pd.Timestamp(k): float(v) for k, v in d.items() if v and v > 0}).sort_index()
    return s[~s.index.duplicated()]


def wholesale_daily(key: str) -> pd.Series:
    import backtest as B

    d = B.prepare(key)
    return pd.Series(d.price, index=d.dates)


def wh_at(w: pd.Series, day: pd.Timestamp, days: int = 7) -> float:
    """day까지 days일(달력) 동안의 일반 도매가 평균(그날 포함, 없으면 nan)."""
    x = w[(w.index > day - pd.Timedelta(days=days)) & (w.index <= day)]
    return float(x.mean()) if len(x) else np.nan


def targets(s: pd.Series) -> np.ndarray:
    """기준일 i의 h회 뒤 정답: 날짜가 기준일 + 7h ± TOL일인 조사값(없으면 nan)."""
    idx, v = s.index, s.to_numpy(float)
    T = np.full((len(s), len(H)), np.nan)
    TD = np.full((len(s), len(H)), np.datetime64("NaT"), dtype="datetime64[ns]")
    for i in range(len(s)):
        for j, h in enumerate(H):
            want = idx[i] + pd.Timedelta(days=7 * h)
            k = idx.searchsorted(want)
            best = None
            for kk in (k - 1, k):
                if i < kk < len(s) and abs((idx[kk] - want).days) <= TOL:
                    if best is None or abs((idx[kk] - want).days) < abs((idx[best] - want).days):
                        best = kk
            if best is not None:
                T[i, j] = v[best]
                TD[i, j] = idx[best].to_datetime64()
    return T, TD


def m_seasonal(s, i):
    idx, v = s.index, s.to_numpy(float)
    out = []
    for h in H:
        rs = []
        for yb in (1, 2, 3):
            day = idx[i] - pd.DateOffset(years=yb)
            k = idx.searchsorted(day)
            for kk in (k - 1, k):
                if 0 <= kk < i and abs((idx[kk] - day).days) <= 10:
                    want = idx[kk] + pd.Timedelta(days=7 * h)
                    m = idx.searchsorted(want)
                    for mm in (m - 1, m):
                        if kk < mm <= i and abs((idx[mm] - want).days) <= TOL and idx[mm] <= idx[i]:
                            rs.append(np.log(v[mm] / v[kk]))
                            break
                    break
        out.append(v[i] * np.exp(np.median(rs)) if rs else np.nan)
    return out


def m_ets(s, i):
    from statsmodels.tsa.holtwinters import ExponentialSmoothing

    y = np.log(s.to_numpy(float)[max(0, i - 103): i + 1])
    if len(y) < 20:
        return [np.nan] * len(H)
    try:
        fit = ExponentialSmoothing(y, trend="add", damped_trend=True, initialization_method="estimated").fit(optimized=True)
        return list(np.exp(fit.forecast(max(H))))
    except Exception:  # noqa: BLE001
        return [np.nan] * len(H)


def ridge_feats(s: pd.Series, w: pd.Series) -> np.ndarray:
    v = np.log(s.to_numpy(float))
    n = len(s)
    X = np.full((n, 7), np.nan)
    wv = np.array([wh_at(w, d) for d in s.index])
    lw = np.log(wv)
    for i in range(n):
        for c, k in enumerate((1, 2, 4)):
            if i - k >= 0:
                X[i, c] = v[i] - v[i - k]
        for c, days in enumerate((7, 14, 28)):
            prev = wh_at(w, s.index[i] - pd.Timedelta(days=days))
            X[i, 3 + c] = lw[i] - np.log(prev) if prev and not np.isnan(prev) else np.nan
        gap = v[max(0, i - 51): i + 1] - lw[max(0, i - 51): i + 1]
        X[i, 6] = (v[i] - lw[i]) - np.nanmean(gap) if np.isfinite(v[i] - lw[i]) else np.nan
    return X


def run_series(key: str, rank: str, w: pd.Series) -> dict | None:
    s = load_eco(key, rank)
    # 최근 1년(오늘 기준) 조사가 40회 미만이면(조사가 끊기거나 자주 빠진 계열) 예측을 내지 않는다
    if len(s) < 80 or (s.index > pd.Timestamp.now() - pd.Timedelta(days=365)).sum() < 40:
        return None
    n = len(s)
    v = s.to_numpy(float)
    T, TD = targets(s)
    gap_ok = np.r_[False, np.diff(s.index.values).astype("timedelta64[D]").astype(int) <= 21]
    origins = [i for i in range(n) if i >= 8 and gap_ok[i]]
    P = {m: np.full((n, len(H)), np.nan) for m, *_ in MODELS}
    for i in origins:
        P["last"][i] = v[i]
        P["median4"][i] = np.median(v[i - 3: i + 1])
        P["seasonal"][i] = m_seasonal(s, i)
        P["ets"][i] = m_ets(s, i)
    # 릿지: 분기 첫날마다 그 전날까지 정답이 확정된 기준일로 학습
    from sklearn.linear_model import Ridge

    X = ridge_feats(s, w)
    quarters = pd.date_range(s.index[0].to_period("Q").start_time, s.index[-1] + pd.offsets.QuarterBegin(1), freq="QS")
    for q0 in quarters:
        q1 = q0 + pd.offsets.QuarterBegin(1)
        test = [i for i in origins if q0 <= s.index[i] < q1]
        if not test:
            continue
        cutoff = np.datetime64(q0 - pd.Timedelta(days=1))
        for j in range(len(H)):
            tr = [i for i in origins if s.index[i] < q0 and not np.isnan(T[i, j]) and TD[i, j] <= cutoff and np.isfinite(X[i]).all()]
            if len(tr) < MIN_RIDGE_TRAIN:
                continue
            Xtr = X[tr]
            mu, sd = Xtr.mean(0), Xtr.std(0) + 1e-9
            mdl = Ridge(alpha=10.0).fit((Xtr - mu) / sd, np.log(T[tr, j] / v[tr]))
            for i in test:
                if np.isfinite(X[i]).all():
                    P["ridge"][i, j] = v[i] * np.exp(mdl.predict(((X[i] - mu) / sd)[None])[0])
    stack = np.stack([P[m] for m in ("seasonal", "ets", "ridge", "median4")])
    with np.errstate(all="ignore"):
        P["ens"] = np.nanmedian(stack, axis=0)
    # 예측구간: 최종 예측의 과거 로그 오차 분위(정답 확정분만, 최근 104개)
    lo = np.full((n, len(H)), np.nan)
    hi = np.full((n, len(H)), np.nan)
    err = np.log(T / P["ens"])
    # 적응형 범위(ACI, Gibbs & Candès 2021): 기간마다 목표 이탈률 α를 두고, 정답이 확정될 때마다(지연 반영)
    # 벗어났으면 α를 줄여(범위 넓힘) 맞으면 늘려 실제 적중률이 80%에 가깝게 따라가게 한다.
    for j in range(len(H)):
        a_t, pend = ALPHA, []
        for i in origins:
            now = s.index[i].to_datetime64()
            keep = []
            for (k, miss) in pend:
                if TD[k, j] <= now:
                    a_t = float(np.clip(a_t + GAMMA * (ALPHA - miss), 0.01, 0.5))
                else:
                    keep.append((k, miss))
            pend = keep
            past = [k for k in origins if k < i and not np.isnan(err[k, j]) and TD[k, j] <= now][-104:]
            if len(past) >= 30 and np.isfinite(P["ens"][i, j]):
                ql, qh = np.quantile(err[past, j], [a_t / 2, 1 - a_t / 2])
                lo[i, j], hi[i, j] = P["ens"][i, j] * np.exp(ql), P["ens"][i, j] * np.exp(qh)
                if not np.isnan(T[i, j]):
                    pend.append((i, float(not (lo[i, j] <= T[i, j] <= hi[i, j]))))
    # 성적(2023~ 기준일, 정답 있는 칸)
    ev = [i for i in origins if s.index[i] >= EVAL_START]
    scores = {}
    for m, *_ in MODELS:
        row = []
        for j in range(len(H)):
            ok = [i for i in ev if not np.isnan(T[i, j]) and not np.isnan(P[m][i, j])]
            row.append([round(float(np.mean(np.abs(P[m][ok, j] / T[ok, j] - 1)) * 100), 2), len(ok)] if ok else None)
        scores[m] = row
    cov = []
    for j in range(len(H)):
        ok = [i for i in ev if not np.isnan(T[i, j]) and not np.isnan(lo[i, j])]
        cov.append([round(float(np.mean((T[ok, j] >= lo[ok, j]) & (T[ok, j] <= hi[ok, j]))) * 100, 1), len(ok)] if ok else None)
    last = n - 1
    fut = [(s.index[last] + pd.Timedelta(days=7 * h)).strftime("%Y-%m-%d") for h in H]
    return {
        "rank": rank, "rank_name": RANKS[rank], "n": n,
        "dates": [x.strftime("%Y-%m-%d") for x in s.index], "price": [round(x) for x in v],
        "origin": s.index[last].strftime("%Y-%m-%d"),
        "forecast": {"dates": fut, "pred": [round(float(x)) if np.isfinite(x) else None for x in P["ens"][last]],
                     "lo": [round(float(x)) if np.isfinite(x) else None for x in lo[last]],
                     "hi": [round(float(x)) if np.isfinite(x) else None for x in hi[last]]},
        "scores": scores, "cover": cov,
        "backtest": {"dates": [s.index[i].strftime("%Y-%m-%d") for i in ev],
                     "ens": [[round(float(x)) if np.isfinite(x) else None for x in P["ens"][i]] for i in ev],
                     "median4": [[round(float(x)) if np.isfinite(x) else None for x in P["median4"][i]] for i in ev]},
    }


def run_item(key: str) -> dict:
    name, kind, wkey = ECO_ITEMS[key]
    units = json.loads((ECO / "_units.json").read_text()) if (ECO / "_units.json").exists() else {}
    w = wholesale_daily(wkey)
    wk = w.resample("W-SUN").mean().dropna()
    out = {"key": key, "name": name, "kind": kind, "wholesale_key": wkey,
           "wholesale": {"dates": [x.strftime("%Y-%m-%d") for x in wk.index if x >= pd.Timestamp("2020-03-29")],
                         "price": [round(float(x)) for d_, x in wk.items() if d_ >= pd.Timestamp("2020-03-29")]},
           "series": {}}
    for r in RANKS:
        res = run_series(key, r, w)
        if res:
            res["unit"] = units.get(f"{key}_{r}", "")
            out["series"][r] = res
    return out


def main():
    keys = sys.argv[1:] or list(ECO_ITEMS)
    t0 = time.time()
    from concurrent.futures import ProcessPoolExecutor

    with ProcessPoolExecutor(max_workers=6) as ex:
        items = list(ex.map(run_item, keys))
    data = {"generated": pd.Timestamp.now(tz="Asia/Seoul").strftime("%Y-%m-%d %H:%M"), "horizons": H,
            "models": [{"id": m, "name": n, "desc": d} for m, n, d in MODELS], "ranks": RANKS,
            "eval_start": EVAL_START.strftime("%Y-%m-%d"), "items": items}
    OUT.mkdir(exist_ok=True)
    (OUT / "eco.json").write_text(json.dumps(data, ensure_ascii=False))
    for it in items:
        for r, s in it["series"].items():
            sc = s["scores"]
            print(f"{it['name']:5s} {s['rank_name']} n={s['n']:3d}  1~4주 MAPE 최종 " +
                  " ".join(f"{x[0]:5.1f}" if x else "  -  " for x in sc["ens"]) + "  | 기준선 " +
                  " ".join(f"{x[0]:5.1f}" if x else "  -  " for x in sc["median4"]) + "  | 구간적중 " +
                  " ".join(f"{x[0]:4.0f}" if x else " - " for x in s["cover"]), flush=True)
    print("ECO_DONE", f"{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
