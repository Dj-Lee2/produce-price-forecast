"""여러 예측 모형을 같은 조건(과거 기준일을 하루씩 옮기며 그때 알 수 있던 자료만 사용)으로 비교한다.

대상: 전국 도매시장 일별 평균 경락가(원/kg)
예측 범위: 다음 1~10거래일 각각 + 2순 후·3순 후 순 평균 (H = 1..10, 11=2순, 12=3순)
기준일: EVAL_START 이전 1년은 예열(구간 폭·앙상블 가중치를 정하는 데만 사용), 성적은 EVAL_START부터.

누출 방지
- 모든 특징은 기준일까지의 값만 쓴다.
- 학습형 모형(Ridge·LightGBM)은 매달 첫날 다시 학습하며, 그날 이전에 정답이 확정된 행만 쓴다.
- 예측 구간(하한·상한)과 앙상블 가중치는 그 달 이전에 쌓인 실제 오차만 쓴다.
"""
from __future__ import annotations

import json
import hashlib
import math
import os
import sys
import time
import warnings
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "cache"
OUT = ROOT / "results"

ITEMS = {
    "cabbage": {"name": "배추", "series": "cabbage", "phase": ["cabbage_highland", "cabbage_winter", "cabbage_spring", "cabbage_autumn", "cabbage_summer", "cabbage_stored"], "season_start": (9, 1)},
    "radish": {"name": "무", "series": "radish", "phase": ["radish_highland", "radish_winter", "radish_spring", "radish_autumn", "radish_summer", "radish_stored"], "season_start": (9, 1)},
    "onion": {"name": "양파", "series": "onion", "phase": ["onion_early", "onion_midlate", "onion_stored", "onion_general", "onion_import"], "season_start": (6, 1)},
    # 깐마늘·건고추: 가격 계열(분모)에 수입 계열이 없으므로 반입 비중 분모에 수입 계열 반입량을 더한다(구성비가 100%를 넘지 않게, 2026-10-17 재검토 D2)
    "garlic": {"name": "깐마늘", "series": ["garlic_peeled", "garlic_peeled_namdo", "garlic_peeled_daeseo", "garlic_peeled_hanji"], "phase": ["garlic_peeled_namdo", "garlic_peeled_daeseo", "garlic_peeled_hanji", "garlic_peeled_import"], "share_denom_extra": ["garlic_peeled_import"], "season_start": (6, 1)},
    "pepper": {"name": "건고추", "series": "pepper_dried", "phase": ["pepper_dried_import"], "share_denom_extra": ["pepper_dried_import"], "season_start": (8, 15)},
    # 추가 품목(2026-11): 국산 주 품종 한 계열씩. 작형(품종) 비중 자료는 없어 phase는 비운다.
    # season_start = 시즌 누적 반입 진도(cum_yoy)의 기준일 — 출하가 가장 적은 때 무렵으로 잡았다.
    "greenonion": {"name": "대파", "series": "greenonion", "phase": [], "season_start": (1, 1), "group": "plus"},
    "cabbage_head": {"name": "양배추", "series": "cabbage_head", "phase": [], "season_start": (1, 1), "group": "plus"},
    "carrot": {"name": "당근", "series": "carrot", "phase": [], "season_start": (1, 1), "group": "plus"},
    "potato": {"name": "감자", "series": "potato", "phase": [], "season_start": (4, 1), "group": "plus"},
    "cucumber": {"name": "오이", "series": "cucumber", "phase": [], "season_start": (1, 1), "group": "plus"},
    "zucchini": {"name": "애호박", "series": "zucchini", "phase": [], "season_start": (1, 1), "group": "plus"},
    "tomato": {"name": "토마토", "series": "tomato", "phase": [], "season_start": (1, 1), "group": "plus"},
    "chili_green": {"name": "청양고추", "series": "chili_green", "phase": [], "season_start": (1, 1), "group": "plus"},
    "lettuce": {"name": "상추", "series": "lettuce", "phase": [], "season_start": (1, 1), "group": "plus"},
    "apple": {"name": "사과", "series": "apple", "phase": [], "season_start": (8, 15), "group": "plus"},
    # 추가 품목 2차(2026-11): 공동 LightGBM은 plus2로 따로 묶어 앞 품목 예측이 바뀌지 않게 한다
    "spinach": {"name": "시금치", "series": "spinach", "phase": [], "season_start": (1, 1), "group": "plus2"},
    "perilla": {"name": "깻잎", "series": "perilla", "phase": [], "season_start": (1, 1), "group": "plus2"},
    "chive": {"name": "부추", "series": "chive", "phase": [], "season_start": (1, 1), "group": "plus2"},
    "sweetpotato": {"name": "고구마", "series": "sweetpotato", "phase": [], "season_start": (8, 1), "group": "plus2"},
    "shiitake": {"name": "표고버섯", "series": "shiitake", "phase": [], "season_start": (1, 1), "group": "plus2"},
    # 3차(2026-11): 파프리카는 거래량이 적은 '일반' 대신 색깔을 합친 품목 전체
    "scallion": {"name": "쪽파", "series": "scallion", "phase": [], "season_start": (1, 1), "group": "plus3"},
    "ginger": {"name": "생강", "series": "ginger", "phase": [], "season_start": (10, 1), "group": "plus3"},
    "paprika": {"name": "파프리카", "series": "paprika", "phase": [], "season_start": (1, 1), "group": "plus3"},
    "cherrytomato": {"name": "방울토마토", "series": "cherrytomato", "phase": [], "season_start": (1, 1), "group": "plus3"},
    "oyster_mushroom": {"name": "느타리버섯", "series": "oyster_mushroom", "phase": [], "season_start": (1, 1), "group": "plus3"},
    # 4차(2026-11): 감귤은 시기마다 품종(하우스·조생 등)이 바뀌어 품목 전체
    "pear": {"name": "배", "series": "pear", "phase": [], "season_start": (9, 1), "group": "plus4"},
    "mandarin": {"name": "감귤", "series": "mandarin", "phase": [], "season_start": (10, 1), "group": "plus4"},
    # 5차(2026-11): 팽이버섯은 1·2호 등 규격을 합친 품목 전체
    "broccoli": {"name": "브로콜리", "series": "broccoli", "phase": [], "season_start": (1, 1), "group": "plus5"},
    "iceberg": {"name": "양상추", "series": "iceberg", "phase": [], "season_start": (1, 1), "group": "plus5"},
    "king_oyster": {"name": "새송이버섯", "series": "king_oyster", "phase": [], "season_start": (1, 1), "group": "plus5"},
    "enoki": {"name": "팽이버섯", "series": "enoki", "phase": [], "season_start": (1, 1), "group": "plus5"},
    "beansprout": {"name": "콩나물", "series": "beansprout", "phase": [], "season_start": (1, 1), "group": "plus5"},
    # 6차(2026-11)
    "yeolmu": {"name": "열무", "series": "yeolmu", "phase": [], "season_start": (1, 1), "group": "plus6"},
    "eolgari": {"name": "얼갈이배추", "series": "eolgari", "phase": [], "season_start": (1, 1), "group": "plus6"},
    "minari": {"name": "미나리", "series": "minari", "phase": [], "season_start": (1, 1), "group": "plus6"},
    "bokchoy": {"name": "청경채", "series": "bokchoy", "phase": [], "season_start": (1, 1), "group": "plus6"},
    "red_pepper": {"name": "홍고추", "series": "red_pepper", "phase": [], "season_start": (1, 1), "group": "plus6"},
}
# 공동 LightGBM 묶음: 처음 5품목(core)은 그대로 두어 기존 예측이 바뀌지 않게 하고, 추가 품목(plus)은 따로 묶는다.
GROUPS = {}
for _k, _v in ITEMS.items():
    GROUPS.setdefault(_v.get("group", "core"), []).append(_k)

H_DAYS = list(range(1, 11))
H_ALL = H_DAYS + [11, 12]  # 11 = 2순 후, 12 = 3순 후
PRED_START = pd.Timestamp("2021-01-01")
EVAL_START = pd.Timestamp("2022-01-01")
Q_LO, Q_HI = 0.1, 0.9
# 재현성(2026-10-17): LightGBM은 행·열 표본추출(subsample·colsample_bytree)을 쓴다. 시드를 LightGBM 4.7 기본값 그대로 적고
# (명시해도 기본과 예측이 같음을 확인), 히스토그램 방식을 열 단위로 고정한다 — 자동 선택은 실행 속도를 재서 고르므로
# 기계·부하에 따라 달라질 수 있다. 같은 입력·같은 판이면 같은 결과가 나온다(판·컴파일러가 다르면 LightGBM도 보장하지 않음).
LGB_FIXED = dict(data_random_seed=1, bagging_seed=3, feature_fraction_seed=2, extra_seed=6, drop_seed=4, objective_seed=5,
                 deterministic=True, force_col_wise=True)
# Chronos-Bolt 가중치: Hugging Face 저장소 커밋으로 고정(2026-10 내려받은 판)
CHRONOS_REVISION = {"small": "772f3d25d38aec6d914c8949dab4462e2d46f5d8"}


# ---------------------------------------------------------------- 자료

def load_series(name: str) -> pd.DataFrame:
    rows = {}
    for f in sorted((CACHE / name).glob("*.json")):
        rows.update(json.loads(f.read_text()))
    if not rows:
        return pd.DataFrame(columns=["price", "volume"])
    df = pd.DataFrame(
        [(pd.Timestamp(k), v.get("selectDay"), v.get("selectDayWgt")) for k, v in rows.items()],
        columns=["date", "price", "volume"],
    ).set_index("date").sort_index()
    df["price"] = pd.to_numeric(df["price"], errors="coerce")
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce")
    return df


def soon_id(d: pd.Timestamp) -> int:
    return d.year * 36 + (d.month - 1) * 3 + (0 if d.day <= 10 else 1 if d.day <= 20 else 2)


