"""마지막 기준일의 결합 예측을 date,item,prediction,lower,upper 열의 CSV로 내보낸다.

사용: .venv/bin/python export_forecast.py [모형=ens_final] [출력=results/forecast_<기준일>.csv]
- 1~10일: 거래일 날짜(YYYY-MM-DD), 2·3순: 'YYYY.MM 상순' 같은 순 이름
- 값은 results/item_*.json(finish 단계 결과)에서 읽는다.
"""
import csv
import datetime as dt
import json
import sys
from pathlib import Path

import backtest as B

ROOT = Path(__file__).resolve().parent
model = sys.argv[1] if len(sys.argv) > 1 else "ens_final"
rows = []
origin = None
issued = {"generated": dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).isoformat(timespec="seconds"), "model": model, "track_from": B.TRACK_FROM, "items": {}}
for key in B.ITEMS:
    it = json.loads((ROOT / "results" / f"item_{key}.json").read_text())
    origin = it["origins"][-1]
    d = B.prepare(key)
    days = B.future_trading_days(d.dates[-1], 10)
    P, L, U = it["pred"][model][-1], it["lo"][model][-1], it["hi"][model][-1]
    labels = [x.strftime("%Y-%m-%d") for x in days] + list(it["soon_labels"][-1])
    for lab, p, lo, hi in zip(labels, P, L, U):
        rows.append([lab, it["name"], round(p), round(lo), round(hi)])
    # 품목별 '발표한 예측' 기록(실측 성적표용): 기준일은 그 품목의 마지막 거래일. 파일 이름의 기준일은 마지막 품목 것이라 품목마다 다를 수 있다.
    issued["items"][key] = {"origin": d.dates[-1].strftime("%Y-%m-%d"), "labels": labels, "pred": [round(float(x), 1) for x in P], "lo": [round(float(x), 1) for x in L], "hi": [round(float(x), 1) for x in U], "regime": bool((it.get("regime") or [False])[-1])}
out = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "results" / f"forecast_{origin}.csv"
with out.open("w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["date", "item", "prediction", "lower", "upper"])
    w.writerows(rows)
if len(sys.argv) <= 2:  # 기본 경로로 내보낼 때만 발표 기록을 남긴다(시험·사본 출력은 제외). 같은 날 여러 번 돌아도 파일이 쌓인다(첫 발표가 성적표 기준).
    isd = ROOT / "results" / "issued"; isd.mkdir(parents=True, exist_ok=True)
    (isd / f"issued-{dt.datetime.now(dt.timezone(dt.timedelta(hours=9))):%Y%m%d-%H%M%S}.json").write_text(json.dumps(issued, ensure_ascii=False))
print(out, len(rows), "rows")
