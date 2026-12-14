"""단일 품목의 거래일 가격과 순별 평균 가격 예측. 월요일부터 토요일까지 거래한다고 가정한다."""

import math
from bisect import bisect_right
from calendar import monthrange
from datetime import date, timedelta
from typing import NamedTuple

import numpy as np

H_DAYS = tuple(range(1, 11))
H_ALL = tuple(f"+{h}" for h in H_DAYS) + ("+2순", "+3순")


def soon_id(d: date) -> int:
    return d.year * 36 + (d.month - 1) * 3 + (0 if d.day <= 10 else 1 if d.day <= 20 else 2)


def soon_bounds(sid: int) -> tuple[date, date]:
    y, r = divmod(sid, 36)
    m, k = divmod(r, 3)
    start = date(year=y, month=m + 1, day=1 + 10 * k)
    if k < 2:
        end = date(year=y, month=m + 1, day=10 * (k + 1))
    else:
        end = start.replace(day=monthrange(y, m + 1)[1])
    return start, end


def soon_label(sid: int) -> str:
    y, r = divmod(sid, 36)
    m, k = divmod(r, 3)
    return f"{y}.{m+1:02d} {'상중하'[k]}순"


def future_trading_days(d0: date, n: int) -> list[date]:
    out, x = [], d0
    while len(out) < n:
        x = x + timedelta(days=1)
        if x.weekday() != 6:
            out.append(x)
    return out


def build_targets(d):
    """정답과 확정일(날짜 일련번호)을 분리한다. 미완료 순은 평가하지 않는다."""
    n = len(d.dates)
    sids = np.array([soon_id(x) for x in d.dates])
    soon_mean = {}
    for s in np.unique(sids):
        values = d.price[sids == s]
        if len(values) >= 3 and soon_bounds(int(s))[1] <= d.dates[-1]:
            soon_mean[s] = values.mean()
    tgt = np.full((n, len(H_ALL)), np.nan)
    tgt_end = np.empty(tgt.shape, dtype=int)
    calendar = d.dates + tuple(future_trading_days(d.dates[-1], 10))
    dv = np.array([day.toordinal() for day in calendar])
    for j, h in enumerate(H_DAYS):
        idx = np.arange(n) + h
        ok = idx < n
        tgt[ok, j] = d.price[idx[ok]]
        tgt_end[:, j] = dv[idx]
    for j, k in ((10, 2), (11, 3)):
        for i in range(n):
            s = sids[i] + k
            tgt_end[i, j] = soon_bounds(int(s))[1].toordinal()
            if s in soon_mean:
                tgt[i, j] = soon_mean[s]
    return tgt, tgt_end, sids


def features(price, volume):
    """유사 사례 거리에 쓰는 가격 변화와 반입량 변화. 모든 창은 현재 관측에서 끝난다."""
    anchor = np.full(len(price), np.nan)
    x = np.full((len(price), 3), np.nan)
    lp = np.log(price)
    for i in range(2, len(price)):
        anchor[i] = np.median(price[max(0, i - 6):i + 1])
        if i >= 27:
            x[i, 0] = lp[i] - lp[i - 5]
            x[i, 1] = lp[i] - lp[i - 20]
            x[i, 2] = np.log1p(volume[i-6:i+1].mean()) - np.log1p(volume[i-27:i+1].mean())
    return anchor, x


def m_last(d, i):
    return np.full(len(H_ALL), d.price[i])


def m_median7(d, i):
    return np.full(len(H_ALL), d.anchor[i])


def _past_year_ratios(d, i, years=(1,)):
    """과거 같은 시기(1년 단위 364일 전)의 기준일에서 본 이후 변화율(로그)."""
    out = []
    for y in years:
        j = d.idx_at(d.dates[i] - timedelta(days=364 * y))
        if j is None:
            continue
        tj = d.target[j]
        anc = d.anchor[j]
        if not np.isfinite(anc) or d.ends[j].max() >= d.ordinals[i]:
            continue
        out.append(np.log(tj / anc))
    return np.array(out)


def m_seasonal(d, i):
    r = _past_year_ratios(d, i, years=(1, 2, 3))
    anc = d.anchor[i]
    if len(r) == 0:
        return np.full(len(H_ALL), anc)
    return anc * np.exp(np.mean(r, axis=0))


