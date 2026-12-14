"""실측 성적표 — 집계 시작일(TRACK_FROM)부터 매일 '발표한' 최종 예측을 나중에 들어온 실제 경락가와 맞춰 본다(회고 백테스트가 아닌 실제 검증).

입력
  results/issued/issued-*.json : export_forecast.py가 발표 때마다 남긴 기록(품목별 기준일·12칸 예측·구간). 같은 (품목, 기준일)이 여러 번
                                 발표됐으면 **첫 발표**를 쓴다(뒤 발표는 정정 자료로 다시 계산한 것).
  results/forecast_*.csv       : issued 기록이 없던 10-16~10-21 발표분(기준일은 그 품목의 첫 예측일 전 거래일로 추정, from_csv 표시)
  cache/                       : 실제 경락가(backtest.prepare — 이상치 제외·받은 날 제외 규칙 그대로)
출력 results/track.json
  items[key]: origins[{origin, issued, from_csv, regime, rows[{h, label, date|soon, pred, lo, hi, actual, ape, inside, base}]}],
              summary{n_scored, n_pending, mape_short, mape_mid, cover_short, cover_mid, base_short, base_mid, by_h[...]}
  total: 5품목 합산 요약. 기준선(base) = 기준일 직전 7거래일 중앙값(화면의 기준선과 같음).
사용: .venv/bin/python build_track.py
"""
import csv
import datetime as dt
import glob
import json
from pathlib import Path

import numpy as np
import pandas as pd

import backtest as B

ROOT = Path(__file__).resolve().parent
RES = ROOT / "results"
TRACK_FROM = pd.Timestamp(B.TRACK_FROM)
NAME2KEY = {v["name"]: k for k, v in B.ITEMS.items()}


def load_issued():
    """(key, origin) -> 발표 기록(첫 발표 우선)."""
    out = {}
    for f in sorted(glob.glob(str(RES / "issued" / "issued-*.json"))):
        j = json.load(open(f))
        for key, it in j["items"].items():
            k = (key, it["origin"])
            if k not in out:
                out[k] = {"origin": it["origin"], "issued": j["generated"][:16], "from_csv": False, "regime": it.get("regime", False), "labels": it["labels"], "pred": it["pred"], "lo": it["lo"], "hi": it["hi"]}
    return out


def load_csv_fallback(out, data):
    """issued 기록이 없는 옛 CSV(10-16~): 품목별 첫 예측일의 직전 거래일을 기준일로 추정."""
    for f in sorted(glob.glob(str(RES / "forecast_*.csv"))):
        gen = dt.datetime.fromtimestamp(Path(f).stat().st_mtime, dt.timezone(dt.timedelta(hours=9)))
        by = {}
        for r in csv.DictReader(open(f, encoding="utf-8")):
            key = NAME2KEY.get(r["item"])
            if key: by.setdefault(key, []).append(r)
        for key, rows in by.items():
            if len(rows) != 12: continue
            first = pd.Timestamp(rows[0]["date"])
            dates = data[key].dates
            k = dates.searchsorted(first) - 1
            if k < 0: continue
            origin = dates[k].strftime("%Y-%m-%d")
            if pd.Timestamp(origin) < TRACK_FROM - pd.Timedelta(days=1): continue  # 집계 시작 전 발표는 제외(10-16 기준일 = 첫 집계 대상)
            kk = (key, origin)
            if kk in out: continue
            out[kk] = {"origin": origin, "issued": gen.strftime("%Y-%m-%dT%H:%M"), "from_csv": True, "regime": False,
                       "labels": [r["date"] for r in rows], "pred": [float(r["prediction"]) for r in rows], "lo": [float(r["lower"]) for r in rows], "hi": [float(r["upper"]) for r in rows]}
    return out


def soon_actual(d, label, data_until):
    """'YYYY.MM 상순' 순 평균 실제(그 순의 거래일 동일가중, 순이 끝나고 자료가 다 들어온 뒤에만)."""
    ym, part = label.split(" ")
    y, m = int(ym[:4]), int(ym[5:7]); k = "상중하".index(part[0])
    sid = y * 36 + (m - 1) * 3 + k
    a, b = B.soon_bounds(sid)
    if b > data_until: return None, (a, b)
    m_ = (d.dates >= a) & (d.dates <= b)
    return (float(np.mean(d.price[m_])) if m_.any() else None), (a, b)


