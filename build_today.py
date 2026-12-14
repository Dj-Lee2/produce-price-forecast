"""첫 화면(가격 예측)용 작은 자료 results/today.json을 만든다.

첫 접속 때 품목별 전체 결과(item_*.json 5개, 압축 8.6MB)를 받지 않게, 첫 화면에 필요한 것만 담는다.
- 품목마다 최신 기준일 하나: 최근 BACK거래일 가격, 최종 예측·80% 예측구간, 단일 모델 예측(모델별 예측 비교), 순 이름
- 미리 계산한 정확도: app.js의 예전 horizonStats·itemStats와 같은 계산
  (비교 칸 = 정답이 확정됐고 모든 모델이 예측을 낸 칸, 고변동 = 기준일 가격 대비 변동폭 상위 20%)
- 머리글: 자료 기간, 평가 기간 안 이상치 제외 일수, 평가 기간 연도 목록
- 지난 예측(past): 그래프 구간의 날마다 그날을 10거래일 뒤로 두고 낸 최종 예측(기준일 = 그날의 10거래일 전),
  history와 같은 칸 순서. 정답[9]이 history 가격[기준일+10]과 같음을 확인(배추·깐마늘·건고추 전부 일치).
- 평년(10일 뒤 날짜가 든 순·2순·3순): 최근 5년(올해 제외) 같은 순의 물량 가중 평균 경락가 가운데 가장 높은 해와
  낮은 해를 뺀 3년 평균 — 농넷 yearAvg·KAMIS 평년과 같은 방식(배추·무·양파 원자료로 농넷 값과 ±1원 89~92% 일치 확인).
  이 사이트 자료(이상치 날 제외, 깐마늘 4품종 합산)로 계산하므로 농넷 화면 값과 다를 수 있다.
다른 화면은 그 화면을 열 때 item_*.json을 받는다.
"""
from __future__ import annotations

import bisect
import calendar
import datetime as dt
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RES = ROOT / "results"
TODAY_MODEL = "ens_final"
# app.js SINGLES와 같은 순서(모델별 예측 비교)
SINGLES = ["dow", "seasonal", "analog", "ets", "decomp", "ridge_vol", "lgbm_price", "lgbm_vol", "lgbm_phase",
           "lgbm_global", "lgbm_daily", "hybrid", "chronos"]
HZ = [(0, "1일 뒤"), (4, "5일 뒤"), (9, "10일 뒤"), (10, "2순 후"), (11, "3순 후")]
BACK = 90  # 그래프는 기준일 앞 60거래일을 쓴다
PAST_H = 10  # 지난 예측: 10거래일 뒤 예측(첫 화면 큰 제목과 같은 기간)


def build_mask(it: dict, model_ids: list[str]) -> list[list[bool]]:
    ms = [m for m in model_ids if m in it["pred"]]
    return [[t is not None and t > 0 and all(it["pred"][m][i][j] is not None for m in ms)
             for j, t in enumerate(row)] for i, row in enumerate(it["target"])]


def move_thresholds(it: dict, mask, n_h: int) -> list[float]:
    T, hp, oi = it["target"], it["history"]["price"], it["origin_idx"]
    out = []
    for j in range(n_h):
        v = sorted(abs(math.log(T[i][j] / hp[oi[i]])) for i in range(len(T)) if mask[i][j])
        out.append(v[math.floor(len(v) * 0.8)] if v else math.inf)
    return out


def horizon_stats(it: dict, mask, model: str) -> list[dict]:
    T, P, Q = it["target"], it["pred"][model], it["pred"]["median7"]
    out = []
    for j, name in HZ:
        e = w = b = 0.0
        n = 0
        for i in range(len(T)):
            if not mask[i][j]:
                continue
            t, p, q = T[i][j], P[i][j], Q[i][j]
            if t is None or p is None or q is None:
                continue
            e += abs(p / t - 1)
            w += abs(p - t)
            b += abs(q / t - 1)
            n += 1
        out.append({"name": name, "mape": (100 * e) / n, "won": w / n, "base": (100 * b) / n})
    return out