def m_analog(d, i):
    """같은 계절의 과거 사례를 표준화 거리로 고르고 로그 변화율의 중앙값을 적용한다."""
    anc = d.anchor[i]
    a = d.analog
    cur = a["x"][i]
    if np.any(np.isnan(cur)):
        return np.full(len(H_ALL), anc)
    d0 = d.dates[i]
    cand = d.ok_before(i)
    if len(cand) < 5:
        return np.full(len(H_ALL), anc)
    doy_gap = np.abs(((a["doy"][cand] - d0.timetuple().tm_yday + 182) % 365) - 182)
    cand = cand[(doy_gap <= 45) & (a["year"][cand] < d0.year)]
    if len(cand) < 5:
        return np.full(len(H_ALL), anc)
    x = a["x"][cand]
    sd = np.nanstd(a["x"][:i], axis=0) + 1e-9
    dist = np.nansum(np.abs((x - cur) / sd), axis=1)
    order = cand[np.argsort(dist, kind="stable")]
    picked, last_used = [], []
    for j in order:  # 같은 사건이 겹치지 않게 10거래일 안쪽 후보는 하나만
        if all(abs(j - u) > 10 for u in last_used):
            picked.append(j)
            last_used.append(j)
        if len(picked) >= 20:
            break
    if len(picked) < 5:
        return np.full(len(H_ALL), anc)
    r = np.log(d.target[picked] / d.anchor[picked][:, None])
    return anc * np.exp(np.median(r, axis=0))


def m_dow(d, i):
    """최근 3주 동안의 요일별 중앙값을 각 목표 날짜에 대응시킨다."""
    lo = bisect_right(d.dates, d.dates[i] - timedelta(days=21))
    days, px = d.dates[lo: i + 1], d.price[lo: i + 1]
    weekdays = np.array([day.weekday() for day in days])
    anc = d.anchor[i]
    med = {}
    for w in range(7):
        v = px[weekdays == w]
        med[w] = float(np.median(v)) if len(v) else anc
    fut = future_trading_days(d.dates[i], 45)
    fc = np.array([med[x.weekday()] for x in fut])
    out = list(fc[:10])
    sid = int(d.sids[i])
    for k in (2, 3):
        start, end = soon_bounds(sid + k)
        out.append(np.mean([v for day, v in zip(fut, fc) if start <= day <= end]))
    return np.array(out)


def _quantile(ordered, probability):
    """월별로 한 번 정렬한 오차에서 선형 보간으로 분위수를 구한다."""
    position = (len(ordered) - 1) * probability
    lo, hi = math.floor(position), math.ceil(position)
    return ordered[lo] + (position - lo) * (ordered[hi] - ordered[lo])


class Score(NamedTuple):
    count: int
    mae: float
    mape: float


def score(actual, predicted):
    """미확정 정답만 제외한다. 예측 자체가 누락된 경우에는 실패한다."""
    y, p = np.asarray(actual, dtype=float), np.asarray(predicted, dtype=float)
    if y.shape != p.shape or not np.isfinite(p).all() or (p <= 0).any():
        raise ValueError("같은 크기의 유한한 양수 예측값이 필요합니다.")
    valid = ~np.isnan(y)
    if not valid.any():
        return Score(0, math.nan, math.nan)
    if not np.isfinite(y[valid]).all() or (y[valid] <= 0).any():
        raise ValueError("확정된 가격은 유한한 양수여야 합니다.")
    error = np.abs(y[valid] - p[valid])
    return Score(len(error), float(error.mean()), float(100 * np.mean(error / y[valid])))


