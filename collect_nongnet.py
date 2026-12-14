"""농넷 전국도매시장 일별 평균 경락가·반입량 수집기 (공개 화면이 쓰는 조회 주소).

- 한 번 요청에 거래일 8일치가 온다(searchDate부터 거꾸로).
- (계열, 연도) 단위로 나눠 병렬로 받고, 받은 원본 JSON은 cache/에 그대로 둔다(다시 돌리면 이어 받음).
- 결과: data/raw/<계열>.csv  (date, price_kg, max, min, volume_t)
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import sys
import time
import http.client
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

BASE = "https://www.nongnet.or.kr/front/M000000259/marketInfo/getNationWideUnitList.do"
UA = "Mozilla/5.0 (X11; Linux x86_64) cost-price-forecast"


def _http_get(url: str, timeout: int = 60, headers: dict | None = None) -> bytes:
    """고정 주소 API GET(http.client). 200이 아니면 예외."""
    u = urllib.parse.urlsplit(url)
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    conn = cls(u.netloc, timeout=timeout)
    try:
        conn.request("GET", (u.path or "/") + ("?" + u.query if u.query else ""), headers=headers or {})
        r = conn.getresponse()
        body = r.read()
        if r.status != 200:
            raise RuntimeError(f"HTTP {r.status}")
        return body
    finally:
        conn.close()
ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "cache"
RAW = ROOT / "data" / "raw"

# 계열 이름: (품목코드, 품종코드, 설명)
CORE = {
    "cabbage": ("1001", "", "배추 전체"),
    "radish": ("1101", "", "무 전체"),
    "onion": ("1201", "", "양파 전체"),
    "garlic_peeled": ("1209", "120906", "깐마늘"),
    "pepper_dried": ("1207", "120701", "건고추(일반)"),
}
PHASE = {
    "cabbage_highland": ("1001", "100105", "고냉지배추"),
    "cabbage_winter": ("1001", "100104", "월동배추"),
    "cabbage_spring": ("1001", "100101", "봄배추"),
    "cabbage_autumn": ("1001", "100103", "김장(가을)배추"),
    "cabbage_summer": ("1001", "100102", "여름배추"),
    "cabbage_stored": ("1001", "100106", "저장배추"),
    "radish_highland": ("1101", "110103", "고냉지무"),
    "radish_winter": ("1101", "110112", "월동무"),
    "radish_spring": ("1101", "110101", "봄무"),
    "radish_autumn": ("1101", "110104", "가을무"),
    "radish_summer": ("1101", "110102", "여름무"),
    "radish_stored": ("1101", "110105", "저장무"),
    "onion_early": ("1201", "120108", "조생양파"),
    "onion_midlate": ("1201", "120107", "중만생양파"),
    "onion_stored": ("1201", "120103", "저장양파"),
    "onion_general": ("1201", "120101", "양파(일반)"),
    "onion_import": ("1201", "120198", "양파(수입)"),
    "garlic_peeled_namdo": ("1209", "120943", "깐마늘 남도"),
    "garlic_peeled_daeseo": ("1209", "120942", "깐마늘 대서"),
    "garlic_peeled_hanji": ("1209", "120941", "깐마늘 한지"),
    "garlic_peeled_import": ("1209", "120916", "깐마늘(수입)"),
    "pepper_dried_import": ("1207", "120798", "건고추(수입)"),
}
# 추가 품목(2026-11): 국산 주 품종 한 계열씩(backtest.ITEMS의 group plus와 같은 이름)
PLUS = {
    "greenonion": ("1202", "120201", "대파(일반)"),
    "cabbage_head": ("1004", "100401", "양배추(일반)"),
    "carrot": ("1103", "110301", "당근(일반)"),
    "potato": ("0501", "050101", "감자 수미"),
    "cucumber": ("0901", "090102", "오이 백다다기"),
    "zucchini": ("0902", "090201", "애호박"),
    "tomato": ("0803", "080301", "토마토(일반)"),
    "chili_green": ("1205", "120501", "청양고추"),
    "lettuce": ("1005", "100501", "청상추"),
    "apple": ("0601", "060103", "사과 후지"),
    # 2차
    "spinach": ("1008", "100801", "시금치(일반)"),
    "perilla": ("1011", "101101", "깻잎(일반)"),
    "chive": ("1010", "101001", "일반부추"),
    "sweetpotato": ("0502", "050201", "밤고구마"),
    "shiitake": ("1704", "170401", "표고버섯(일반)"),
    # 3차
    "scallion": ("1203", "120301", "쪽파(일반)"),
    "ginger": ("1210", "121001", "생강(일반)"),
    "paprika": ("1326", "", "파프리카 전체"),
    "cherrytomato": ("0806", "080601", "방울토마토"),
    "oyster_mushroom": ("1701", "170101", "느타리버섯(일반)"),
    # 4차
    "pear": ("0602", "060201", "배 신고"),
    "mandarin": ("0614", "", "감귤 전체"),
    # 5차
    "broccoli": ("1306", "130601", "브로콜리(일반)"),
    "iceberg": ("1301", "130103", "양상추(일반)"),
    "king_oyster": ("1711", "171101", "새송이버섯(일반)"),
    "enoki": ("1705", "", "팽이버섯 전체"),
    "beansprout": ("1016", "101601", "콩나물(일반)"),
    # 6차
    "yeolmu": ("1006", "100601", "열무(일반)"),
    "eolgari": ("1002", "100201", "얼갈이배추"),
    "minari": ("1009", "100901", "미나리(일반)"),
    "bokchoy": ("1031", "103101", "청경채(일반)"),
    "red_pepper": ("1208", "120801", "홍고추(일반)"),
}
EXTRA = {
    "pepper_all": ("1207", "", "건고추 전체"),
    "pepper_yanggeon": ("1207", "120702", "양건"),
    "garlic_all": ("1209", "", "마늘 전체"),
}


def fetch(item: str, kind: str, day: dt.date, tries: int = 4) -> list[dict]:
    q = urllib.parse.urlencode({
        "searchUnitGrade": "avg",
        "searchDate": f"{day.year}년 {day.month:02d}월 {day.day:02d}일",
        "searchSymbol1": "100000",
        "searchSymbol2": item,
        "searchSymbol3": kind,
    })
    url = f"{BASE}?{q}"
    last = None
    for i in range(tries):
        try:
            return json.loads(_http_get(url, timeout=60, headers={"User-Agent": UA}).decode("utf-8")).get("datalist", [])
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(3 * (i + 1))
    raise RuntimeError(f"fetch failed {item}/{kind} {day}: {last}")


def collect_year(name: str, item: str, kind: str, year: int, until: dt.date) -> int:
    out = CACHE / name / f"{year}.json"
    if out.exists():
        return len(json.loads(out.read_text()))
    out.parent.mkdir(parents=True, exist_ok=True)
    rows: dict[str, dict] = {}
    day = min(dt.date(year, 12, 31), until)
    start = dt.date(year, 1, 1)
    empty_streak = 0
    while day >= start:
        lst = fetch(item, kind, day)
        if not lst:
            empty_streak += 1
            day -= dt.timedelta(days=8)
            if empty_streak >= 6:  # 48일 넘게 거래 없음 → 그 해 나머지는 건너뜀(품종이 없던 시기)
                break
            continue
        empty_streak = 0
        for x in lst:
            rows[x["saledate"]] = x
        earliest = min(dt.datetime.strptime(x["saledate"], "%Y%m%d").date() for x in lst)
        nxt = earliest - dt.timedelta(days=1)
        day = nxt if nxt < day else day - dt.timedelta(days=8)
    kept = {k: v for k, v in rows.items() if k.startswith(str(year))}
    out.write_text(json.dumps(kept, ensure_ascii=False))
    return len(kept)


def write_csv(name: str) -> int:
    allrows: dict[str, dict] = {}
    for f in sorted((CACHE / name).glob("*.json")):
        allrows.update(json.loads(f.read_text()))
    RAW.mkdir(parents=True, exist_ok=True)
    with open(RAW / f"{name}.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "price_kg", "max", "min", "volume_t"])
        for k in sorted(allrows):
            x = allrows[k]
            w.writerow([f"{k[:4]}-{k[4:6]}-{k[6:]}", x.get("selectDay"), x.get("selectDayMax"),
                        x.get("selectDayMin"), x.get("selectDayWgt")])
    return len(allrows)


def main() -> None:
    which = sys.argv[1] if len(sys.argv) > 1 else "core"
    first = int(sys.argv[2]) if len(sys.argv) > 2 else 2016
    workers = int(sys.argv[3]) if len(sys.argv) > 3 else 8
    series = {"core": CORE, "phase": PHASE, "plus": PLUS, "extra": EXTRA}.get(which) or {**CORE, **PHASE, **PLUS, **EXTRA}
    until = dt.date.today()
    jobs = [(n, *series[n][:2], y) for n in series for y in range(until.year, first - 1, -1)]
    t0 = time.time()
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(collect_year, n, it, kd, y, until): (n, y) for n, it, kd, y in jobs}
        for f in as_completed(futs):
            n, y = futs[f]
            done += 1
            try:
                c = f.result()
                print(f"[{done}/{len(jobs)}] {n} {y}: {c}일  ({time.time()-t0:.0f}s)", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"[{done}/{len(jobs)}] {n} {y}: 실패 {e}", flush=True)
    for n in series:
        print(n, write_csv(n), "rows")
    print("COLLECT_DONE", which, f"{time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