def soon_bounds(sid: int) -> tuple[pd.Timestamp, pd.Timestamp]:
    y, r = divmod(sid, 36)
    m, k = divmod(r, 3)
    start = pd.Timestamp(year=y, month=m + 1, day=1 + 10 * k)
    if k < 2:
        end = pd.Timestamp(year=y, month=m + 1, day=10 * (k + 1))
    else:
        end = start + pd.offsets.MonthEnd(0)
    return start, end


def soon_label(sid: int) -> str:
    y, r = divmod(sid, 36)
    m, k = divmod(r, 3)
    return f"{y}.{m+1:02d} {'상중하'[k]}순"


@dataclass
class ItemData:
    key: str
    dates: pd.DatetimeIndex
    price: np.ndarray
    volume: np.ndarray
    phase_share: pd.DataFrame  # 날짜 × 품종 반입 비중(최근 14거래일 합 기준)
    removed: list = None  # 이상치로 뺀 날 [(날짜, 가격, 반입량)]


# 이상치: 그날 가격이 직전 10거래일 가격 중앙값의 1/2 미만 또는 2배 초과인 날(단위가 다른 거래가 섞인 날 등).
# 그날까지의 자료로만 판정하므로 예측 시점에도 같은 규칙을 쓸 수 있다. 판정된 날은 입력·정답 모두에서 뺀다(결측과 같게).
OUTLIER_WINDOW, OUTLIER_RATIO = 10, 2.0


def outlier_mask(price: pd.Series) -> pd.Series:
    ref = price.shift(1).rolling(OUTLIER_WINDOW, min_periods=5).median()
    return (np.abs(np.log(price / ref)) > np.log(OUTLIER_RATIO)).fillna(False)


def load_combined(names) -> pd.DataFrame:
    """여러 품종 계열을 반입량 가중 평균 가격 + 반입량 합으로 묶는다(예: 깐마늘 = 깐마늘·남도·대서·한지)."""
    if isinstance(names, str):
        return load_series(names)
    parts = [load_series(n) for n in names]
    idx = sorted(set().union(*[p.index for p in parts]))
    P = pd.concat([p["price"].reindex(idx).rename(i) for i, p in enumerate(parts)], axis=1)
    V = pd.concat([p["volume"].reindex(idx).rename(i) for i, p in enumerate(parts)], axis=1).fillna(0)
    ok = (P > 0) & (V > 0)
    w = V.where(ok, 0)
    vol = w.sum(axis=1)
    price = (P.where(ok, 0) * w).sum(axis=1) / vol.replace(0, np.nan)
    return pd.DataFrame({"price": price, "volume": vol}, index=pd.DatetimeIndex(idx))


def prepare(key: str) -> ItemData:
    cfg = ITEMS[key]
    df = load_combined(cfg["series"])
    df = df[(df["price"] > 0)].copy()
    df = df[df.index >= pd.Timestamp("2016-01-01")]
    # 받은 날(한국 시각)의 자료는 정산 중이라 값이 틀릴 수 있다(10-13 깐마늘 381원/kg) → 받은 날 전날까지만 쓴다
    names = cfg["series"] if isinstance(cfg["series"], list) else [cfg["series"]]
    got = max(f.stat().st_mtime for n_ in names for f in (CACHE / n_).glob("*.json"))
    got_day = pd.Timestamp(got, unit="s", tz="UTC").tz_convert("Asia/Seoul").normalize().tz_localize(None)
    df = df[df.index < got_day]
    bad = outlier_mask(df["price"])
    removed = [(x.strftime("%Y-%m-%d"), int(round(df.at[x, "price"])), round(float(df.at[x, "volume"]), 1)) for x in df.index[bad]]
    df = df[~bad]
    # 품종별 반입량 → 비중(최근 14거래일 합 기준). 분모 = 가격 계열 반입량(+ 분모에 없는 수입 계열: share_denom_extra)
    vols = {}
    for p in cfg["phase"]:
        s = load_series(p)
        if len(s):
            vols[p] = s["volume"]
    if vols:
        v = pd.DataFrame(vols).reindex(df.index).fillna(0.0)
        denom = df["volume"].copy()
        for p in cfg.get("share_denom_extra", []):
            s = load_series(p)
            if len(s):
                denom = denom + s["volume"].reindex(df.index).fillna(0.0)
        roll = v.rolling(14, min_periods=5).sum()
        tot = denom.rolling(14, min_periods=5).sum()
        share = roll.div(tot.replace(0, np.nan), axis=0)
        # 품종 자료는 2019년부터 받았다 → 그 전은 비움
        first = min(load_series(p).index.min() for p in vols)
        share[share.index < first] = np.nan
    else:
        share = pd.DataFrame(index=df.index)
    return ItemData(key, df.index, df["price"].to_numpy(float), df["volume"].fillna(0).to_numpy(float), share, removed)


# ---------------------------------------------------------------- 정답(목표값)

def build_targets(d: ItemData):
    n = len(d.dates)
    sids = np.array([soon_id(x) for x in d.dates])
    soon_mean = pd.Series(d.price).groupby(sids).agg(["mean", "count"])
    soon_end = {s: soon_bounds(s)[1] for s in soon_mean.index}
    tgt = np.full((n, len(H_ALL)), np.nan)
    tgt_end = np.full((n, len(H_ALL)), np.datetime64("NaT"), dtype="datetime64[ns]")
    tgt_date = np.full((n, len(H_ALL)), np.datetime64("NaT"), dtype="datetime64[ns]")
    dv = d.dates.values
    for j, h in enumerate(H_DAYS):
        idx = np.arange(n) + h
        ok = idx < n
        tgt[ok, j] = d.price[idx[ok]]
        tgt_end[ok, j] = dv[idx[ok]]
        tgt_date[ok, j] = dv[idx[ok]]
    for j, k in ((10, 2), (11, 3)):
        for i in range(n):
            s = sids[i] + k
            if s in soon_mean.index and soon_mean.loc[s, "count"] >= 3:
                tgt[i, j] = soon_mean.loc[s, "mean"]
                tgt_end[i, j] = np.datetime64(soon_end[s])
                tgt_date[i, j] = np.datetime64(soon_bounds(s)[0])
    # 순 정답의 마지막 날이 자료 끝을 넘으면 아직 확정 아님
    last = np.datetime64(d.dates[-1])
    tgt[:, 10:][tgt_end[:, 10:] > last] = np.nan
    return tgt, tgt_end, tgt_date, sids


# ---------------------------------------------------------------- 특징

def features(d: ItemData) -> pd.DataFrame:
    p = pd.Series(d.price, index=d.dates)
    v = pd.Series(d.volume, index=d.dates)
    lp = np.log(p)
    f = pd.DataFrame(index=d.dates)
    med7 = p.rolling(7, min_periods=3).median()
    f["anchor"] = med7
    f["r_anchor"] = np.log(p / med7)
    for k in (1, 2, 3, 5, 10, 20, 40, 60):
        f[f"r{k}"] = lp - lp.shift(k)
    ret = lp.diff()
    f["vol10"] = ret.rolling(10).std()
    f["vol20"] = ret.rolling(20).std()
    f["lvl250"] = np.log(p / p.rolling(250, min_periods=120).mean())
    f["lvl60"] = np.log(p / p.rolling(60, min_periods=30).mean())
    f["max20"] = np.log(p.rolling(20).max() / p)
    f["min20"] = np.log(p / p.rolling(20).min())
    doy = d.dates.dayofyear.to_numpy()
    f["doy_s"] = np.sin(2 * np.pi * doy / 365.25)
    f["doy_c"] = np.cos(2 * np.pi * doy / 365.25)
    # 반입량
    lv = np.log1p(v)
    f["v_r7_28"] = np.log1p(v.rolling(7, min_periods=3).mean()) - np.log1p(v.rolling(28, min_periods=10).mean())
    f["v_r1_7"] = lv - np.log1p(v.rolling(7, min_periods=3).mean())
    f["v_r28_250"] = np.log1p(v.rolling(28, min_periods=10).mean()) - np.log1p(v.rolling(250, min_periods=120).mean())
    # 작년 같은 때 대비 반입량(평년비 대용): 364일 전 기준 28거래일 평균
    v28 = v.rolling(28, min_periods=10).mean()
    ly = v28.reindex(d.dates - pd.Timedelta(days=364), method="nearest", tolerance=pd.Timedelta(days=6)).to_numpy()
    f["v_yoy"] = np.log1p(v28.to_numpy()) - np.log1p(ly)
    p28 = p.rolling(28, min_periods=10).mean()
    lyp = p28.reindex(d.dates - pd.Timedelta(days=364), method="nearest", tolerance=pd.Timedelta(days=6)).to_numpy()
    f["p_yoy"] = np.log(p28.to_numpy()) - np.log(lyp)
    # 국면: 품종 비중 + 2주 변화, 시즌 누적 반입 진도
    sh = d.phase_share
    for c in sh.columns:
        f[f"ph_{c}"] = sh[c]
        f[f"phd_{c}"] = sh[c] - sh[c].shift(10)
    sm, sd = ITEMS[d.key]["season_start"]
    season_year = np.where((d.dates.month > sm) | ((d.dates.month == sm) & (d.dates.day >= sd)), d.dates.year, d.dates.year - 1)
    cum = v.groupby(season_year).cumsum().to_numpy()
    season_day = (d.dates - pd.to_datetime([f"{y}-{sm:02d}-{sd:02d}" for y in season_year])).days.to_numpy()
    f["season_day"] = season_day
    # 전 시즌의 같은 시즌 경과일(±6일 최근접) 누적 반입량과 비교(2026-10-17 재검토 D3: 364일 전 최근접만 쓰면 시즌 마지막 날이
    # 같은 시즌 첫날과 비교되던 오류를 고침. 전 시즌에 맞는 날이 없으면 결측)
    by_season = {}
    for y in np.unique(season_year):
        m = season_year == y
        by_season[int(y)] = (season_day[m], cum[m])
    lyc = np.full(len(d.dates), np.nan)
    for i in range(len(d.dates)):
        prev = by_season.get(int(season_year[i]) - 1)
        if prev is None:
            continue
        sdays, cums = prev
        j = int(np.searchsorted(sdays, season_day[i]))
        cand = [jj for jj in (j - 1, j) if 0 <= jj < len(sdays) and abs(int(sdays[jj]) - int(season_day[i])) <= 6]
        if cand:
            jj = min(cand, key=lambda t: abs(int(sdays[t]) - int(season_day[i])))
            lyc[i] = cums[jj]
    f["cum_yoy"] = np.log1p(cum) - np.log1p(lyc)
    return f


