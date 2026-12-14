"""공공데이터포털(data.go.kr) aT '전국 공영도매시장 정산정보' API로 농넷 일별 계열을 대신 받는 수집기.

농넷 자료의 대체 수집과 교차 검증에 사용한다. 출력은 표준 계열 형식을 따르므로
ingest_incoming.py가 그대로 합칠 수 있다(합치기·우선순위 연결은 별도 갱신 작업에서 정한다).

출력
  <출력폴더>/<계열>/<연도>.json : {'YYYYMMDD': 행, …} — 기존 파일이 있으면 받은 날짜만 덮어쓰고 다른 날짜는 보존
  <출력폴더>/_meta.json         : collected_at(UTC)·kst_date·requests·source('datagokr')·days(날짜별 상태)·series(계열별 ok/last/new/err)
  행 = {saledate, formatDate, selectDay(원/kg 정수), selectDayWgt(t: 1 이상 정수·1 미만 소수 1자리),
        selectDayMax·selectDayMin(행별 kg 단가의 최대·최소, 정수), source: 'datagokr'}
  농넷 파생 필드(bfDay·bfSoon·bfYear·yearAvg·…Cal·…Per)는 계산할 수 없어 넣지 않는다.
  ingest_incoming.py 형식 검사는 saledate·숫자 4필드만, backtest.prepare()는 selectDay·selectDayWgt만 읽으므로 충분하다.
  거래일인데 그 계열의 kg 거래가 없는 날은 농넷처럼 0 행(selectDay·selectDayWgt·Max·Min = 0)을 만든다.
  하루 전체(33시장 × 대분류 9)가 0건이면 휴장일이거나 아직 정산 전이므로 그날 행은 만들지 않는다(_meta days 상태 'empty').

집계(scripts/probe_katsale.py로 농넷과 대조한 방식)
  원/kg = Σtotprc ÷ Σunit_tot_qty (unit_nm == 'kg' 행만, 반올림 정수), 반입량 t = Σunit_tot_qty ÷ 1000.
  농넷 품목 4자리 = 대분류 2 + 중분류 2, 품종 6자리 끝 2자리 = 소분류(예 120942 깐마늘 대서 → 12/09/42). 품종이 ''이면 품목 전체.
  하루 호출 = 시장 33 × 대분류 9(05·06·08·09·10·11·12·13·17) = 297회(+1,000행 넘는 조합은 페이지 추가).

사용
  collect_datagokr.py out <출력폴더> [--days 3 | --from YYYY-MM-DD [--to YYYY-MM-DD]] [--max-calls 1500] [--raw-dir 폴더] [--extra]
      기본은 어제(KST)부터 거꾸로 3일(일요일 제외). 오늘(KST) 자료는 정산 전이라 받지 않는다. 최신 날짜부터 받는다.
      --raw-dir: 하루치 원자료 행을 rows_YYYY-MM-DD.json으로 저장하고, 이미 있으면 호출 없이 다시 쓴다(시험·재집계용).
      --extra: EXTRA 3계열(pepper_all·pepper_yanggeon·garlic_all)도 만든다(호출 수는 같다).
  collect_datagokr.py compare <A폴더> <B폴더> [--days 3 | --from … --to … | --all] [--price-tol 1.0] [--wgt-tol 5.0] [--json 파일]
      겹치는 날짜·계열의 가격·반입량 차이(A/B − 1, %)를 표로 찍는다. API 호출 없음.
      핵심 5계열(cabbage·radish·onion·garlic_peeled_daeseo·pepper_dried)에 허용치 초과가 있으면 종료 코드 2.
  환경변수: DATAGOKR_KEY_FILE(필수: 로컬 인증키 파일 경로), DATAGOKR_TODAY(시험용 '오늘' KST, YYYY-MM-DD).

한계(2026-10-15 대조 기준)
  - 가격은 27계열 중 18계열이 원 단위로 같고 나머지도 ±0.5% 안이지만, 반입량은 농넷보다 3~4% 적다
    (농넷에는 있고 정산 API에는 없는 거래 — 시장도매인 거래 등으로 추정). 품종 계열은 거래가 적은 날 차이가 더 크다.
  - 정산 자료는 D+1 아침에 생긴다(당일은 0건). 아침 일찍은 일부 시장만 정산된 상태일 수 있어 최근 며칠을 매번 다시 받아 덮어쓴다.
  - 농넷 쪽도 가장 최근 날짜는 값이 며칠 동안 고쳐진다(특히 품종 계열은 D+1 아침에 0이나 작은 값으로 있다가 뒤에 채워짐).
    compare에서 최근 하루의 차이가 크게 나오면 양쪽 정산 진행 정도의 차이일 수 있으니 2~3일 지난 날짜로 판단한다.
  - selectDayMax·selectDayMin은 농넷 값(단위당 최고·최저가로 보임)과 정의가 달라 맞지 않는다. 모델은 쓰지 않는 칸이다.
  - 호출 한도 10,000/일·초당 제한 → 호출 사이 0.15초, 실패 시 2초 쉬고 최대 3회, 한 번 실행 상한 --max-calls(기본 1500).
  - 역사 자료 채우기에는 쓰지 않는다(호출 수·불일치). 인증키 값은 파일에서 읽어 질의문에만 넣고 어디에도 찍지 않는다.
종료 코드(out): 0 요청한 날 전부 처리, 2 일부 날 실패·건너뜀, 3 받은 날 없음. 표준 라이브러리만 쓴다(Python 3.8+).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import sys
import tempfile
import time
import http.client
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from collect_nongnet import CORE, EXTRA, PHASE, PLUS  # noqa: E402

API = "https://apis.data.go.kr/B552845/katSale/trades"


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
KEY_FILE = os.environ.get("DATAGOKR_KEY_FILE", "")
MARKETS_FILE = ROOT / "data" / "datagokr_markets.json"
KST = dt.timezone(dt.timedelta(hours=9))
LCLSF = ("05", "06", "08", "09", "10", "11", "12", "13", "17")  # 대분류: 05 서류 · 06 과실류 · 08·09 과채류 · 10 엽경채류 · 11 근채류 · 12 조미채소류 · 13 양채류(파프리카 등) · 17 버섯류
CORE5 = ("cabbage", "radish", "onion", "garlic_peeled_daeseo", "pepper_dried")  # compare 판정 대상
PAGE = 1000
MAX_PAGES = 20
SOURCE = "datagokr"


class CallLimit(RuntimeError):
    """한 번 실행의 호출 상한에 닿음."""


# ---------------------------------------------------------------- 공통

def kst_today() -> dt.date:
    s = os.environ.get("DATAGOKR_TODAY")
    if s:
        return dt.date.fromisoformat(s)
    return dt.datetime.now(KST).date()


def pick_days(a, today: dt.date) -> list:
    """대상 날짜(일요일 제외, 어제까지), 최신 날짜부터."""
    yday = today - dt.timedelta(days=1)
    if a.date_from or a.date_to:
        start = dt.date.fromisoformat(a.date_from) if a.date_from else yday - dt.timedelta(days=30)
        end = dt.date.fromisoformat(a.date_to) if a.date_to else yday
        if end > yday:
            print(f"오늘(KST {today}) 자료는 정산 전이라 {yday}까지만 받는다", flush=True)
            end = yday
        days = []
        d = start
        while d <= end:
            if d.weekday() != 6:
                days.append(d)
            d += dt.timedelta(days=1)
    else:
        days = []
        d = yday
        while len(days) < a.days:
            if d.weekday() != 6:
                days.append(d)
            d -= dt.timedelta(days=1)
    return sorted(days, reverse=True)


def load_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except FileNotFoundError:
        return {}


def save_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, suffix=".tmp")
    with os.fdopen(fd, "w") as fh:
        json.dump(obj, fh, ensure_ascii=False)
    os.chmod(tmp, 0o644)
    os.replace(tmp, p)


def _f(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _half_up(x: float) -> int:
    return int(math.floor(x + 0.5))


def fmt_t(kg: float):
    """반입량 t — 농넷 표기: 1 이상은 정수, 1 미만은 소수 1자리(0.0이면 0)."""
    t = kg / 1000.0
    if t >= 1:
        return _half_up(t)
    r = round(t + 1e-9, 1)
    return int(r) if r in (0.0, 1.0) else r


def all_series(extra: bool = False) -> dict:
    s = dict(CORE)
    s.update(PHASE)
    s.update(PLUS)
    if extra:
        s.update(EXTRA)
    return s


# ---------------------------------------------------------------- API

class Client:
    """정산정보 API. 인증키는 파일에서 읽어 질의문자열에만 넣고 출력·오류 문구에 남기지 않는다."""

    def __init__(self, key_file: str, max_calls: int, pause: float, retries: int = 3):
        self.key_file = Path(key_file)
        self._key = None
        self.max_calls = max_calls
        self.pause = pause
        self.retries = retries
        self.calls = 0  # 보낸 요청 수(재시도 포함)

    @property
    def key(self) -> str:
        if self._key is None:
            k = self.key_file.read_text().strip()
            if not k:
                raise RuntimeError(f"인증키 파일이 비어 있음: {self.key_file}")
            self._key = k
        return self._key

    def _hide(self, s) -> str:
        s = str(s)
        return s.replace(self._key, "***") if self._key else s

    def get(self, params: dict) -> dict:
        if self.calls >= self.max_calls:
            raise CallLimit(f"호출 상한 {self.max_calls}회")
        q = {"serviceKey": self.key, "returnType": "json"}
        q.update(params)
        url = API + "?" + urllib.parse.urlencode(q)
        last = None
        for attempt in range(self.retries):
            if self.calls >= self.max_calls:
                raise CallLimit(f"호출 상한 {self.max_calls}회")
            self.calls += 1
            try:
                d = json.loads(_http_get(url, timeout=60).decode("utf-8"))
                h = d["response"]["header"]
                if str(h.get("resultCode")) not in ("0", "00"):
                    raise RuntimeError(f"API 오류 {h.get('resultCode')}: {h.get('resultMsg')}")
                time.sleep(self.pause)
                return d["response"].get("body") or {}
            except Exception as e:  # noqa: BLE001
                last = e
                if attempt + 1 < self.retries:
                    time.sleep(2.0)
        raise RuntimeError(self._hide(f"{type(last).__name__}: {last}")[:200])


def _items(body: dict) -> list:
    items = body.get("items") or {}
    if isinstance(items, dict):
        items = items.get("item") or []
    if isinstance(items, dict):
        items = [items]
    return items if isinstance(items, list) else []


def fetch_day(client: Client, day: dt.date, markets: list, raw_dir) -> tuple:
    """하루치 원자료 행 전체(시장 × 대분류). raw_dir에 rows_<날짜>.json이 있으면 호출 없이 그것을 쓴다. (행, 쓴 호출 수)"""
    f = raw_dir / f"rows_{day.isoformat()}.json" if raw_dir else None
    if f and f.exists():
        return json.loads(f.read_text()), 0
    rows = []
    c0 = client.calls
    for m in markets:
        for lc in LCLSF:
            page = 1
            while True:
                body = client.get({"numOfRows": PAGE, "pageNo": page, "cond[trd_clcln_ymd::EQ]": day.isoformat(),
                                   "cond[whsl_mrkt_cd::EQ]": m, "cond[gds_lclsf_cd::EQ]": lc})
                items = _items(body)
                rows.extend(items)
                total = int(_f(body.get("totalCount")))
                if not items or page * PAGE >= total or page >= MAX_PAGES:
                    break
                page += 1
    if f:
        save_json(f, rows)
    return rows, client.calls - c0


# ---------------------------------------------------------------- 집계

def aggregate(rows: list, item4: str, kind6: str) -> tuple:
    """(Σkg, Σ원, 행별 kg 단가 목록) — unit_nm == 'kg' 행만."""
    lc, mc = item4[:2], item4[2:]
    sc = kind6[4:] if kind6 else None
    w = p = 0.0
    unit = []
    for r in rows:
        if r.get("gds_lclsf_cd") != lc or r.get("gds_mclsf_cd") != mc or r.get("unit_nm") != "kg":
            continue
        if sc and r.get("gds_sclsf_cd") != sc:
            continue
        q, t = _f(r.get("unit_tot_qty")), _f(r.get("totprc"))
        w += q
        p += t
        if q > 0 and t > 0:
            unit.append(t / q)
    return w, p, unit


def make_row(day: dt.date, w: float, p: float, unit: list) -> dict:
    price = _half_up(p / w) if w > 0 else 0
    return {"saledate": day.strftime("%Y%m%d"), "formatDate": day.strftime("%m/%d"),
            "selectDay": max(price, 0), "selectDayWgt": fmt_t(w) if w > 0 else 0,
            "selectDayMax": _half_up(max(unit)) if unit else 0, "selectDayMin": _half_up(min(unit)) if unit else 0,
            "source": SOURCE}


# ---------------------------------------------------------------- out

def cmd_out(a) -> int:
    today = kst_today()
    days = pick_days(a, today)
    out = Path(a.out)
    series = all_series(a.extra)
    markets = [m["whsl_mrkt_cd"] for m in json.loads(Path(a.markets).read_text())]
    client = Client(a.key_file, a.max_calls, a.pause)
    raw_dir = Path(a.raw_dir) if a.raw_dir else None
    now = dt.datetime.now(dt.timezone.utc)
    meta = {"collected_at": now.isoformat(timespec="seconds"), "kst_date": today.isoformat(), "source": SOURCE,
            "requests": 0, "max_calls": a.max_calls, "days": {}, "series": {}}
    got = {name: {} for name in series}
    stop = None
    t0 = time.time()
    print(f"대상 {len(days)}일({days[-1] if days else '-'}~{days[0] if days else '-'}), 시장 {len(markets)}곳, 계열 {len(series)}개, 호출 상한 {a.max_calls}", flush=True)
    for day in days:
        info = {"status": "", "rows": 0, "markets": 0, "calls": 0}
        if stop:
            info["status"], info["err"] = "skipped", stop
            meta["days"][day.isoformat()] = info
            continue
        try:
            rows, used = fetch_day(client, day, markets, raw_dir)
        except CallLimit as e:
            info["status"], info["err"] = "failed", str(e)
            stop = f"앞선 날 실패({e})로 건너뜀"
        except Exception as e:  # noqa: BLE001
            info["status"], info["err"] = "failed", str(e)[:200]
            stop = f"앞선 날 실패로 건너뜀"
        else:
            info["rows"], info["calls"] = len(rows), used
            info["markets"] = len({r.get("whsl_mrkt_cd") for r in rows})
            if not rows:
                info["status"] = "empty"  # 휴장일이거나 아직 정산 전 → 행을 만들지 않는다
            else:
                info["status"] = "ok"
                for name, (item4, kind6, *_) in series.items():
                    got[name][day.strftime("%Y%m%d")] = make_row(day, *aggregate(rows, item4, kind6))
        meta["days"][day.isoformat()] = info
        print(f"{day} {info['status']}: 행 {info['rows']}, 시장 {info['markets']}곳, 호출 {info['calls']}"
              f"{' — ' + info['err'] if info.get('err') else ''} ({time.time() - t0:.0f}s)", flush=True)
    meta["requests"] = client.calls
    bad = [d for d, v in meta["days"].items() if v["status"] in ("failed", "skipped")]
    err = ("실패·건너뜀: " + ", ".join(sorted(bad)))[:200] if bad else None
    years = sorted({d.year for d in days})
    for name in series:
        files = {y: load_json(out / name / f"{y}.json") for y in years}
        new = 0
        for y, d in files.items():
            add = {k: v for k, v in got[name].items() if k.startswith(str(y)) and d.get(k) != v}
            if add:
                d.update(add)
                save_json(out / name / f"{y}.json", d)
                new += len(add)
        allk = [k for d in files.values() for k in d]
        meta["series"][name] = {"ok": not bad, "last": max(allk) if allk else None, "new": new, "err": err}
    save_json(out / "_meta.json", meta)
    n_ok = sum(v["status"] == "ok" for v in meta["days"].values())
    n_empty = sum(v["status"] == "empty" for v in meta["days"].values())
    until = max((v["last"] or "") for v in meta["series"].values()) if meta["series"] else ""
    print(f"COLLECT ok={len(series) if not bad else 0}/{len(series)} requests={client.calls} until={until} "
          f"days_ok={n_ok} empty={n_empty} failed={len(bad)} source={SOURCE}", flush=True)
    if not bad:
        return 0
    return 2 if n_ok else 3


# ---------------------------------------------------------------- compare

def load_dir(d: Path, years) -> dict:
    rows = {}
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        if len(f.stem) == 4 and f.stem.isdigit() and (years is None or int(f.stem) in years):
            try:
                x = json.loads(f.read_text())
            except Exception:  # noqa: BLE001
                continue
            if isinstance(x, dict):
                rows.update(x)
    return rows


def num(v, field):
    x = v.get(field) if isinstance(v, dict) else None
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def pct(x, y):
    """A/B − 1 (%). 둘 다 0이면 0, 한쪽만 없거나 0이면 None(계산 불가)."""
    if x is None or y is None:
        return None
    if y == 0:
        return 0.0 if x == 0 else None
    return (x / y - 1) * 100


def fmt(x, nd=0) -> str:
    if x is None:
        return "-"
    return f"{x:.{nd}f}" if nd else (f"{x:g}" if isinstance(x, float) and x != int(x) else f"{int(x)}")


def cmd_compare(a) -> int:
    today = kst_today()
    A, B = Path(a.a), Path(a.b)
    if a.all:
        keys, years = None, None
    else:
        days = pick_days(a, today)
        keys = {d.strftime("%Y%m%d") for d in days}
        years = {d.year for d in days}
    out = []
    for name in all_series(True):
        ra, rb = load_dir(A / name, years), load_dir(B / name, years)
        for k in sorted(set(ra) & set(rb)):
            if keys is not None and k not in keys:
                continue
            ap, bp = num(ra[k], "selectDay"), num(rb[k], "selectDay")
            aw, bw = num(ra[k], "selectDayWgt"), num(rb[k], "selectDayWgt")
            dp, dw = pct(ap, bp), pct(aw, bw)
            over = (dp is None or abs(dp) > a.price_tol) or (dw is None or abs(dw) > a.wgt_tol)
            out.append({"date": k, "series": name, "a_price": ap, "b_price": bp, "price_diff_pct": dp,
                        "a_wgt": aw, "b_wgt": bw, "wgt_diff_pct": dw, "core": name in CORE5, "exceed": over})
    out.sort(key=lambda r: (r["date"], not r["core"], r["series"]))
    print(f"A={A}  B={B}  (차이 = A/B − 1, 허용 가격 ±{a.price_tol}% · 반입 ±{a.wgt_tol}%, 핵심 5계열만 판정)")
    print(f"{'날짜':8s} {'계열':22s} {'A원/kg':>8s} {'B원/kg':>8s} {'가격차%':>7s} {'A t':>8s} {'B t':>8s} {'반입차%':>7s} 판정")
    for r in out:
        tag = ("초과" if r["exceed"] else "") + ("*" if r["core"] else "")
        print(f"{r['date']:8s} {r['series']:22s} {fmt(r['a_price']):>8s} {fmt(r['b_price']):>8s} {fmt(r['price_diff_pct'], 1):>7s} "
              f"{fmt(r['a_wgt']):>8s} {fmt(r['b_wgt']):>8s} {fmt(r['wgt_diff_pct'], 1):>7s} {tag}")
    core = [r for r in out if r["core"]]
    bad = [r for r in core if r["exceed"]]
    dps = [abs(r["price_diff_pct"]) for r in core if r["price_diff_pct"] is not None]
    dws = [abs(r["wgt_diff_pct"]) for r in core if r["wgt_diff_pct"] is not None]
    summary = {"a": str(A), "b": str(B), "dates": sorted({r["date"] for r in out}), "cells": len(out), "core_cells": len(core),
               "core_exceed": len(bad), "core_max_abs_price_pct": max(dps) if dps else None, "core_max_abs_wgt_pct": max(dws) if dws else None,
               "price_tol": a.price_tol, "wgt_tol": a.wgt_tol, "rows": out}
    print(f"겹친 칸 {len(out)}(핵심 {len(core)}), 핵심 초과 {len(bad)}, 핵심 최대 |가격차| {fmt(summary['core_max_abs_price_pct'], 2)}% · "
          f"|반입차| {fmt(summary['core_max_abs_wgt_pct'], 2)}%  (* = 핵심 5계열)")
    for r in bad:
        print(f"  초과: {r['date']} {r['series']} 가격 {fmt(r['price_diff_pct'], 1)}% 반입 {fmt(r['wgt_diff_pct'], 1)}%")
    if a.json:
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json).write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    if not out:
        print("겹치는 날짜·계열이 없음")
    return 2 if bad else 0


# ---------------------------------------------------------------- CLI

def main() -> None:
    ap = argparse.ArgumentParser(description="공공데이터포털 정산정보 API로 농넷 계열 받기 / 받은 결과 대조")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def window(p):
        p.add_argument("--days", type=int, default=3, help="어제(KST)부터 거꾸로 N일(일요일 제외), 기본 3")
        p.add_argument("--from", dest="date_from", help="YYYY-MM-DD")
        p.add_argument("--to", dest="date_to", help="YYYY-MM-DD(어제까지)")

    o = sub.add_parser("out", help="받아서 <출력폴더>/<계열>/<연도>.json + _meta.json")
    o.add_argument("out")
    window(o)
    o.add_argument("--max-calls", type=int, default=1500, help="한 번 실행 호출 상한(재시도 포함), 기본 1500")
    o.add_argument("--pause", type=float, default=0.15, help="호출 사이 쉬는 초, 기본 0.15")
    o.add_argument("--raw-dir", help="하루치 원자료 rows_YYYY-MM-DD.json 저장·재사용 폴더")
    o.add_argument("--key-file", default=KEY_FILE)
    o.add_argument("--markets", default=str(MARKETS_FILE))
    o.add_argument("--extra", action="store_true", help="EXTRA 3계열도 만든다")

    c = sub.add_parser("compare", help="A폴더와 B폴더(보통 cache)의 겹치는 날짜·계열 대조(호출 없음)")
    c.add_argument("a")
    c.add_argument("b")
    window(c)
    c.add_argument("--all", action="store_true", help="날짜 창 없이 겹치는 모든 날짜")
    c.add_argument("--price-tol", type=float, default=1.0)
    c.add_argument("--wgt-tol", type=float, default=5.0)
    c.add_argument("--json", help="요약 JSON 저장 경로")
    a = ap.parse_args()
    sys.exit(cmd_out(a) if a.cmd == "out" else cmd_compare(a))


if __name__ == "__main__":
    main()