def summ(rs):
    """채점된 칸 목록 → 요약(1~10일·2·3순 MAPE, 기준선 MAPE, 포함률, 기간별)."""
    s = [r for r in rs if r["h"] <= 10]; m = [r for r in rs if r["h"] > 10]
    f = lambda xs, key: (round(float(np.mean([x[key] for x in xs])), 2) if xs else None)
    cov = lambda xs: (round(100 * float(np.mean([x["inside"] for x in xs])), 1) if xs else None)
    return {"n_scored": len(rs), "n_short": len(s), "n_mid": len(m), "mape_short": f(s, "ape"), "base_short": f(s, "base_ape"), "cover_short": cov(s),
            "mape_mid": f(m, "ape"), "base_mid": f(m, "base_ape"), "cover_mid": cov(m),
            "by_h": [{"h": h, "n": len(g), "mape": f(g, "ape"), "base": f(g, "base_ape"), "cover": cov(g)} for h in range(1, 13) for g in [[x for x in rs if x["h"] == h]]]}


def main():
    data = {key: B.prepare(key) for key in B.ITEMS}
    issued = load_csv_fallback(load_issued(), data)
    track = {"generated": dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).isoformat(timespec="minutes"), "track_from": B.TRACK_FROM, "items": {}, "total": {}}
    tot_rows = []
    for key in B.ITEMS:
        d = data[key]; p = pd.Series(d.price, index=d.dates); data_until = d.dates[-1]
        origins = []
        for (k, o), rec in sorted(issued.items(), key=lambda x: x[0][1]):
            if k != key: continue
            oi = d.dates.searchsorted(pd.Timestamp(o))
            if oi >= len(d.dates) or d.dates[oi] != pd.Timestamp(o): continue
            base = float(np.median(d.price[max(0, oi - 6):oi + 1]))  # 직전 7거래일 중앙값(기준일 포함)
            rows = []
            for j, lab in enumerate(rec["labels"]):
                pred, lo, hi = rec["pred"][j], rec["lo"][j], rec["hi"][j]
                if j < 10:
                    t = pd.Timestamp(lab)
                    if t > data_until: actual = None
                    else:
                        actual = float(p.get(t, np.nan))
                        if not np.isfinite(actual):  # 그날 거래가 없었으면(휴장·결측) 채점하지 않음
                            actual = None
                    row = {"h": j + 1, "label": lab, "date": lab}
                else:
                    actual, (a, b) = soon_actual(d, lab, data_until)
                    row = {"h": j + 1, "label": lab, "soon": [a.strftime("%Y-%m-%d"), b.strftime("%Y-%m-%d")]}
                row.update({"pred": round(pred), "lo": round(lo), "hi": round(hi), "base": round(base), "actual": None if actual is None else round(actual)})
                if actual is not None:
                    row["ape"] = round(abs(pred / actual - 1) * 100, 2); row["base_ape"] = round(abs(base / actual - 1) * 100, 2); row["inside"] = bool(lo <= actual <= hi)
                rows.append(row)
            origins.append({"origin": o, "issued": rec["issued"], "from_csv": rec["from_csv"], "regime": rec["regime"], "rows": rows})
        sc = [r for og in origins for r in og["rows"] if r.get("actual") is not None]
        pend = sum(1 for og in origins for r in og["rows"] if r.get("actual") is None)
        track["items"][key] = {"name": B.ITEMS[key]["name"], "data_until": data_until.strftime("%Y-%m-%d"), "n_origins": len(origins), "origins": origins, "summary": {**summ(sc), "n_pending": pend}}
        tot_rows += sc
    track["total"] = {**summ(tot_rows), "n_pending": sum(v["summary"]["n_pending"] for v in track["items"].values()), "n_origins": sum(v["n_origins"] for v in track["items"].values())}
    (RES / "track.json").write_text(json.dumps(track, ensure_ascii=False))
    t = track["total"]
    print(f"TRACK origins={t['n_origins']} scored={t['n_scored']} pending={t['n_pending']} short: n={t['n_short']} mape={t['mape_short']} base={t['base_short']} cover={t['cover_short']} | mid: n={t['n_mid']} mape={t['mape_mid']} cover={t['cover_mid']}")


if __name__ == "__main__":
    main()