PRICE_FEATS = ["r_anchor", "r1", "r2", "r3", "r5", "r10", "r20", "r40", "r60", "vol10", "vol20", "lvl250", "lvl60", "max20", "min20", "doy_s", "doy_c", "p_yoy"]
VOL_FEATS = ["v_r7_28", "v_r1_7", "v_r28_250", "v_yoy"]


def phase_feats(f: pd.DataFrame) -> list[str]:
    return [c for c in f.columns if c.startswith("ph_") or c.startswith("phd_")] + ["season_day", "cum_yoy"]


# ---------------------------------------------------------------- 예측 달력(미래 거래일 = 일요일과 시장 전체 휴장일을 뺀 날로 근사)
# 휴장일 표 data/market_closed.txt: 설·추석 연휴(당일·다음날, 해에 따라 전날)·신정(2016~2022). 다른 공휴일은 거래일.
# 품목별 미거래일(건고추 연 12~44일)·이상치 제외일은 미리 알 수 없어 이 달력에 없다.
MARKET_CLOSED: set = set()
_mc = ROOT / "data" / "market_closed.txt"
if _mc.exists():
    MARKET_CLOSED = {pd.Timestamp(ln.split()[0]) for ln in _mc.read_text().splitlines() if ln.strip() and not ln.lstrip().startswith("#")}


def future_trading_days(d0: pd.Timestamp, n: int) -> list[pd.Timestamp]:
    out, x = [], d0
    while len(out) < n:
        x = x + pd.Timedelta(days=1)
        if x.dayofweek != 6 and x not in MARKET_CLOSED:
            out.append(x)
    return out


def soon_steps(d0: pd.Timestamp, sid: int, k: int) -> list[int]:
    """기준일 다음 거래일부터 센 걸음 수 중 (sid+k)순에 드는 걸음들."""
    s, e = soon_bounds(sid + k)
    fut = future_trading_days(d0, 45)
    return [i + 1 for i, x in enumerate(fut) if s <= x <= e]


# ---------------------------------------------------------------- 모형

def m_last(d, f, i, ctx):
    return np.full(len(H_ALL), d.price[i])


def P(ctx, key, default):
    """화면에서 바꾼 파라미터(ctx["p"])가 있으면 그 값, 없으면 기본값."""
    return ctx.get("p", {}).get(key, default)


def m_median7(d, f, i, ctx):
    w, agg = int(P(ctx, "window", 7)), P(ctx, "agg", "median")
    if w == 7 and agg == "median":
        return np.full(len(H_ALL), f["anchor"].iat[i])
    x = d.price[max(0, i - w + 1): i + 1]
    return np.full(len(H_ALL), float(np.median(x) if agg == "median" else np.mean(x)))


def _past_year_ratios(d, i, ctx, years=(1,)):
    """과거 같은 시기(1년 단위 364일 전)의 기준일에서 본 이후 변화율(로그)."""
    out = []
    for y in years:
        j = ctx["idx_at"](d.dates[i] - pd.Timedelta(days=364 * y))
        if j is None:
            continue
        tj = ctx["tgt"][j]
        anc = ctx["f"]["anchor"].iat[j]
        if np.all(np.isnan(tj)) or not anc:
            continue
        out.append(np.log(tj / anc))
    return np.array(out)


def m_seasonal(d, f, i, ctx):
    r = _past_year_ratios(d, i, ctx, years=tuple(range(1, int(P(ctx, "years", 3)) + 1)))
    anc = f["anchor"].iat[i]
    if len(r) == 0:
        return np.full(len(H_ALL), anc)
    m = np.nanmedian(r, axis=0) if P(ctx, "agg", "mean") == "median" else np.nanmean(r, axis=0)
    m = np.where(np.isnan(m), 0.0, m)
    return anc * np.exp(m)


def m_analog(d, f, i, ctx):
    """유사 사례 예측: 계절이 비슷한 과거 중 최근 가격 흐름·반입량 흐름이 비슷한 날 20개의 이후 변화율 중앙값."""
    anc = f["anchor"].iat[i]
    a = ctx["analog"]
    cur = a["x"][i]
    if np.any(np.isnan(cur)):
        return np.full(len(H_ALL), anc)
    d0 = d.dates[i]
    cand = a["ok_before"](i)
    if len(cand) < 5:
        return np.full(len(H_ALL), anc)
    doy_gap = np.abs(((a["doy"][cand] - d0.dayofyear + 182) % 365) - 182)
    cand = cand[(doy_gap <= int(P(ctx, "season_days", 45))) & (a["year"][cand] < d0.year)]
    if len(cand) < 5:
        return np.full(len(H_ALL), anc)
    x = a["x"][cand]
    sd = np.nanstd(a["x"][:i], axis=0) + 1e-9
    dist = np.nansum(np.abs((x - cur) / sd), axis=1)
    order = cand[np.argsort(dist)]
    picked, last_used = [], []
    for j in order:  # 같은 사건이 겹치지 않게 10거래일 안쪽 후보는 하나만
        if all(abs(j - u) > 10 for u in last_used):
            picked.append(j)
            last_used.append(j)
        if len(picked) >= int(P(ctx, "k", 20)):
            break
    if len(picked) < 5:
        return np.full(len(H_ALL), anc)
    r = np.log(ctx["tgt"][picked] / f["anchor"].to_numpy()[picked][:, None])
    m = np.nanmean(r, axis=0) if P(ctx, "combine", "median") == "mean" else np.nanmedian(r, axis=0)
    m = np.where(np.isnan(m), 0.0, m)
    return anc * np.exp(m)


def m_ets(d, f, i, ctx):
    from statsmodels.tsa.holtwinters import ExponentialSmoothing

    y = np.log(d.price[max(0, i - int(P(ctx, "window", 250)) + 1): i + 1])
    anc = f["anchor"].iat[i]
    trend = P(ctx, "trend", "damped")
    try:
        fit = ExponentialSmoothing(y, trend=None if trend == "none" else "add", damped_trend=trend == "damped",
                                   initialization_method="estimated").fit(optimized=True)
        fc = np.exp(fit.forecast(45))
    except Exception:  # noqa: BLE001
        return np.full(len(H_ALL), anc)
    out = list(fc[:10])
    sid = ctx["sids"][i]
    for k in (2, 3):
        st = soon_steps(d.dates[i], sid, k)
        out.append(float(np.mean(fc[[s - 1 for s in st]])) if st else fc[-1])
    return np.array(out)


def seasonal_profile(d, cutoff_idx, k=15):
    """기준 시점 이전 자료만으로 연중 계절 성분(로그 가격의 1년 중심이동평균 대비 편차, 날짜별 평균, ±15일 원형 평활)."""
    lp = pd.Series(np.log(d.price[:cutoff_idx]), index=d.dates[:cutoff_idx])
    if len(lp) < 500:
        return None
    trend = lp.rolling(251, center=True, min_periods=200).mean()
    dev = (lp - trend).dropna()
    if len(dev) < 250:
        return None
    doy = np.minimum(dev.index.dayofyear.to_numpy(), 365) - 1
    s = np.zeros(365)
    c = np.zeros(365)
    np.add.at(s, doy, dev.to_numpy())
    np.add.at(c, doy, 1)
    ss = np.concatenate([s[-k:], s, s[:k]])
    cc = np.concatenate([c[-k:], c, c[:k]])
    w = np.ones(2 * k + 1)
    prof = np.convolve(ss, w, "valid") / np.maximum(np.convolve(cc, w, "valid"), 1)
    return prof - prof.mean()


def m_decomp(d, f, i, ctx):
    """계절 성분을 떼고(평년 날짜별 편차) 나머지를 감쇠 ETS와 Theta로 예측해 평균한 뒤 계절을 다시 붙인다(KREI 2026 배추 보고서 방식의 일별판)."""
    from statsmodels.tsa.forecasting.theta import ThetaModel
    from statsmodels.tsa.holtwinters import ExponentialSmoothing

    anc = f["anchor"].iat[i]
    month_key = (d.dates[i].year, d.dates[i].month)
    cache = ctx.setdefault("prof_cache", {})
    if month_key not in cache:
        first = int(np.searchsorted(d.dates.values, np.datetime64(pd.Timestamp(year=month_key[0], month=month_key[1], day=1))))
        cache[month_key] = seasonal_profile(d, first, int(P(ctx, "smooth", 15)))
    prof = cache[month_key]
    if prof is None:
        return np.full(len(H_ALL), anc)
    S = lambda days: prof[np.minimum(pd.DatetimeIndex(days).dayofyear.to_numpy(), 365) - 1]  # noqa: E731
    lo = max(0, i - int(P(ctx, "window", 250)) + 1)
    z = np.log(d.price[lo: i + 1]) - S(d.dates[lo: i + 1])
    steps = 45
    fut = future_trading_days(d.dates[i], steps)
    try:
        e1 = ExponentialSmoothing(z, trend="add", damped_trend=True, initialization_method="estimated").fit().forecast(steps)
    except Exception:  # noqa: BLE001
        e1 = np.full(steps, z[-1])
    try:
        e2 = np.asarray(ThetaModel(z, period=1, deseasonalize=False).fit().forecast(steps))
    except Exception:  # noqa: BLE001
        e2 = np.full(steps, z[-1])
    fc = np.exp((np.asarray(e1) + e2) / 2 + S(fut))
    out = list(fc[:10])
    sid = ctx["sids"][i]
    for k in (2, 3):
        st = soon_steps(d.dates[i], sid, k)
        out.append(float(np.mean(fc[[s_ - 1 for s_ in st]])) if st else fc[-1])
    return np.array(out)


