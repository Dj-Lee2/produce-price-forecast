"""수집한 농넷 자료를 cache/에 합친다(별도 갱신 작업에서 호출).

입력: --incoming 폴더 + _meta.json (증분 수집기 결과)
- 받은 날(KST) 이후 날짜와 형식이 이상한 행은 버린다(정산 중 값·잘못된 값 방지).
- 바뀐 파일만 다시 쓰고 그 파일의 수정 시각을 수집 시각으로 맞춘다
  → backtest.prepare()가 '수집한 날(KST) 전날까지만' 쓰는 규칙과 맞물린다.
- 바뀐 값은 정정 원장 results/vintage/ingest-<수집시각 KST>.json에 남긴다(계열·날짜·이전값·새값).
  새 날짜(added)와 이미 있던 날짜의 값 변경(corrected)을 나눠 센다 — 농넷 값은 며칠 동안 고쳐진다.
- --only-missing: cache에 없는 날짜만 더한다(공공데이터포털 대체 수집 collect_datagokr.py 출력용 — 기존 농넷 값이 있는 날짜는 그대로 둔다;
  뒤에 농넷 값이 오면 보통 합치기가 덮어써 정정 원장에 corrected로 남는다).
- 수집 완전성: _meta.json의 계열별 ok·last·windows로 '빠진 계열'을 센다
  (실패, 마지막 날짜가 다른 계열보다 이른 것, 창 상한(MAX_WINDOWS)까지 쓴 것 = 옛 경계까지 못 받았을 수 있음).
마지막 줄: INGEST ok changed=<파일 수> new_rows=<행 수> rejected=<버린 행> series=<계열 수> data_until=<핵심 5계열 마지막 날짜 중 가장 이른 날>
          collected=<UTC> added=<새 날짜 행> corrected=<정정 행> incomplete=<빠진 계열 수> incomplete_series=<이름,…|-> source=<pi|datagokr>
종료 코드: 0 성공, 2 수집 기록 없음·형식 오류
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from collect_nongnet import CORE, PHASE, PLUS  # noqa: E402

KST = dt.timezone(dt.timedelta(hours=9))
NUM_FIELDS = ("selectDay", "selectDayWgt", "selectDayMax", "selectDayMin")
MAX_WINDOWS = 6  # pi/collect.py MAX_WINDOWS와 같게(창을 다 쓰면 옛 경계까지 못 받았을 수 있음)


def valid(k, v) -> bool:
    if not (isinstance(k, str) and len(k) == 8 and k.isdigit()) or not isinstance(v, dict):
        return False
    if str(v.get("saledate")) != k:
        return False
    for f in NUM_FIELDS:
        x = v.get(f)
        if x is not None and (isinstance(x, bool) or not isinstance(x, (int, float)) or not 0 <= x < 1e9):
            return False
    return True


def clean(v: dict) -> dict:
    def ok(b):
        if b is None:
            return True
        if isinstance(b, bool):
            return False
        if isinstance(b, (int, float)):
            return True
        return isinstance(b, str) and len(b) <= 40
    return {a: b for a, b in v.items() if isinstance(a, str) and len(a) <= 40 and ok(b)}


def save(p: Path, obj: dict, ts: float) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, suffix=".tmp")
    with os.fdopen(fd, "w") as fh:
        json.dump(obj, fh, ensure_ascii=False)
    os.chmod(tmp, 0o644)
    os.replace(tmp, p)
    os.utime(p, (ts, ts))


def last_date(cache: Path, name: str) -> str:
    ks = [k for f in (cache / name).glob("*.json") for k in json.loads(f.read_text())]
    return max(ks) if ks else ""


def nums(v) -> dict | None:
    return None if not isinstance(v, dict) else {f: v.get(f) for f in NUM_FIELDS}


def completeness(meta: dict) -> tuple[int, list[str]]:
    """빠진 계열: 실패·마지막 날짜가 가장 늦은 계열보다 이름·창 상한까지 씀. (수, 이름 목록)"""
    s = meta.get("series")
    if not isinstance(s, dict) or not s:
        return 0, []
    lasts = [str(v.get("last") or "") for v in s.values() if isinstance(v, dict)]
    top = max(lasts) if lasts else ""
    bad = []
    for name, v in s.items():
        if not isinstance(v, dict):
            bad.append(name)
            continue
        if not v.get("ok") or str(v.get("last") or "") < top or int(v.get("windows") or 0) >= MAX_WINDOWS:
            bad.append(name)
    return len(bad), bad


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--incoming", default=str(ROOT / "results" / "incoming"))
    ap.add_argument("--cache", default=str(ROOT / "cache"))
    ap.add_argument("--ledger", default="", help="정정 원장 폴더(기본: <cache 상위>/results/vintage, '-'면 안 씀)")
    ap.add_argument("--only-missing", action="store_true", help="cache에 없는 날짜만 더하고 있는 날짜는 덮어쓰지 않는다(대체 출처용: 기존 농넷 값 우선)")
    ap.add_argument("--series", default="", help="이 계열만 합친다(쉼표 구분, 기본: 전부)")
    a = ap.parse_args()
    inc, cache = Path(a.incoming), Path(a.cache)
    ledger = a.ledger or str(cache.resolve().parent / "results" / "vintage")
    try:
        meta = json.loads((inc / "_meta.json").read_text())
        ca = dt.datetime.fromisoformat(meta["collected_at"])
    except Exception as e:  # noqa: BLE001
        print(f"INGEST fail meta: {e}")
        sys.exit(2)
    now = dt.datetime.now(dt.timezone.utc)
    if ca.tzinfo is None or ca > now + dt.timedelta(minutes=10):
        print(f"INGEST fail collected_at 이상: {meta.get('collected_at')}")
        sys.exit(2)
    cut = ca.astimezone(KST).strftime("%Y%m%d")
    ts = ca.timestamp()
    changed = new_rows = rejected = seen = added = corrected = 0
    changes = []
    only = {x for x in a.series.split(",") if x}
    for name in list(CORE) + list(PHASE) + list(PLUS):
        if only and name not in only:
            continue
        d = inc / name
        if not d.is_dir():
            continue
        seen += 1
        for f in sorted(d.glob("*.json")):
            y = f.stem
            if not (len(y) == 4 and y.isdigit()):
                continue
            try:
                rows = json.loads(f.read_text())
            except Exception:  # noqa: BLE001
                rejected += 1
                continue
            if not isinstance(rows, dict):
                rejected += 1
                continue
            good = {}
            for k, v in rows.items():
                if not valid(k, v) or not k.startswith(y):
                    rejected += 1
                elif k < cut:
                    good[k] = clean(v)
            dst = cache / name / f"{y}.json"
            cur = json.loads(dst.read_text()) if dst.exists() else {}
            add = {k: v for k, v in good.items() if cur.get(k) != v and not (a.only_missing and k in cur)}
            if add:
                for k in sorted(add):
                    old = cur.get(k)
                    if old is None:
                        added += 1
                    else:
                        corrected += 1
                    changes.append({"series": name, "date": k, "old": nums(old), "new": nums(add[k])})
                cur.update(add)
                save(dst, cur, ts)
                changed += 1
                new_rows += len(add)
    if seen == 0:
        print("INGEST fail 계열 폴더 없음")
        sys.exit(2)
    if changes and ledger != "-":
        led = Path(ledger)
        led.mkdir(parents=True, exist_ok=True)
        stamp = ca.astimezone(KST).strftime("%Y%m%d-%H%M%S")
        (led / f"ingest-{stamp}.json").write_text(json.dumps(
            {"collected_at": meta["collected_at"], "cut": cut, "added": added, "corrected": corrected, "changes": changes},
            ensure_ascii=False, separators=(",", ":")))
    n_bad, bad = completeness(meta)
    until = min(last_date(cache, n) for n in CORE)  # 자료 기준 날짜는 처음 5품목 기준(추가 품목은 늦어도 계산은 진행)
    print(f"INGEST ok changed={changed} new_rows={new_rows} rejected={rejected} series={seen} "
          f"data_until={until} collected={meta['collected_at']} added={added} corrected={corrected} "
          f"incomplete={n_bad} incomplete_series={','.join(bad) if bad else '-'} source={meta.get('source') or 'pi'}")


if __name__ == "__main__":
    main()
