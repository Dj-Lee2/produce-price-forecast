"""친환경 농산물 소매가격(KAMIS 주간 조사, '20.4~) 증분 수집 → cache/eco/<품목>_<등급>.json

- KAMIS Open API periodEcoPriceList, 전국 평균 행만 저장. 등급 07 유기농·08 무농약.
- 응답 날짜가 MM/DD뿐이라 연도별로 나눠 요청한다(올해, 1~2월이면 지난해도). 처음이면 2020년부터 전부 받는다.
- 필요한 경우 KAMIS_PROXY 환경변수에 프록시 URL을 지정한다.
- 인증값: KAMIS_KEY_FILE 환경변수(한 줄 "<요청자id> <인증key>"). 없으면 실행을 중단한다.
종료 코드: 0 성공, 2 일부 실패, 3 전부 실패.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ECO = ROOT / "cache" / "eco"
API = "https://www.kamis.or.kr/service/price/xml.do"
PROXY = os.environ.get("KAMIS_PROXY", "")
KEY_FILE = Path(os.environ.get("KAMIS_KEY_FILE", "<KAMIS_KEY_FILE_REQUIRED>"))
KST = dt.timezone(dt.timedelta(hours=9))
RANKS = ("07", "08")
# 품목키: (부류, 품목, 품종) — eco_forecast.ECO_ITEMS와 같은 키
TARGETS = {
    "cabbage": ("200", "211", "01"), "radish": ("200", "231", "01"), "onion": ("200", "245", "00"),
    "garlic": ("200", "258", "01"), "greenonion": ("200", "246", "00"), "cabbage_head": ("200", "212", "00"),
    "carrot": ("200", "232", "00"), "potato": ("100", "152", "01"), "cucumber": ("200", "223", "02"),
    "zucchini": ("200", "224", "01"), "tomato": ("200", "225", "00"), "chili_green": ("200", "242", "00"),
    "lettuce": ("200", "214", "01"),
    "spinach": ("200", "213", "00"), "perilla": ("200", "253", "00"), "chive": ("200", "254", "00"),
    "sweetpotato": ("100", "151", "00"), "shiitake": ("300", "322", "01"),
    "cherrytomato": ("200", "422", "01"), "oyster_mushroom": ("300", "315", "00"),  # 생강은 친환경 조사가 드물어 뺌
    "broccoli": ("200", "261", "01"), "iceberg": ("200", "262", "01"), "king_oyster": ("300", "317", "00"),
    "enoki": ("300", "316", "00"), "beansprout": ("200", "265", "01"),
}


def cert() -> tuple[str, str]:
    if not os.environ.get("KAMIS_KEY_FILE"):
        raise RuntimeError("KAMIS_KEY_FILE 환경변수에 인증키 파일 경로를 지정하세요")
    i, k = KEY_FILE.read_text().split()[:2]
    return i, k


def fetch(cat, item, kind, rank, s, e, tries=3) -> tuple[dict, str | None]:
    cid, ckey = cert()
    q = urllib.parse.urlencode({"action": "periodEcoPriceList", "p_cert_key": ckey, "p_cert_id": cid, "p_returntype": "json",
                                "p_startday": s, "p_endday": e, "p_itemcategorycode": cat, "p_itemcode": item,
                                "p_kindcode": kind, "p_productrankcode": rank, "p_countrycode": "", "p_convert_kg_yn": "N"})
    last = None
    for i in range(tries):
        cmd = ["curl", "-sL", "--max-time", "120"]
        if PROXY:
            cmd += ["--proxy", PROXY]
        cmd += ["-A", "Mozilla/5.0 cost-price-forecast", f"{API}?{q}"]
        r = subprocess.run(cmd, capture_output=True, text=True)
        try:
            d = json.loads(r.stdout)["data"]
            if isinstance(d, list):  # ["001"] = 자료 없음
                return {}, None
            if str(d.get("error_code", "000")) != "000":
                raise RuntimeError(f"error_code {d.get('error_code')}")
            y = int(s[:4])
            out, unit = {}, None
            for x in d.get("item") or []:
                if x.get("countyname") != "평균":
                    continue
                p = str(x.get("price", "")).replace(",", "")
                if p in ("", "-"):
                    continue
                m, dd = map(int, x["regday"].split("/"))
                out[f"{y}-{m:02d}-{dd:02d}"] = float(p)
                unit = x.get("unit")
            return out, unit
        except Exception as ex:  # noqa: BLE001
            last = ex
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"{type(last).__name__}: {last}")


def save(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, suffix=".tmp")
    with os.fdopen(fd, "w") as fh:
        json.dump(obj, fh, ensure_ascii=False)
    os.chmod(tmp, 0o644)
    os.replace(tmp, p)


def main() -> None:
    today = dt.datetime.now(KST).date()
    end = (today - dt.timedelta(days=1)).isoformat()
    units_p = ECO / "_units.json"
    units = json.loads(units_p.read_text()) if units_p.exists() else {}
    ok = bad = new = 0
    for key, (cat, item, kind) in TARGETS.items():
        for rank in RANKS:
            f = ECO / f"{key}_{rank}.json"
            cur = json.loads(f.read_text()) if f.exists() else {}
            years = [today.year] + ([today.year - 1] if today.month <= 2 else [])
            if not cur:
                years = list(range(2020, today.year + 1))
            try:
                for y in years:
                    s = "2020-04-01" if y == 2020 else f"{y}-01-01"
                    got, unit = fetch(cat, item, kind, rank, s, min(f"{y}-12-31", end))
                    add = {k: v for k, v in got.items() if cur.get(k) != v}
                    new += len(add)
                    cur.update(add)
                    if unit:
                        units[f"{key}_{rank}"] = unit
                    time.sleep(0.5)
                save(f, dict(sorted(cur.items())))
                ok += 1
            except Exception as ex:  # noqa: BLE001
                bad += 1
                print(f"ECO fail {key}_{rank}: {ex}", flush=True)
    save(units_p, units)
    last = max((max(json.loads(p.read_text()) or [""]) for p in ECO.glob("*_0[78].json")), default="")
    print(f"ECO_COLLECT ok={ok} fail={bad} new={new} last={last}", flush=True)
    sys.exit(0 if bad == 0 else (3 if ok == 0 else 2))


if __name__ == "__main__":
    main()