def m_dow(d, f, i, ctx):
    """요일 기준선: 예측할 날과 같은 요일의 최근 N주(기본 3주) 경락가 중앙값. 요일마다 시장 구성이 달라
    값이 번갈아 나오는 계열(2025~2026 깐마늘 대서 화·목·토 약 3,300원 / 월·수·금 약 6,000원)을 겨냥한다.
    미래 거래일은 일요일을 뺀 달력으로 근사하고, 2·3순은 그 순 거래일 예측치의 평균."""
    weeks = int(P(ctx, "weeks", 3))
    lo = d.dates.searchsorted(d.dates[i] - pd.Timedelta(days=7 * weeks), side="right")
    days, px = d.dates[lo: i + 1], d.price[lo: i + 1]
    anc = f["anchor"].iat[i]
    med = {}
    for w in range(7):
        v = px[days.dayofweek == w]
        med[w] = float(np.median(v)) if len(v) else anc
    fut = future_trading_days(d.dates[i], 45)
    fc = np.array([med[x.dayofweek] for x in fut])
    out = list(fc[:10])
    sid = ctx["sids"][i]
    for k in (2, 3):
        st = soon_steps(d.dates[i], sid, k)
        out.append(float(np.mean(fc[[s_ - 1 for s_ in st]])) if st else fc[-1])
    return np.array(out)


SIMPLE = {
    "last": m_last,
    "median7": m_median7,
    "dow": m_dow,
    "seasonal": m_seasonal,
    "analog": m_analog,
    "ets": m_ets,
    "decomp": m_decomp,
}


def learned_predictions(d, f, tgt, tgt_end, origins, months, kind, feats, params=None):
    """매달(또는 분기마다) 다시 학습. 행 = (기준일, H). 목표 = log(정답/기준가격).
    params: alpha(Ridge), n_estimators·learning_rate·num_leaves·min_child_samples·objective(LightGBM),
            refit('M'|'Q'), half_life(년, 0=가중 없음)."""
    import lightgbm as lgb
    from sklearn.linear_model import Ridge

    params = params or {}
    refit = params.get("refit", "M")
    if refit == "Q":
        months = pd.DatetimeIndex([m for m in months if m.month in (1, 4, 7, 10)] or list(months[:1]))
    half = float(params.get("half_life", 0) or 0)

    X = f[feats].to_numpy(float)
    anc = f["anchor"].to_numpy(float)
    n = len(d.dates)
    preds = np.full((n, len(H_ALL)), np.nan)
    valid = ~np.isnan(anc) & (np.arange(n) >= 60)
    step = pd.offsets.MonthBegin(3 if refit == "Q" else 1)
    for m0 in months:
        m1 = m0 + step
        test = np.where((d.dates >= m0) & (d.dates < m1) & valid)[0]
        if len(test) == 0:
            continue
        cutoff = np.datetime64(m0 - pd.Timedelta(days=1))

        def weights(idx):
            if half <= 0:
                return None
            age = (np.datetime64(m0) - d.dates.values[idx]).astype("timedelta64[D]").astype(float) / 365.25
            return 0.5 ** (age / half)

        if kind == "ridge":
            for j in range(len(H_ALL)):
                ok = valid & ~np.isnan(tgt[:, j]) & (tgt_end[:, j] <= cutoff)
                if ok.sum() < 200:
                    continue
                Xtr = X[ok]
                mu = np.nanmean(Xtr, axis=0)
                sd = np.nanstd(Xtr, axis=0) + 1e-9
                Z = np.nan_to_num((Xtr - mu) / sd)
                yv = np.log(tgt[ok, j] / anc[ok])
                mdl = Ridge(alpha=float(params.get("alpha", 10.0))).fit(Z, yv, sample_weight=weights(np.where(ok)[0]))
                Zt = np.nan_to_num((X[test] - mu) / sd)
                preds[test, j] = anc[test] * np.exp(mdl.predict(Zt))
        else:
            rows, ys, hs = [], [], []
            for j in range(len(H_ALL)):
                ok = np.where(valid & ~np.isnan(tgt[:, j]) & (tgt_end[:, j] <= cutoff))[0]
                rows.append(ok)
                ys.append(np.log(tgt[ok, j] / anc[ok]))
                hs.append(np.full(len(ok), j))
            r = np.concatenate(rows)
            if len(r) < 2000:
                continue
            Xtr = np.column_stack([X[r], np.concatenate(hs)])
            ytr = np.concatenate(ys)
            mdl = lgb.LGBMRegressor(
                objective=params.get("objective", "l1"), n_estimators=int(params.get("n_estimators", 400)),
                learning_rate=float(params.get("learning_rate", 0.04)), num_leaves=int(params.get("num_leaves", 15)),
                min_child_samples=int(params.get("min_child_samples", 40)), subsample=0.8, subsample_freq=1, colsample_bytree=0.8,
                reg_lambda=1.0, verbose=-1, n_jobs=1, **LGB_FIXED,
            ).fit(Xtr, ytr, sample_weight=weights(r))
            for j in range(len(H_ALL)):
                Xt = np.column_stack([X[test], np.full(len(test), j)])
                preds[test, j] = anc[test] * np.exp(mdl.predict(Xt))
    return preds


MODEL_INFO = [
    ("last", "단순 예측(직전값)", "기준", "오늘 가격이 그대로 간다고 본다."),
    ("median7", "기준선(7일 중앙값)", "기준", "직전 7거래일 가격의 중앙값을 그대로 쓴다."),
    ("dow", "요일 기준선(같은 요일 3주 중앙값)", "단순", "예측할 날과 같은 요일의 최근 3주 경락가 중앙값. 요일에 따라 거래 구성이 달라 값이 번갈아 나오는 계열을 겨냥한다(깐마늘 대서 2025~2026). 2·3순은 그 순 거래일 예측치의 평균."),
    ("seasonal", "계절 단순 예측", "단순", "최근 3년의 같은 시기에 기준가격 뒤로 가격이 움직인 비율을 평균 내어 지금 기준가격에 곱한다."),
    ("analog", "유사 사례(k-NN)", "단순", "계절이 비슷한 과거에서 최근 가격·반입량 흐름이 비슷했던 날 20개를 골라 이후 변화율 중앙값을 쓴다."),
    ("ets", "지수평활(ETS)", "통계", "최근 250거래일 로그 가격에 감쇠 추세 지수평활을 맞춰 앞으로를 이어 그린다. 기준일마다 다시 맞춘다."),
    ("decomp", "계절분해+ETS·Theta", "통계", "평년 날짜별 계절 성분을 떼고 나머지를 감쇠 ETS와 Theta로 예측해 평균한 뒤 계절을 다시 붙인다(KREI 2026 배추 보고서의 분해-조합 방식)."),
    ("ridge_vol", "릿지 회귀(가격+반입량)", "학습", "가격 흐름·반입량 특징으로 기간별 변화율을 맞추는 Ridge 회귀. 매달 다시 학습."),
    ("lgbm_price", "LightGBM(가격만)", "학습", "가격 흐름 특징만 쓴 트리 모형. 매달 다시 학습."),
    ("lgbm_vol", "LightGBM(+반입량)", "학습", "가격 흐름 + 반입량(최근 비율·평년비) 특징."),
    ("lgbm_phase", "LightGBM(+반입량+작형 비중)", "학습", "위에 작형(품종)별 반입 비중과 그 변화, 시즌 누적 반입 진도를 더했다."),
    ("lgbm_daily", "LightGBM 일별 예측 집계", "학습", "h거래일 뒤 일별 가격을 하나의 모델로 학습(h는 특징 변수)하고, 2·3순은 해당 순 거래일 예측치의 평균을 쓴다(시간 계층의 상향식 집계, bottom-up). 특징 변수는 LightGBM(+반입량)과 같다."),
    ("lgbm_global", "LightGBM 글로벌(품목 공동)", "학습", "여러 품목 자료를 한 모형으로 함께 학습(품목은 구분 표시). 처음 5품목(배추·무·양파·깐마늘·건고추)과 추가 품목은 따로 묶는다. 학습 행이 품목 수만큼 늘어난다(같은 시기 품목 간 상관이 있어 독립 정보가 그만큼 늘지는 않음; M5·글로벌 모형 연구)."),
    ("hybrid", "계절분해-LightGBM 잔차 보정", "하이브리드", "계절분해+ETS·Theta 예측이 실제와 어긋난 정도를 가격·반입량·작형 비중으로 LightGBM이 배워 보정(KREI 2026 양파 보고서의 통계+ML 하이브리드)."),
    ("chronos", "Chronos-Bolt(사전학습)", "사전학습", "아마존이 공개한 사전학습 시계열 모형(Chronos-Bolt small, 2024)을 학습 없이 그대로 씀. 기준일마다 그날까지 512거래일 로그 가격만 넣는다."),
    ("ens_mean", "평균 조합", "예측 조합", "7일 중앙값·ETS·LightGBM(+반입량)·유사 사례(k-NN)의 단순 평균."),
    ("ens_gate", "성과 기반 예측 조합", "예측 조합", "매달, 지난 12개월 실제 오차가 낮았던 모형 3개를 품목·기간별로 골라 오차의 역수 가중과 균등 가중을 반씩 섞어 평균(가중치 흔들림 줄이기)."),
    ("ens_median", "중앙값 조합", "예측 조합", "기준을 뺀 모든 단일 모형 예측의 중앙값. 가중치를 추정하지 않는다(조합 연구의 '단순 조합이 강하다')."),
    ("ens_final", "최종 예측", "예측 조합", "1~10일은 성과 기반 예측 조합(요일 교대 국면으로 판정된 기준일은 요일 기준선), 2·3순은 중앙값 조합을 쓴다(칸별로 4년 성적이 더 나았던 쪽). 첫 화면과 CSV에 쓰는 값."),
]
BASE_FOR_GATE = ["median7", "dow", "seasonal", "analog", "ets", "decomp", "ridge_vol", "lgbm_price", "lgbm_vol", "lgbm_phase", "lgbm_global", "lgbm_daily", "chronos", "hybrid"]
SINGLE_FOR_MEDIAN = ["seasonal", "analog", "ets", "decomp", "ridge_vol", "lgbm_price", "lgbm_vol", "lgbm_phase", "lgbm_global", "lgbm_daily", "chronos", "hybrid"]