class Forecaster:
    """입력은 거래일순으로 정렬한 날짜, 단가, 반입량이다."""

    def __init__(self, dates, price, volume):
        self.dates = tuple(dates)
        n = len(self.dates)
        if n < 61 or any(type(day) is not date for day in self.dates):
            raise ValueError("거래일 날짜가 61개 이상 필요합니다.")
        first = self.dates[0]
        if first.weekday() == 6 or tuple(future_trading_days(first, n - 1)) != self.dates[1:]:
            raise ValueError("일요일만 제외한 연속 거래일을 입력하세요.")
        self.price = np.array(price, dtype=float, copy=True)
        volume = np.array(volume, dtype=float, copy=True)
        for a in (self.price, volume):
            if a.shape != (n,) or not np.isfinite(a).all():
                raise ValueError("날짜마다 유한한 값이 하나씩 필요합니다.")
        if (self.price <= 0).any() or (volume < 0).any():
            raise ValueError("가격은 양수, 반입량은 0 이상이어야 합니다.")
        self.ordinals = np.array([day.toordinal() for day in self.dates])
        self.target, self.ends, self.sids = build_targets(self)
        self.anchor, x = features(self.price, volume)
        self.analog = {
            "x": x,
            "doy": np.array([day.timetuple().tm_yday for day in self.dates]),
            "year": np.array([day.year for day in self.dates]),
        }
        self.last_end = self.ends.max(axis=1)
        self.full_known = np.isfinite(self.target).all(axis=1)

    def ok_before(self, i):
        eligible = self.full_known[:i] & (self.last_end[:i] < self.ordinals[i])
        return np.where(eligible & (np.arange(i) >= 60))[0]

    def idx_at(self, day):
        k = bisect_right(self.dates, day) - 1
        if k < 0 or abs((self.dates[k] - day).days) > 6:
            return None
        return k

    def predict(self, i=None):
        """기준 거래일 i의 관측까지 사용한다. 생략하면 마지막 거래일이다."""
        if i is None:
            i = len(self.dates) - 1
        if not isinstance(i, (int, np.integer)) or not 60 <= i < len(self.dates):
            raise ValueError("61번째 거래일부터 예측할 수 있습니다.")
        return {
            "last": m_last(self, i),
            "median7": m_median7(self, i),
            "weekday": m_dow(self, i),
            "seasonal": m_seasonal(self, i),
            "analog": m_analog(self, i),
        }

    def backtest(self, count=120):
        """마지막 관측일 직전까지 count개 기준일에서 방법별·시차별 오차를 계산한다."""
        stop = len(self.dates) - 1
        if not isinstance(count, int) or not 1 <= count <= stop - 60:
            raise ValueError("평가할 기준일 수가 범위를 벗어났습니다.")
        origins = range(stop - count, stop)
        rows = [self.predict(i) for i in origins]
        actual = self.target[origins]
        report = {}
        for name in rows[0]:
            predicted = np.stack([row[name] for row in rows])
            report[name] = [score(y, p) for y, p in zip(actual.T, predicted.T)]
        return report

    def _month_tests(self):
        groups = {}
        for i, day in enumerate(self.dates):
            groups.setdefault(day.replace(day=1), []).append(i)
        yield from groups.items()

    def intervals(self, predictions, method="aci", coverage=0.8, gamma=0.01, group_soon=True):
        """최근 12개월의 확정 오차로 구간을 만든다. 계산할 수 없는 구간은 NaN이다."""
        P = np.asarray(predictions, dtype=float)
        if P.shape != self.target.shape or np.isinf(P).any() or (P <= 0).any():
            raise ValueError("각 날짜마다 양수 예측값 12개가 필요합니다. 미발행은 NaN입니다.")
        if method not in ("aci", "fixed") or not 0 < coverage < 1 or not 0 < gamma <= 1:
            raise ValueError("구간 방식 또는 조정값을 확인하세요.")
        tgt, tgt_end, sids = self.target, self.ends, self.sids
        L = np.full_like(P, np.nan)
        U = np.full_like(P, np.nan)
        lr = np.log(tgt / P)
        a_target = 1 - coverage
        dv = self.ordinals
        for j in range(len(H_ALL)):
            alpha = a_target
            q = 0
            known_sorted = np.argsort(tgt_end[:, j], kind="stable")
            grouped = group_soon and j >= 10
            pending = {}
            for m0, test in self._month_tests():
                cutoff = m0.toordinal() - 1
                lo_day = m0.replace(year=m0.year - 1).toordinal()
                known = (tgt_end[:, j] <= cutoff) & (dv >= lo_day)
                e = lr[known, j]
                e = np.sort(e[~np.isnan(e)])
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
                                rate = float(np.mean(pending[gid]))
                                alpha = float(np.clip(alpha + gamma * (a_target - rate), 0.002, 0.8))
                            pending = {}
                        a = alpha
                    else:
                        a = a_target
                    ql = _quantile(e, a / 2)
                    qh = _quantile(e, 1 - a / 2)
                    L[i, j] = P[i, j] * math.exp(ql)
                    U[i, j] = P[i, j] * math.exp(qh)
        return L, U
