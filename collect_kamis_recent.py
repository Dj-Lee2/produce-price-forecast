"""aT 최근일자 도·소매 가격(공공데이터포털 B552845/recent/price)을 받아 품목별 요약 JSON을 만든다.

- 하루 한 번 전체(약 470행, 1쪽)를 받아 원본을 <incoming>/<받은 날 KST>.json으로 남기고(이력이 쌓인다),
  사이트 품목(backtest.ITEMS)에 맞춘 요약을 <out>(기본 results/kamis_recent.json)에 쓴다.
- 품목마다 KAMIS 품목 코드(와 품종)를 고정해 두고, 같은 구분(소매·중도매) 안에서 가장 최근 조사일 행을 고른다
  (배추 가을·고랭지처럼 작형 품종이 바뀌므로). 등급은 '상품' 우선. 조사일이 STALE_DAYS보다 오래면 비철로 보고 뺀다.
- 중도매는 단위가 kg일 때만 kg당 값으로 바꾼다(배추 10kg 망 → /10). '개·포기' 단위는 원 단위 그대로.
- 예측 계산에는 쓰지 않는다(소매·중도매가 특징은 실험에서 성적을 낮췄다). 화면 참고 정보 전용.
사용: python collect_kamis_recent.py [--out results/kamis_recent.json] [--incoming results/kamis-recent-raw]
인증키: DATAGOKR_KEY_FILE 환경변수에 로컬 인증키 파일 경로 지정(값은 출력하지 않는다)
"""
import argparse
import datetime as dt
import json
import os
import urllib.parse
import urllib.request
from pathlib import Path

KEY_FILE = os.environ.get("DATAGOKR_KEY_FILE", "")
URL = "https://apis.data.go.kr/B552845/recent/price"
STALE_DAYS = 14
# 사이트 품목 → (KAMIS 품목 코드, 소매 품종, 중도매 품종). 품종 None이면 그 품목의 최신 조사 품종.
MAP = {
    "cabbage": ("211", None, None), "radish": ("231", None, None), "onion": ("245", None, None),
    "garlic": ("258", "깐마늘(국산)", "깐마늘(대서)"), "pepper": ("241", None, None),
    "greenonion": ("246", "대파", "대파"), "cabbage_head": ("212", None, None), "carrot": ("232", "무세척(국산)", "무세척(국산)"),
    "potato": ("152", None, None), "cucumber": ("223", "가시계통", "가시계통"), "zucchini": ("224", "애호박", "애호박"),
    "tomato": ("225", None, None), "lettuce": ("214", "청", "청"), "apple": ("411", "후지", "후지"),
    "spinach": ("213", None, None), "perilla": ("253", None, None), "chive": ("254", None, None),
    "sweetpotato": ("151", None, None), "scallion": ("246", "쪽파", "쪽파"), "ginger": ("247", "국산", "국산"),
    "paprika": ("256", None, None), "cherrytomato": ("422", "방울토마토", "방울토마토"), "oyster_mushroom": ("315", "느타리버섯", "느타리버섯"),
    "pear": ("412", None, None), "mandarin": ("415", None, None), "broccoli": ("280", None, None),
    "king_oyster": ("317", None, None), "enoki": ("316", None, None), "yeolmu": ("233", None, None),
    "eolgari": ("215", None, None), "minari": ("252", None, None), "red_pepper": ("243", None, None),
}
KST = dt.timezone(dt.timedelta(hours=9))


def fetch(key: str) -> list[dict]:
    rows, page = [], 1
    while True:
        q = urllib.parse.urlencode({"serviceKey": key, "returnType": "json", "pageNo": page, "numOfRows": 1000})
        with urllib.request.urlopen(f"{URL}?{q}", timeout=60) as r:
            j = json.loads(r.read().decode("utf-8"))
        head = j["response"]["header"]
        if str(head.get("resultCode")) not in ("0", "00"):
            raise RuntimeError(f"aT recent/price: {head.get('resultMsg')}")
        body = j["response"]["body"]
        rows += body["items"]["item"] if body.get("items") else []
        if len(rows) >= int(body.get("totalCount", 0)) or page >= 20:
            return rows
        page += 1


def num(x):
    try:
        v = float(x)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def pick(rows, cd, vrty, se, today):
    c = [r for r in rows if r["item_cd"] == cd and r["se_cd"] == se and (vrty is None or r["vrty_nm"] == vrty)]
    if not c:
        return None
    c.sort(key=lambda r: (r["exmn_ymd"], r["grd_cd"] == "04"), reverse=True)
    r = c[0]
    d = dt.date(int(r["exmn_ymd"][:4]), int(r["exmn_ymd"][4:6]), int(r["exmn_ymd"][6:]))
    if (today - d).days > STALE_DAYS:
        return None
    sz = num(r["unit_sz"]) or 1
    per_kg = r["unit"].startswith("kg")
    div = sz if per_kg else 1
    unit = "kg" if per_kg else (r["unit"] if sz == 1 else f"{r['unit_sz']}{r['unit']}")
    v = lambda k: (round(num(r[k]) / div) if num(r[k]) else None)
    return {"date": d.isoformat(), "variety": r["vrty_nm"], "grade": r["grd_nm"], "unit": unit,
            "price": v("exmn_dd_prc"), "d1": v("dd1_bfr_prc"), "w1": v("ww1_bfr_prc"), "m1": v("mm1_bfr_prc"), "y1": v("yy1_bfr_prc")}


def summarize(rows, today):
    out = {}
    for key, (cd, rv, wv) in MAP.items():
        e = {"retail": pick(rows, cd, rv, "01", today), "wholesale": pick(rows, cd, wv, "02", today)}
        if e["wholesale"] and e["wholesale"]["unit"] != "kg":
            e["wholesale"] = None  # 경락가(원/kg)와 나란히 볼 수 있는 것만
        if e["retail"] or e["wholesale"]:
            out[key] = e
    return out


def main():
    ap = argparse.ArgumentParser()
    root = Path(__file__).resolve().parent
    ap.add_argument("--out", default=str(root / "results" / "kamis_recent.json"))
    ap.add_argument("--incoming", default=str(root / "results" / "kamis-recent-raw"))
    a = ap.parse_args()
    now = dt.datetime.now(KST)
    rows = fetch(Path(KEY_FILE).read_text().strip())
    inc = Path(a.incoming); inc.mkdir(parents=True, exist_ok=True)
    (inc / f"{now:%Y%m%d}.json").write_text(json.dumps(rows, ensure_ascii=False))
    items = summarize(rows, now.date())
    Path(a.out).write_text(json.dumps({"fetched": now.isoformat(timespec="minutes"), "source": "aT 도·소매 가격(KAMIS 조사)", "items": items}, ensure_ascii=False))
    print(f"kamis_recent rows={len(rows)} items={len(items)}/{len(MAP)}")


if __name__ == "__main__":
    main()