# ---------------------------------------------------------------- 실행
# 1단계(병렬): 품목별 기본 모형 + 품목 묶음별 공동 LightGBM  →  results/base_<품목>.npz
# 2단계(빠름): 앙상블·예측 범위·내보내기. 화면에서 앙상블·범위 설정을 바꿔 다시 돌릴 때는 2단계만 다시 한다.

BASE_DIR = OUT / "base"
GATE_DEFAULT = {"topk": 3, "window": 12, "shrink": 0.5}
# 예측구간: group_soon = 2·3순은 같은 순 정답을 공유하는 기준일(최대 10개)의 이탈을 한 번의 피드백으로 반영(확정이 같은 날 몰리는 군집 완화)
INTERVAL_DEFAULT = {"method": "aci", "coverage": 0.8, "window": 12, "gamma": 0.01, "group_soon": True}
# 요일 교대 국면 규칙(1~10일 최종 예측): 기준일까지 최근 weeks주 관측에서 화·목·토 가격 중앙값과 월·수·금 가격 중앙값의 비(작은/큰)가
# thr 미만이고, 두 중앙값의 차이가 두 요일군의 중앙절대편차(MAD) 합의 sep배보다 크면(요일군이 자기 잡음보다 뚜렷이 갈라짐)
# 그 기준일의 1~10일 최종 예측을 요일 기준선(dow)으로 바꾼다(2026-10-17 재검토: 깐마늘 2025-11~ 교대 국면, 다른 품목은 거의 발동 안 함).
REGIME_DEFAULT = {"weeks": 3, "thr": 0.7, "sep": 2.0}
# 발표 예측 성적표(build_track.py)가 집계를 시작하는 날짜. 이 날부터 매일 발표한 예측만 실제 가격과 맞춰 채점한다.
TRACK_FROM = "2026-10-17"


def regime_flags(d: ItemData, weeks: int = 3, thr: float = 0.7, sep: float = 2.0) -> np.ndarray:
    """기준일마다 그날까지의 자료로 요일 교대 국면 판정(m_dow와 같은 창: 기준일 전 weeks주). 반환: 기준일별 bool."""
    n = len(d.dates)
    out = np.zeros(n, dtype=bool)
    dow = d.dates.dayofweek.to_numpy()

    def mad(x):
        return float(np.median(np.abs(x - np.median(x))))

    for i in range(n):
        lo = d.dates.searchsorted(d.dates[i] - pd.Timedelta(days=7 * weeks), side="right")
        px, dw = d.price[lo: i + 1], dow[lo: i + 1]
        a = px[np.isin(dw, (1, 3, 5))]
        b = px[np.isin(dw, (0, 2, 4))]
        if len(a) >= 3 and len(b) >= 3:
            ma, mb = float(np.median(a)), float(np.median(b))
            out[i] = (min(ma, mb) / max(ma, mb) < thr) and (abs(ma - mb) > sep * (mad(a) + mad(b)))
    return out


def data_digest(d: ItemData) -> str:
    """정제된 입력 자료(날짜·가격·반입량)의 지문 — 예측 캐시(npz)가 어떤 자료로 만들어졌는지 남긴다."""
    h = hashlib.sha256()
    h.update("\n".join(x.strftime("%Y-%m-%d") for x in d.dates).encode())
    h.update(np.ascontiguousarray(d.price, dtype=float).tobytes())
    h.update(np.ascontiguousarray(d.volume, dtype=float).tobytes())
    return h.hexdigest()


def save_preds(path: Path, preds: dict, d: ItemData) -> None:
    """예측 캐시 저장(.npz — 숫자·문자 배열만 담아, 읽을 때 파이썬 객체 역직렬화가 없다): preds(모델 → 기준일×기간 배열) + 기준일 목록 + 자료 지문.
    읽을 때(load_base_preds) 기준일 목록이 현재 자료와 같은지 확인해, 자료가 바뀐 뒤 옛 예측을 날짜가 어긋난 채 쓰는 일을 막는다."""
    meta = {"__dates": np.array([x.strftime("%Y-%m-%d") for x in d.dates]),
            "__digest": np.array(data_digest(d)),
            "__created": np.array(pd.Timestamp.now(tz="Asia/Seoul").strftime("%Y-%m-%d %H:%M")),
            "__version": np.array(MODEL_VERSION), **row_signature(d)}
    with open(path, "wb") as fh:
        np.savez_compressed(fh, **meta, **{"m_" + k: np.asarray(v, dtype=float) for k, v in preds.items()})


def read_preds(path: Path) -> dict:
    """save_preds가 쓴 .npz를 읽는다(allow_pickle=False — 배열만)."""
    with np.load(path, allow_pickle=False) as z:
        return {"preds": {k[2:]: z[k] for k in z.files if k.startswith("m_")},
                "dates": [str(x) for x in z["__dates"]],
                "data_digest": str(z["__digest"]), "created": str(z["__created"])}


# ---------------------------------------------------------------- 새 날만 계산(증분)
# 모든 모델은 기준일까지의 자료만 쓰고(특징·이상치 판정·작형 비중이 모두 과거만 봄), 학습형은 매달 1일 그 전날까지 확정된
# 정답으로 학습한다. 그래서 자료가 바뀌지 않은 앞부분의 예측은 다시 계산해도 같다.
# 저장된 예측 캐시(npz)의 행 서명(날짜·가격·반입량·작형 비중)과 지금 자료를 앞에서부터 비교해 처음 달라진 날을 찾고,
# 그날이 든 달의 1일부터만 다시 계산한다(학습형은 그 달 모델을 다시 학습 — 같은 달 안에서는 같은 모델).
# 모델 계산 방법을 바꾸면 MODEL_VERSION을 올리거나 BT_FULL=1로 처음부터 다시 계산한다(판이 다르면 자동으로 전부 계산).
MODEL_VERSION = "2026-11-10"
FULL = os.environ.get("BT_FULL", "0") == "1"


def row_signature(d: ItemData) -> dict:
    ph = d.phase_share.reindex(d.dates)
    return {"__price": np.ascontiguousarray(d.price, dtype=float), "__volume": np.ascontiguousarray(d.volume, dtype=float),
            "__phase": np.nan_to_num(ph.to_numpy(float), nan=-1.0).reshape(len(d.dates), -1),
            "__phase_cols": np.array([str(c) for c in ph.columns], dtype=str)}


def first_change(path: Path, d: ItemData) -> tuple[int, dict]:
    """(처음 달라진 행 번호, 저장된 예측). 캐시가 없거나 옛 형식·다른 판이면 (0, {}) = 처음부터."""
    if FULL or not path.exists():
        return 0, {}
    with np.load(path, allow_pickle=False) as z:
        if "__price" not in z.files or "__version" not in z.files or str(z["__version"]) != MODEL_VERSION:
            return 0, {}
        sig = row_signature(d)
        if list(z["__phase_cols"]) != list(sig["__phase_cols"]):
            return 0, {}
        old_dates = [str(x) for x in z["__dates"]]
        now = [x.strftime("%Y-%m-%d") for x in d.dates]
        m = min(len(old_dates), len(now))
        same = np.array([a == b for a, b in zip(old_dates[:m], now[:m])], dtype=bool)
        for key in ("__price", "__volume"):
            same &= np.isclose(z[key][:m], sig[key][:m], rtol=0, atol=1e-9, equal_nan=True)
        same &= np.all(np.isclose(z["__phase"][:m], sig["__phase"][:m], rtol=0, atol=1e-12), axis=1)
        k = int(np.argmin(same)) if not same.all() else m
        preds = {name[2:]: z[name] for name in z.files if name.startswith("m_")}
    return k, preds


def month_start_index(d: ItemData, k: int) -> int:
    """k행이 든 달의 첫 행 번호(k가 끝이면 마지막 행의 달 — 새 날이 없어도 이번 달은 다시 계산해 확인)."""
    if len(d.dates) == 0:
        return 0
    x = d.dates[min(k, len(d.dates) - 1)]
    return int(d.dates.searchsorted(pd.Timestamp(year=x.year, month=x.month, day=1)))


def narrow(c: dict, s: int) -> dict:
    """item_context를 s행(달의 첫 행)부터만 계산하도록 좁힌다."""
    if s <= 0:
        return c
    m0 = pd.Timestamp(year=c["d"].dates[s].year, month=c["d"].dates[s].month, day=1)
    return {**c, "origins": c["origins"][c["origins"] >= s], "months": c["months"][c["months"] >= m0]}


def merge_old(new: dict, old: dict, s: int) -> dict:
    """s행 앞은 저장된 예측, s행부터는 새 계산."""
    if s <= 0 or not old:
        return new
    out = {}
    for m, P in new.items():
        P = P.copy()
        if m in old:
            P[:s] = old[m][:s]
        out[m] = P
    return out