def item_stats(it: dict, mask, model: str, q: list[float]) -> dict:
    T, P, Q = it["target"], it["pred"][model], it["pred"]["median7"]
    L, U = it["lo"][model], it["hi"][model]
    hp, oi = it["history"]["price"], it["origin_idx"]
    e = eb = ew = b = 0.0
    n = nb = ch = cn = nbase = 0
    for i in range(len(T)):
        p0 = hp[oi[i]]
        for j in range(10):
            if not mask[i][j]:
                continue
            t, p = T[i][j], P[i][j]
            ae = abs(p / t - 1)
            e += ae
            n += 1
            ew += abs(p - t)
            b += abs(Q[i][j] / t - 1)
            nbase += 1
            if abs(math.log(t / p0)) >= q[j]:
                eb += ae
                nb += 1
            lo, hi = L[i][j], U[i][j]
            if lo is not None:
                cn += 1
                if lo <= t <= hi:
                    ch += 1
    return {"mape": 100 * e / n, "won": ew / n, "base": 100 * b / nbase, "big": 100 * eb / nb, "cover": 100 * ch / cn}


WAIT_K = 200  # 기다림 비교: 지금과 가장 비슷한 예측 변화율을 낸 과거 기준일 수


def wait_odds(it: dict, i: int) -> dict | None:
    """'10거래일 기다리면 지금보다 높게 받을까' 참고값(회고 백테스트).
    지금(기준일 가격) 대비 최종 예측의 10일 뒤 변화율과 가장 가까운 과거 기준일 WAIT_K개에서, 실제 10일 뒤 가격이
    기준일 가격보다 높았던 비율과 실제 변화율 분위. 요일 교대 국면(1~10일 = 요일 기준선)은 날마다 값이 번갈아 비교가 무의미해 뺀다."""
    if (it.get("regime") or [False])[i]:
        return None
    P, oi = it["history"]["price"], it["origin_idx"]
    f = it["pred"][TODAY_MODEL]
    rp, ra = [], []
    for j in range(i):
        t, p = it["target"][j][9], f[j][9]
        if t is None or p is None or (it.get("regime") or [False] * (j + 1))[j]:
            continue
        b = P[oi[j]]; rp.append(p / b - 1); ra.append(t / b - 1)
    if len(rp) < WAIT_K * 2:
        return None
    # 보정 확인: 예측 변화율 5분위별 실제 상승 비율이 대체로 커져야(차이 20%p 이상, 단계마다 5%p 넘게 줄지 않음) 보여 준다.
    order = sorted(range(len(rp)), key=lambda j: rp[j])
    up = [sum(ra[j] > 0 for j in g) / len(g) for g in (order[k * len(order) // 5:(k + 1) * len(order) // 5] for k in range(5))]
    if up[-1] - up[0] < 0.2 or any(b - a < -0.05 for a, b in zip(up, up[1:])):
        return None
    r0 = f[i][9] / P[oi[i]] - 1
    nn = sorted(range(len(rp)), key=lambda j: abs(rp[j] - r0))[:WAIT_K]
    act = sorted(ra[j] for j in nn)
    q = lambda x: act[min(len(act) - 1, int(x * len(act)))]
    return {"now": P[oi[i]], "r_pred": round(r0 * 100, 1), "n": WAIT_K, "p_higher": round(100 * sum(a > 0 for a in act) / len(act)),
            "med": round(q(.5) * 100, 1), "q10": round(q(.1) * 100), "q90": round(q(.9) * 100)}


def soon_span(y: int, m: int, k: int) -> tuple[str, str]:
    a = dt.date(y, m, 1 + 10 * k)
    b = dt.date(y, m, 10 * (k + 1)) if k < 2 else dt.date(y, m, calendar.monthrange(y, m)[1])
    return a.isoformat(), b.isoformat()


def normal_price(h: dict, y: int, m: int, k: int) -> float | None:
    """y년 m월 k순(0 상·1 중·2 하)의 평년: 최근 5년(올해 제외) 그 순의 물량 가중 평균 중 최고·최저 해를 뺀 3년 평균"""
    D, Pr, V = h["dates"], h["price"], h["volume"]
    vals = []
    for back in range(1, 6):
        a, b = soon_span(y - back, m, k)
        i, j = bisect.bisect_left(D, a), bisect.bisect_right(D, b)
        w = [(p, v) for p, v in zip(Pr[i:j], V[i:j]) if p and v and p > 0 and v > 0]
        if not w:
            return None
        vals.append(sum(p * v for p, v in w) / sum(v for _, v in w))
    vals.sort()
    return sum(vals[1:4]) / 3


def tenth_trading_day(origin: str) -> dt.date:
    """backtest.future_trading_days와 같은 달력(일요일·시장 휴장일 제외): 기준일 뒤 10번째 거래일"""
    import sys
    sys.path.insert(0, str(ROOT))
    from backtest import future_trading_days
    import pandas as pd
    return future_trading_days(pd.Timestamp(origin), 10)[-1].date()


def soon_label(y: int, m: int, k: int) -> str:
    return f"{y}.{m:02d} {'상중하'[k]}순"


def main() -> None:
    meta = json.loads((RES / "meta.json").read_text())
    model_ids = [m["id"] for m in meta["models"]]
    items, years, removed, starts, ends = [], set(), 0, [], []
    for x in meta["items"]:
        it = json.loads((RES / ("item_" + x["key"] + ".json")).read_text())
        mask = build_mask(it, model_ids)
        q = move_thresholds(it, mask, len(meta["horizons"]))
        i = len(it["origins"]) - 1
        hi0 = it["origin_idx"][i]
        a = max(0, hi0 - BACK)
        h = it["history"]
        years.update(d[:4] for d in it["origins"])
        removed += sum(1 for r in it.get("removed", []) if r[0] >= meta["eval_start"])
        starts.append(h["dates"][0])
        ends.append(h["dates"][-1])
        pred = {m: [it["pred"][m][i]] for m in [TODAY_MODEL] + SINGLES if m in it["pred"]}
        d10 = tenth_trading_day(it["origins"][i])
        slots = [(d10.year, d10.month, 0 if d10.day <= 10 else 1 if d10.day <= 20 else 2)]
        for lab in it["soon_labels"][i]:
            ym, sname = lab.split(" ")
            yy, mm = map(int, ym.split("."))
            slots.append((yy, mm, "상중하".index(sname[0])))
        normal = [{"label": soon_label(*sl), "value": normal_price(h, *sl)} for sl in slots]
        o2i = {o: n for n, o in enumerate(it["origin_idx"])}
        past = [it["pred"][TODAY_MODEL][o2i[kk - PAST_H]][PAST_H - 1] if (kk - PAST_H) in o2i else None for kk in range(a, hi0 + 1)]
        items.append({
            "key": it["key"], "name": it["name"],
            "history": {"dates": h["dates"][a:hi0 + 1], "price": h["price"][a:hi0 + 1]},
            "origins": [it["origins"][i]], "origin_idx": [hi0 - a], "soon_labels": [it["soon_labels"][i]],
            "target": [it["target"][i]], "pred": pred,
            "lo": {TODAY_MODEL: [it["lo"][TODAY_MODEL][i]]}, "hi": {TODAY_MODEL: [it["hi"][TODAY_MODEL][i]]},
            "stats": {"hz": horizon_stats(it, mask, TODAY_MODEL), "item": item_stats(it, mask, TODAY_MODEL, q)},
            "normal": normal,
            "past": {"h": PAST_H, "pred": past},
            "regime": bool((it.get("regime") or [False])[i]),  # 요일 교대 국면: 1~10일 최종 예측 = 요일 기준선
            "wait": wait_odds(it, i),
        })
    out = {"generated": meta["generated"], "header": {"start": min(starts), "end": max(ends), "removed": removed},
           "years": sorted(years), "items": items}
    p = RES / "today.json"
    p.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    print(f"today.json {p.stat().st_size} bytes, items {len(items)}, data end {out['header']['end']}")


if __name__ == "__main__":
    main()
