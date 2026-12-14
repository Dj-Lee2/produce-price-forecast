"""농넷 전국도매시장 일별 평균 경락가·반입량 증분 수집기.

- 계열마다 out/<계열>/<연도>.json의 마지막 날짜 이후만 받는다. 한 번 요청에 거래일 8일치
  (searchDate부터 거꾸로)가 오므로 보통 계열당 1번, 빈 기간이 길면 최대 MAX_WINDOWS번.
- 요청은 하나씩, 사이에 PAUSE초 쉰다(자료 제공 기관 부담 최소화). 연속 실패가 MAX_FAIL_STREAK번이면 멈춘다.
- 받은 날(KST) 값은 정산 중이라 저장하지 않는다(다음 날 다시 받는다).
- out/_meta.json: 수집 시각(UTC), 계열별 성공 여부·마지막 날짜·새로 받은 행 수·오류.
종료 코드: 0 전부 성공, 2 일부 실패, 3 전부 실패. 표준 라이브러리만 쓴다(Python 3.8+).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import http.client
import tempfile
import time
import urllib.parse
from pathlib import Path

BASE = "https://www.nongnet.or.kr/front/M000000259/marketInfo/getNationWideUnitList.do"
UA = "Mozilla/5.0 (X11; Linux) cost-price-forecast"
KST = dt.timezone(dt.timedelta(hours=9))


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
PAUSE = float(os.environ.get("NONGNET_PAUSE", "3"))
MAX_WINDOWS = 6
MAX_FAIL_STREAK = 5

# 계열 이름: (품목코드, 품종코드) — 연구실 collect_nongnet.py의 CORE + PHASE + PLUS와 같다
SERIES = {
    "cabbage": ("1001", ""),
    "radish": ("1101", ""),
    "onion": ("1201", ""),
    "garlic_peeled": ("1209", "120906"),
    "pepper_dried": ("1207", "120701"),
    "cabbage_highland": ("1001", "100105"),
    "cabbage_winter": ("1001", "100104"),
    "cabbage_spring": ("1001", "100101"),
    "cabbage_autumn": ("1001", "100103"),
    "cabbage_summer": ("1001", "100102"),
    "cabbage_stored": ("1001", "100106"),
    "radish_highland": ("1101", "110103"),
    "radish_winter": ("1101", "110112"),
    "radish_spring": ("1101", "110101"),
    "radish_autumn": ("1101", "110104"),
    "radish_summer": ("1101", "110102"),
    "radish_stored": ("1101", "110105"),
    "onion_early": ("1201", "120108"),
    "onion_midlate": ("1201", "120107"),
    "onion_stored": ("1201", "120103"),
    "onion_general": ("1201", "120101"),
    "onion_import": ("1201", "120198"),
    "garlic_peeled_namdo": ("1209", "120943"),
    "garlic_peeled_daeseo": ("1209", "120942"),
    "garlic_peeled_hanji": ("1209", "120941"),
    "garlic_peeled_import": ("1209", "120916"),
    "pepper_dried_import": ("1207", "120798"),
    # 추가 품목(2026-11) — 연구실 collect_nongnet.py의 PLUS
    "greenonion": ("1202", "120201"),
    "cabbage_head": ("1004", "100401"),
    "carrot": ("1103", "110301"),
    "potato": ("0501", "050101"),
    "cucumber": ("0901", "090102"),
    "zucchini": ("0902", "090201"),
    "tomato": ("0803", "080301"),
    "chili_green": ("1205", "120501"),
    "lettuce": ("1005", "100501"),
    "apple": ("0601", "060103"),
    "spinach": ("1008", "100801"),
    "perilla": ("1011", "101101"),
    "chive": ("1010", "101001"),
    "sweetpotato": ("0502", "050201"),
    "shiitake": ("1704", "170401"),
    "scallion": ("1203", "120301"),
    "ginger": ("1210", "121001"),
    "paprika": ("1326", ""),
    "cherrytomato": ("0806", "080601"),
    "oyster_mushroom": ("1701", "170101"),
    "pear": ("0602", "060201"),
    "mandarin": ("0614", ""),
    "broccoli": ("1306", "130601"),
    "iceberg": ("1301", "130103"),
    "king_oyster": ("1711", "171101"),
    "enoki": ("1705", ""),
    "beansprout": ("1016", "101601"),
    "yeolmu": ("1006", "100601"),
    "eolgari": ("1002", "100201"),
    "minari": ("1009", "100901"),
    "bokchoy": ("1031", "103101"),
    "red_pepper": ("1208", "120801"),
}


def fetch(item: str, kind: str, day: dt.date, tries: int = 3) -> list:
    mock = os.environ.get("NONGNET_MOCK_CACHE")
    if mock:
        return _mock_fetch(Path(mock), item, kind, day)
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
            data = json.loads(_http_get(url, timeout=60, headers={"User-Agent": UA}).decode("utf-8"))
            return data.get("datalist") or []
        except Exception as e:  # noqa: BLE001
            last = e
            if i + 1 < tries:
                time.sleep(5 * 2 ** i)
    raise RuntimeError(f"{type(last).__name__}: {last}")


def _mock_fetch(cache: Path, item: str, kind: str, day: dt.date) -> list:
    """시험용: 받아 둔 cache에서 searchDate부터 거꾸로 거래일 8일치를 돌려준다."""
    name = next(n for n, v in SERIES.items() if v == (item, kind))
    rows: dict = {}
    for f in (cache / name).glob("*.json"):
        rows.update(json.loads(f.read_text()))
    key = day.strftime("%Y%m%d")
    return [rows[k] for k in sorted((k for k in rows if k <= key), reverse=True)[:8]]


def load(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except FileNotFoundError:
        return {}


def save(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, suffix=".tmp")
    with os.fdopen(fd, "w") as fh:
        json.dump(obj, fh, ensure_ascii=False)
    os.chmod(tmp, 0o644)
    os.replace(tmp, p)


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "out")
    now = dt.datetime.now(KST)
    if os.environ.get("NONGNET_TODAY"):  # 시험용 '오늘'(KST)
        now = dt.datetime.fromisoformat(os.environ["NONGNET_TODAY"]).replace(tzinfo=KST)
    today = now.date()
    cut = today.strftime("%Y%m%d")
    meta = {"collected_at": now.astimezone(dt.timezone.utc).isoformat(timespec="seconds"),
            "kst_date": today.isoformat(), "requests": 0, "series": {}}
    streak = 0
    for name, (item, kind) in SERIES.items():
        years = {y: load(out / name / f"{y}.json") for y in (today.year - 1, today.year)}
        known = [k for d in years.values() for k in d]
        last = max(known) if known else (today - dt.timedelta(days=30)).strftime("%Y%m%d")
        got: dict = {}
        err = None
        windows = 0
        day = today
        while windows < MAX_WINDOWS:
            if streak >= MAX_FAIL_STREAK:
                err = "앞선 연속 실패로 건너뜀"
                break
            try:
                lst = fetch(item, kind, day)
                streak = 0
            except Exception as e:  # noqa: BLE001
                streak += 1
                err = str(e)[:200]
                break
            finally:
                windows += 1
                meta["requests"] += 1
                time.sleep(PAUSE)
            keys = [str(x.get("saledate", "")) for x in lst]
            for k, x in zip(keys, lst):
                if len(k) == 8 and k.isdigit() and k < cut:
                    got[k] = x
            if not keys or min(keys) <= last:
                break
            day = dt.datetime.strptime(min(keys), "%Y%m%d").date() - dt.timedelta(days=1)
        new = 0
        for y, d in years.items():
            add = {k: v for k, v in got.items() if k.startswith(str(y)) and d.get(k) != v}
            if add:
                d.update(add)
                save(out / name / f"{y}.json", d)
                new += len(add)
        allk = [k for d in years.values() for k in d]
        meta["series"][name] = {"ok": err is None, "last": max(allk) if allk else None, "new": new,
                                "windows": windows, "err": err}
    save(out / "_meta.json", meta)
    ok = sum(v["ok"] for v in meta["series"].values())
    until = max((v["last"] or "") for v in meta["series"].values())
    print(f"COLLECT ok={ok}/{len(SERIES)} requests={meta['requests']} until={until}", flush=True)
    sys.exit(0 if ok == len(SERIES) else 3 if ok == 0 else 2)


if __name__ == "__main__":
    main()