def load_base_preds(key: str, d: ItemData, extras=("global", "daily", "chronos", "hybrid")) -> dict:
    """base_<품목>.npz(+보조 npz)를 읽어 현재 자료(d)와 기준일이 맞는지 확인하고 현재 길이로 맞춘다.
    - 저장된 기준일 목록의 앞부분이 현재 기준일과 정확히 같아야 한다(끝 하루가 빠진 경우만 허용 — 앞 기준일 예측은 그 날 자료를 쓰지 않음).
      다르면 멈춘다(자료 정정·이상치 규칙 변경 등으로 행 집합이 바뀐 뒤에는 backtest.py all로 다시 계산)."""
    n_now = len(d.dates)
    now = [x.strftime("%Y-%m-%d") for x in d.dates]
    preds = {}
    for name in ("base",) + tuple(extras):
        p = BASE_DIR / f"{name}_{key}.npz"
        if name != "base" and not p.exists():
            continue
        obj = read_preds(p)
        dates = obj["dates"]
        if len(dates) < n_now or dates[:n_now] != now:
            raise RuntimeError(f"{p.name}: 저장된 기준일이 현재 자료와 다름(npz {len(dates)}개 {dates[0]}~{dates[-1]} / 현재 {n_now}개 "
                               f"{now[0]}~{now[-1]}) — backtest.py all로 다시 계산해야 함")
        for m, P in obj["preds"].items():
            if len(P) < n_now:
                raise RuntimeError(f"{p.name}: 모델 {m} 예측 {len(P)}개 < 현재 기준일 {n_now}개 — backtest.py all로 다시 계산해야 함")
            preds[m] = P[:n_now]
    return preds


def item_context(key: str) -> dict:
    d = prepare(key)
    f = features(d)
    tgt, tgt_end, tgt_date, sids = build_targets(d)
    origins = np.where((d.dates >= PRED_START) & ~np.isnan(f["anchor"].to_numpy()))[0]
    months = pd.date_range(PRED_START, d.dates[-1], freq="MS")
    return {"key": key, "d": d, "f": f, "tgt": tgt, "tgt_end": tgt_end, "tgt_date": tgt_date,
            "sids": sids, "origins": origins, "months": months}


def simple_ctx(c: dict) -> dict:
    d, f, tgt, tgt_end = c["d"], c["f"], c["tgt"], c["tgt_end"]
    n = len(d.dates)
    ax = np.column_stack([f["r5"].to_numpy(), f["r20"].to_numpy(), f["v_r7_28"].to_numpy()])
    tgt_end_max = np.nanmax(np.where(np.isnat(tgt_end), np.datetime64("1970-01-01"), tgt_end).astype("datetime64[ns]"), axis=1)
    full_known = ~np.isnan(tgt).any(axis=1)

    def ok_before(i):
        return np.where(full_known[:i] & (tgt_end_max[:i] < d.dates.values[i]) & (np.arange(i) >= 60))[0]

    def idx_at(day):
        k = d.dates.searchsorted(day, side="right") - 1
        if k < 0 or abs((d.dates[k] - day).days) > 6:
            return None
        return int(k)

    return {"tgt": tgt, "f": f, "sids": c["sids"], "idx_at": idx_at,
            "analog": {"x": ax, "doy": d.dates.dayofyear.to_numpy(), "year": d.dates.year.to_numpy(), "ok_before": ok_before}}


def run_base(key: str, only: list[str] | None = None) -> str:
    """품목 하나의 기본 모형 예측을 계산해 저장(only를 주면 그 모형만 다시 계산해 덮어쓴다)."""
    t0 = time.time()
    c = item_context(key)
    d, f = c["d"], c["f"]
    n = len(d.dates)
    path = BASE_DIR / f"base_{key}.npz"
    preds = load_base_preds(key, d, extras=()) if (only and path.exists()) else {}
    k, old = (0, {}) if only else first_change(path, d)
    s = month_start_index(d, k) if old else 0
    cc = narrow(c, s)
    ctx = simple_ctx(c)
    for mid, fn in SIMPLE.items():
        if only and mid not in only:
            continue
        P = np.full((n, len(H_ALL)), np.nan)
        for i in cc["origins"]:
            P[i] = fn(d, f, i, ctx)
        preds[mid] = P
    vf = PRICE_FEATS + VOL_FEATS
    learned = {"ridge_vol": ("ridge", vf), "lgbm_price": ("lgbm", PRICE_FEATS), "lgbm_vol": ("lgbm", vf),
               "lgbm_phase": ("lgbm", vf + phase_feats(f))}
    for mid, (kind, feats) in learned.items():
        if only and mid not in only:
            continue
        preds[mid] = learned_predictions(d, f, c["tgt"], c["tgt_end"], cc["origins"], cc["months"], kind, feats)
    preds = merge_old(preds, old, s)
    BASE_DIR.mkdir(parents=True, exist_ok=True)
    save_preds(path, preds, d)
    return f"{key} {time.time() - t0:.0f}s" + (f" (새로 {n - s}행)" if s else "")


def run_global(keys: list[str]) -> str:
    """품목 묶음 공동 LightGBM: 품목 번호를 특징으로 넣고, 매달 그 전날까지 정답이 확정된 묶음 내 사례를 모두 써서 학습."""
    import lightgbm as lgb

    t0 = time.time()
    feats = PRICE_FEATS + VOL_FEATS
    C = {k: item_context(k) for k in keys}
    preds = {k: np.full((len(C[k]["d"].dates), len(H_ALL)), np.nan) for k in keys}
    X = {k: C[k]["f"][feats].to_numpy(float) for k in keys}
    A = {k: C[k]["f"]["anchor"].to_numpy(float) for k in keys}
    months = pd.date_range(PRED_START, max(C[k]["d"].dates[-1] for k in keys), freq="MS")
    # 증분: 묶음 안 한 품목이라도 앞부분 자료가 바뀌면 그 달부터 묶음 전체를 다시 학습
    olds = {k: first_change(BASE_DIR / f"global_{k}.npz", C[k]["d"]) for k in keys}
    if all(o for _, o in olds.values()):
        firsts = [C[k]["d"].dates[month_start_index(C[k]["d"], kk)] for k, (kk, _) in olds.items()]
        m_from = min(pd.Timestamp(year=x.year, month=x.month, day=1) for x in firsts)
        months = months[months >= m_from]
    else:
        m_from = None
    for m0 in months:
        m1 = m0 + pd.offsets.MonthBegin(1)
        cutoff = np.datetime64(m0 - pd.Timedelta(days=1))
        Xs, ys = [], []
        for ki, k in enumerate(keys):
            n = len(C[k]["d"].dates)
            valid = ~np.isnan(A[k]) & (np.arange(n) >= 60)
            for j in range(len(H_ALL)):
                ok = np.where(valid & ~np.isnan(C[k]["tgt"][:, j]) & (C[k]["tgt_end"][:, j] <= cutoff))[0]
                Xs.append(np.column_stack([X[k][ok], np.full(len(ok), j), np.full(len(ok), ki)]))
                ys.append(np.log(C[k]["tgt"][ok, j] / A[k][ok]))
        Xtr = np.vstack(Xs)
        ytr = np.concatenate(ys)
        if len(ytr) < 5000:
            continue
        mdl = lgb.LGBMRegressor(
            objective="l1", n_estimators=500, learning_rate=0.04, num_leaves=31, min_child_samples=60,
            subsample=0.7, subsample_freq=1, colsample_bytree=0.8, reg_lambda=1.0, verbose=-1, n_jobs=2, **LGB_FIXED,
        ).fit(Xtr, ytr, categorical_feature=[Xtr.shape[1] - 1])
        for ki, k in enumerate(keys):
            dd = C[k]["d"].dates
            test = np.where((dd >= m0) & (dd < m1) & ~np.isnan(A[k]))[0]
            test = test[test >= 60]
            for j in range(len(H_ALL)):
                Xt = np.column_stack([X[k][test], np.full(len(test), j), np.full(len(test), ki)])
                preds[k][test, j] = A[k][test] * np.exp(mdl.predict(Xt))
    BASE_DIR.mkdir(parents=True, exist_ok=True)
    for k in keys:
        out = {"lgbm_global": preds[k]}
        if m_from is not None:
            out = merge_old(out, olds[k][1], int(C[k]["d"].dates.searchsorted(m_from)))
        save_preds(BASE_DIR / f"global_{k}.npz", out, C[k]["d"])
    return f"global {time.time() - t0:.0f}s" + (f" ({m_from:%Y-%m}부터)" if m_from is not None else "")


DAILY_H_MAX = 40  # 3순 후 마지막 거래일(최대 약 35거래일 뒤)을 덮는 범위


def run_daily(key: str, h_max: int = DAILY_H_MAX) -> str:
    """LightGBM 일별 예측 집계(bottom-up): h거래일 뒤 일별 가격(h = 1..h_max, h는 특징 변수)을 한 모델로 학습하고,
    1~10일은 해당 h의 예측치, 2·3순은 그 순에 드는 거래일 예측치(원 단위)의 평균을 쓴다(시간 계층의 상향식 집계).
    매월 1일 재학습하며, 학습 표본은 정답(h거래일 뒤 가격)의 날짜가 재학습 전날 이전인 것만 쓴다."""
    import lightgbm as lgb

    t0 = time.time()
    c = item_context(key)
    d, f = c["d"], c["f"]
    n = len(d.dates)
    X = f[PRICE_FEATS + VOL_FEATS].to_numpy(float)
    anc = f["anchor"].to_numpy(float)
    dv = d.dates.values
    valid = ~np.isnan(anc) & (np.arange(n) >= 60)
    P = np.full((n, len(H_ALL)), np.nan)
    path = BASE_DIR / f"daily_{key}.npz"
    k_, old = first_change(path, d) if h_max == DAILY_H_MAX else (0, {})
    s0 = month_start_index(d, k_) if old else 0
    for m0 in narrow(c, s0)["months"]:
        m1 = m0 + pd.offsets.MonthBegin(1)
        test = np.where((d.dates >= m0) & (d.dates < m1) & valid)[0]
        if len(test) == 0:
            continue
        cutoff = np.datetime64(m0 - pd.Timedelta(days=1))
        rows, ys, hh = [], [], []
        for h in range(1, h_max + 1):
            j = np.arange(n) + h
            ok = valid & (j < n)
            ok[ok] &= dv[j[ok]] <= cutoff
            idx = np.where(ok)[0]
            rows.append(idx)
            ys.append(np.log(d.price[idx + h] / anc[idx]))
            hh.append(np.full(len(idx), h))
        r = np.concatenate(rows)
        if len(r) < 2000:
            continue
        mdl = lgb.LGBMRegressor(objective="l1", n_estimators=400, learning_rate=0.04, num_leaves=15, min_child_samples=40,
                                subsample=0.8, subsample_freq=1, colsample_bytree=0.8, reg_lambda=1.0, verbose=-1, n_jobs=1, **LGB_FIXED)
        mdl.fit(np.column_stack([X[r], np.concatenate(hh)]), np.concatenate(ys))
        # 기준일마다 필요한 h(1~10 + 2·3순 거래일)를 한 번에 예측
        ii, hs, slots = [], [], []
        for i in test:
            need = {h: [j] for j, h in enumerate(H_DAYS)}
            for jj, k in ((10, 2), (11, 3)):
                for s in soon_steps(d.dates[i], int(c["sids"][i]), k):
                    if 1 <= s <= h_max:
                        need.setdefault(s, []).append(jj)
            for h, js in need.items():
                ii.append(i)
                hs.append(h)
                slots.append(js)
        ii = np.array(ii)
        pr = anc[ii] * np.exp(mdl.predict(np.column_stack([X[ii], np.array(hs)])))
        acc = {}
        for i, v, js in zip(ii, pr, slots):
            for j in js:
                acc.setdefault((i, j), []).append(v)
        for (i, j), vs in acc.items():
            P[i, j] = float(np.mean(vs))
    BASE_DIR.mkdir(parents=True, exist_ok=True)
    save_preds(path, merge_old({"lgbm_daily": P}, old, s0), d)
    return f"daily {key} {time.time() - t0:.0f}s" + (f" (새로 {n - s0}행)" if s0 else "")


def run_chronos(keys: list[str], size: str = "small", context: int = 512, use_log: bool = True) -> str:
    """사전학습 시계열 모형 Chronos-Bolt(Ansari et al. 2024)로 학습 없이 예측. 기준일마다 그날까지 context거래일만 넣는다."""
    import torch
    from chronos import BaseChronosPipeline

    t0 = time.time()
    torch.set_num_threads(2)
    pipe = BaseChronosPipeline.from_pretrained(f"amazon/chronos-bolt-{size}", revision=CHRONOS_REVISION.get(size),
                                               device_map="cpu", torch_dtype=torch.float32)
    steps = 45
    BASE_DIR.mkdir(parents=True, exist_ok=True)
    for k in keys:
        c = item_context(k)
        d = c["d"]
        n = len(d.dates)
        y = np.log(d.price) if use_log else d.price.astype(float)
        P = np.full((n, len(H_ALL)), np.nan)
        path = BASE_DIR / f"chronos_{k}.npz"
        k_, old = first_change(path, d) if (size == "small" and context == 512 and use_log) else (0, {})
        s = month_start_index(d, k_) if old else 0
        orig = [i for i in c["origins"] if i >= max(60, s)]
        for b in range(0, len(orig), 128):
            batch = orig[b:b + 128]
            ctxs = [torch.tensor(y[max(0, i - context + 1): i + 1], dtype=torch.float32) for i in batch]
            q, _ = pipe.predict_quantiles(ctxs, prediction_length=steps, quantile_levels=[0.5])
            med = q[:, :, 0].numpy()
            fc = np.exp(med) if use_log else med
            for r, i in enumerate(batch):
                out = list(fc[r, :10])
                for kk in (2, 3):
                    st = soon_steps(d.dates[i], c["sids"][i], kk)
                    out.append(float(np.mean(fc[r, [s_ - 1 for s_ in st]])) if st else fc[r, -1])
                P[i] = out
        save_preds(path, merge_old({"chronos": P}, old, s), d)
    return f"chronos {time.time() - t0:.0f}s"


def run_hybrid(key: str, base_model: str = "decomp", params: dict | None = None, out_dir: Path | None = None) -> str:
    """통계 모형 + 잔차 LightGBM(KREI 2026 양파 보고서의 SARIMA-XGB 하이브리드 방식):
    통계 모형(기본: 계절분해+ETS·Theta) 예측이 실제와 얼마나 어긋났는지(log 비)를 가격·반입량·작형 비중 특징으로 학습해 보정한다.
    잔차는 통계 모형 예측이 있는 2021년 이후 기준일에서만 배울 수 있어, 첫 해는 표본이 적다(그 동안은 보정 없이 통계 모형 그대로)."""
    import lightgbm as lgb

    params = params or {}
    t0 = time.time()
    c = item_context(key)
    d, f, tgt, tgt_end = c["d"], c["f"], c["tgt"], c["tgt_end"]
    n = len(d.dates)
    base = load_base_preds(key, d, extras=())[base_model]
    feats = PRICE_FEATS + VOL_FEATS + (phase_feats(f) if params.get("phase", True) else [])
    X = f[feats].to_numpy(float)
    P = base.copy()
    shrink = float(params.get("shrink", 1.0))
    out = out_dir or BASE_DIR
    plain = not params and base_model == "decomp" and out_dir is None
    k_, old = first_change(out / f"hybrid_{key}.npz", d) if plain else (0, {})
    s = month_start_index(d, k_) if old else 0
    for m0, test in _month_tests(narrow(c, s)):
        cutoff = np.datetime64(m0 - pd.Timedelta(days=1))
        Xs, ys = [], []
        for j in range(len(H_ALL)):
            ok = np.where(~np.isnan(base[:, j]) & ~np.isnan(tgt[:, j]) & (tgt_end[:, j] <= cutoff))[0]
            Xs.append(np.column_stack([X[ok], np.full(len(ok), j)]))
            ys.append(np.log(tgt[ok, j] / base[ok, j]))
        Xtr, ytr = np.vstack(Xs), np.concatenate(ys)
        if len(ytr) < int(params.get("min_rows", 1500)):
            continue
        mdl = lgb.LGBMRegressor(
            objective="l1", n_estimators=int(params.get("n_estimators", 200)), learning_rate=float(params.get("learning_rate", 0.03)),
            num_leaves=int(params.get("num_leaves", 7)), min_child_samples=60, subsample=0.8, subsample_freq=1,
            colsample_bytree=0.8, reg_lambda=5.0, verbose=-1, n_jobs=1, **LGB_FIXED,
        ).fit(Xtr, ytr)
        for j in range(len(H_ALL)):
            adj = mdl.predict(np.column_stack([X[test], np.full(len(test), j)]))
            P[test, j] = base[test, j] * np.exp(shrink * adj)
    save_preds(out / f"hybrid_{key}.npz", merge_old({"hybrid": P}, old, s), d)
    return f"hybrid {key} {time.time() - t0:.0f}s" + (f" (새로 {n - s}행)" if s else "")


def _month_tests(c):
    d, origins = c["d"], c["origins"]
    for m0 in c["months"]:
        m1 = m0 + pd.offsets.MonthBegin(1)
        test = origins[(d.dates[origins] >= m0) & (d.dates[origins] < m1)]
        if len(test):
            yield m0, test


def gate_ensemble(c, preds, ape, topk=3, window=12, shrink=0.5):
    d, tgt_end = c["d"], c["tgt_end"]
    n = len(d.dates)
    gate = np.full((n, len(H_ALL)), np.nan)
    picks_all = {}
    for m0, test in _month_tests(c):
        cutoff = np.datetime64(m0 - pd.Timedelta(days=1))
        lo_day = np.datetime64(m0 - pd.DateOffset(months=window))
        picks = []
        for j in range(len(H_ALL)):
            known = (tgt_end[:, j] <= cutoff) & (d.dates.values >= lo_day)
            scores = []
            for m in BASE_FOR_GATE:
                if m not in preds:
                    continue
                e = ape[m][known, j]
                e = e[~np.isnan(e)]
                if len(e) >= 30:
                    scores.append((float(np.mean(e)), m))
            scores.sort()
            top = scores[:topk] if scores else [(1.0, "median7")]
            w = np.array([1 / max(sc, 1e-4) for sc, _ in top])
            w = shrink * (w / w.sum()) + (1 - shrink) / len(top)
            gate[test, j] = sum(wk * preds[m][test, j] for wk, (_, m) in zip(w, top))
            picks.append([m for _, m in top])
        picks_all[str(m0.date())] = picks
    return gate, picks_all


def intervals(c, P, method="aci", coverage=0.8, window=12, gamma=0.01, group_soon=False):
    """예측 범위. fixed = 지난 window개월 오차의 분위수, aci = 적응형 conformal(Gibbs & Candès 2021):
    범위를 벗어난 비율이 목표보다 크면 다음 범위를 넓히고 작으면 좁힌다. 오차는 정답이 확정된 뒤에만 반영.
    group_soon: 2·3순(h=11·12)은 같은 순 정답을 공유하는 기준일들의 이탈을 묶어 평균 1회로 반영(확정이 같은 날 몰리는 군집 완화)."""
    d, tgt, tgt_end = c["d"], c["tgt"], c["tgt_end"]
    sids = c["sids"]
    L = np.full_like(P, np.nan)
    U = np.full_like(P, np.nan)
    lr = np.log(tgt / P)
    a_target = 1 - coverage
    dv = d.dates.values
    for j in range(len(H_ALL)):
        alpha = a_target
        # 정답 확정 순서로 반영하기 위한 대기열
        issued = []  # (확정일, i)
        q = 0
        order = np.argsort(tgt_end[:, j])
        known_sorted = order[~np.isnat(tgt_end[order, j])]
        grouped = group_soon and j >= 10
        pending = {}  # grouped: 순 id → [이탈 여부...]
        for m0, test in _month_tests(c):
            cutoff = np.datetime64(m0 - pd.Timedelta(days=1))
            lo_day = np.datetime64(m0 - pd.DateOffset(months=window))
            known = (tgt_end[:, j] <= cutoff) & (dv >= lo_day)
            e = lr[known, j]
            e = e[~np.isnan(e)]
            if len(e) < 30:
                continue
            for i in test:
                if method == "aci":
                    # 기준일 i 직전까지 확정된 정답으로 alpha 갱신
                    while q < len(known_sorted) and tgt_end[known_sorted[q], j] < dv[i]:
                        k = known_sorted[q]
                        q += 1
                        if np.isnan(L[k, j]) or np.isnan(tgt[k, j]):
                            continue
                        miss = 1.0 if (tgt[k, j] < L[k, j] or tgt[k, j] > U[k, j]) else 0.0
                        if grouped:
                            pending.setdefault(int(sids[k]) + (2 if j == 10 else 3), []).append(miss)
                        else:
                            alpha = float(np.clip(alpha + gamma * (a_target - miss), 0.002, 0.8))
                    if grouped and pending:
                        for gid in sorted(pending):
                            alpha = float(np.clip(alpha + gamma * (a_target - float(np.mean(pending[gid]))), 0.002, 0.8))
                        pending = {}
                    a = alpha
                else:
                    a = a_target
                ql, qh = np.quantile(e, [a / 2, 1 - a / 2])
                L[i, j] = P[i, j] * math.exp(ql)
                U[i, j] = P[i, j] * math.exp(qh)
    return L, U


def finish(key: str, gate_cfg=None, interval_cfg=None, write=True, intervals_for=None, regime_cfg=None) -> dict:
    gate_cfg = {**GATE_DEFAULT, **(gate_cfg or {})}
    interval_cfg = {**INTERVAL_DEFAULT, **(interval_cfg or {})}
    regime_cfg = {**REGIME_DEFAULT, **(regime_cfg or {})}
    c = item_context(key)
    preds = load_base_preds(key, c["d"])  # 기준일 대조 후 현재 길이로 맞춘 예측(모델 → 배열)
    for mid in list(preds):
        if mid in ("last", "median7"):
            continue
        miss = np.isnan(preds[mid]) & ~np.isnan(preds["median7"])
        preds[mid][miss] = preds["median7"][miss]
    tgt = c["tgt"]
    preds["ens_mean"] = np.nanmean(np.stack([preds[m] for m in ("median7", "ets", "lgbm_vol", "analog")]), axis=0)
    preds["ens_median"] = np.nanmedian(np.stack([preds[m] for m in SINGLE_FOR_MEDIAN if m in preds]), axis=0)
    ape = {m: np.abs(preds[m] / tgt - 1) for m in preds}
    preds["ens_gate"], gate_pick = gate_ensemble(c, preds, ape, **gate_cfg)
    # 최종 예측: 1~10일은 성과 기반 예측 조합, 2·3순은 중앙값 조합(4년 점검에서 칸별로 더 나았던 쪽, 10-15 형님 결정).
    # 요일 교대 국면(regime_flags)으로 판정된 기준일은 1~10일을 요일 기준선으로 바꾼다(10-17 재검토 R6, 형님 결정).
    # 범위는 칸마다 따로 계산하므로 최종 예측 계열 자체의 오차로 구간을 만든다.
    regime = regime_flags(c["d"], **regime_cfg)
    final = np.concatenate([preds["ens_gate"][:, :10], preds["ens_median"][:, 10:]], axis=1)
    if "dow" in preds:
        final[regime, :10] = preds["dow"][regime, :10]
    preds["ens_final"] = final
    lo, hi, cover_fixed = {}, {}, {}
    ev = c["origins"][c["d"].dates[c["origins"]] >= EVAL_START]
    for m, P in preds.items():
        if intervals_for is not None and m not in intervals_for:
            continue
        lo[m], hi[m] = intervals(c, P, **interval_cfg)
        if interval_cfg["method"] == "aci" and write:
            Lf, Uf = intervals(c, P, **{**interval_cfg, "method": "fixed"})
            T = tgt[ev]
            ok = ~np.isnan(T) & ~np.isnan(Lf[ev])
            cover_fixed[m] = [round(float(np.mean((T[ok] >= Lf[ev][ok]) & (T[ok] <= Uf[ev][ok])) * 100), 2), int(ok.sum())]
    r = {**c, "eval": ev, "preds": preds, "lo": lo, "hi": hi, "gate_pick": gate_pick, "cover_fixed": cover_fixed,
         "gate_cfg": gate_cfg, "interval_cfg": interval_cfg, "regime_cfg": regime_cfg, "regime": regime}
    if write:
        export_item(r)
    return r


def export_item(r: dict, out_dir: Path = OUT) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    d = r["d"]
    ev = r["eval"]
    tgt = r["tgt"]
    models = [m[0] for m in MODEL_INFO]

    def arr(a):
        return [[None if (x is None or not np.isfinite(x)) else int(round(x)) for x in row] for row in a]

    soon_lab = [[soon_label(int(r["sids"][i]) + 2), soon_label(int(r["sids"][i]) + 3)] for i in ev]
    item = {
        "key": r["key"],
        "name": ITEMS[r["key"]]["name"],
        "history": {
            "dates": [x.strftime("%Y-%m-%d") for x in d.dates],
            "price": [int(round(x)) for x in d.price],
            "volume": [round(float(x), 1) for x in d.volume],
        },
        "origins": [d.dates[i].strftime("%Y-%m-%d") for i in ev],
        "origin_idx": [int(i) for i in ev],
        "soon_labels": soon_lab,
        "target": arr(tgt[ev]),
        "pred": {m: arr(r["preds"][m][ev]) for m in models if m in r["preds"]},
        "lo": {m: arr(r["lo"][m][ev]) for m in models if m in r["preds"]},
        "hi": {m: arr(r["hi"][m][ev]) for m in models if m in r["preds"]},
        "gate_pick": r["gate_pick"],
        "regime": [bool(r["regime"][i]) for i in ev],  # 요일 교대 국면 판정(1~10일 최종 예측 = 요일 기준선)
        "cover_fixed": r.get("cover_fixed", {}),
        "config": {"gate": r.get("gate_cfg"), "interval": r.get("interval_cfg"), "regime": r.get("regime_cfg")},
        "removed": [x for x in (d.removed or []) if x[0] >= str((PRED_START - pd.DateOffset(months=1)).date())],
        "phase_share": {c: [None if not np.isfinite(x) else round(float(x), 3) for x in d.phase_share[c].to_numpy()] for c in d.phase_share.columns},
    }
    (out_dir / f"item_{r['key']}.json").write_text(json.dumps(item, ensure_ascii=False, separators=(",", ":")))


def write_meta(out_dir: Path = OUT, extra: dict | None = None) -> None:
    meta = {
        "items": [{"key": k, "name": ITEMS[k]["name"], "phase": bool(ITEMS[k]["phase"])} for k in ITEMS],
        "models": [{"id": a, "name": b, "group": c, "desc": e} for a, b, c, e in MODEL_INFO],
        "horizons": [f"{h}일" for h in H_DAYS] + ["2순 후", "3순 후"],
        "eval_start": str(EVAL_START.date()),
        "pred_start": str(PRED_START.date()),
        "interval": INTERVAL_DEFAULT,
        "gate": GATE_DEFAULT,
        "regime": REGIME_DEFAULT,
        "track_from": TRACK_FROM,
        "generated": pd.Timestamp.now(tz="Asia/Seoul").strftime("%Y-%m-%d %H:%M"),
        **(extra or {}),
    }
    (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))


WORKERS = int(os.environ.get("BT_WORKERS", "6"))


def _base(key):
    return run_base(key)


def main():
    args = sys.argv[1:]
    stage = "all"
    if args and args[0] == "chronos":
        print(run_chronos(list(ITEMS)), flush=True)
        return
    if args and args[0] == "daily":
        with ProcessPoolExecutor(max_workers=5) as ex:
            for r in ex.map(run_daily, args[1:] or list(ITEMS)):
                print(r, flush=True)
        return
    if args and args[0] == "hybrid":
        with ProcessPoolExecutor(max_workers=5) as ex:
            for r in ex.map(run_hybrid, list(ITEMS)):
                print(r, flush=True)
        return
    if args and args[0] in ("all", "base", "finish"):
        stage, args = args[0], args[1:]
    keys = args or list(ITEMS)
    if stage in ("all", "base"):
        with ProcessPoolExecutor(max_workers=min(WORKERS, len(keys) + len(GROUPS))) as ex:
            gs = [ex.submit(run_global, g) for g in GROUPS.values() if set(g) & set(keys)]
            futs = [ex.submit(_base, k) for k in keys]
            for fu in futs:
                print("base", fu.result(), flush=True)
            for g in gs:
                print(g.result(), flush=True)
        with ProcessPoolExecutor(max_workers=WORKERS) as ex:
            for r in ex.map(run_daily, keys):
                print(r, flush=True)
        print(run_chronos(keys), flush=True)
        with ProcessPoolExecutor(max_workers=WORKERS) as ex:
            for r in ex.map(run_hybrid, keys):
                print(r, flush=True)
    if stage in ("all", "finish"):
        with ProcessPoolExecutor(max_workers=min(WORKERS, len(keys))) as ex:
            for k, _ in zip(keys, ex.map(finish, keys)):
                print("finish", k, flush=True)
        write_meta()
    print("BACKTEST_DONE")


if __name__ == "__main__":
    main()
