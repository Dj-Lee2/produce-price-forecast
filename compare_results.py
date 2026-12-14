"""두 결과 폴더(results/)가 같은지 비교한다 — 재현 확인용.

사용: .venv/bin/python compare_results.py <결과 폴더 A> <결과 폴더 B>
- item_*.json: 모든 값(계산 시각 같은 칸 없음)
- meta.json: 계산 시각(generated)만 빼고
- forecast_*.csv: 두 폴더에 다 있는 파일을 바이트 단위로
- base/*.npz: 모델별 예측 원값(반올림 전 실수)을 배열 단위로(NaN끼리는 같다고 봄)
종료 코드: 0 = 전부 같음, 1 = 다른 것 있음(처음 몇 곳과 최대 차이를 출력)
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np


def diff_json(a, b, path="", out=None, limit=5):
    out = [] if out is None else out
    if len(out) >= limit:
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append(f"{path}/{k}: 한쪽에만 있음")
            else:
                diff_json(a[k], b[k], f"{path}/{k}", out, limit)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{path}: 길이 {len(a)} vs {len(b)}")
        else:
            for i, (x, y) in enumerate(zip(a, b)):
                if x != y and not (isinstance(x, float) and isinstance(y, float) and math.isnan(x) and math.isnan(y)):
                    diff_json(x, y, f"{path}[{i}]", out, limit)
                if len(out) >= limit:
                    break
    elif a != b:
        out.append(f"{path}: {a!r} vs {b!r}")
    return out


def main() -> int:
    A, B = Path(sys.argv[1]), Path(sys.argv[2])
    bad = 0
    checked = 0
    for fa in sorted(A.glob("item_*.json")) + [A / "meta.json"]:
        fb = B / fa.name
        if not fb.exists():
            print(f"없음 {fb}")
            bad += 1
            continue
        ja, jb = json.loads(fa.read_text()), json.loads(fb.read_text())
        if fa.name == "meta.json":
            ja.pop("generated", None)
            jb.pop("generated", None)
        d = diff_json(ja, jb)
        checked += 1
        if d:
            bad += 1
            print(f"다름 {fa.name}: " + " | ".join(d))
    for fa in sorted(A.glob("forecast_*.csv")):
        fb = B / fa.name
        if fb.exists():
            checked += 1
            if fa.read_bytes() != fb.read_bytes():
                bad += 1
                print(f"다름 {fa.name}")
    npk = narr = 0
    for fa in sorted((A / "base").glob("*.npz")):
        fb = B / "base" / fa.name
        if not fb.exists():
            print(f"없음 base/{fa.name}")
            bad += 1
            continue
        with np.load(fa, allow_pickle=False) as za, np.load(fb, allow_pickle=False) as zb:
            pa = {k[2:]: za[k] for k in za.files if k.startswith("m_")}
            pb = {k[2:]: zb[k] for k in zb.files if k.startswith("m_")}
        npk += 1
        for m in sorted(set(pa) | set(pb)):
            if m not in pa or m not in pb:
                print(f"다름 base/{fa.name}: 모델 {m} 한쪽에만")
                bad += 1
                continue
            x, y = np.asarray(pa[m], float), np.asarray(pb[m], float)
            narr += 1
            if x.shape != y.shape or not np.array_equal(x, y, equal_nan=True):
                bad += 1
                mx = float(np.nanmax(np.abs(x - y))) if x.shape == y.shape else float("nan")
                print(f"다름 base/{fa.name} {m}: 최대 차이 {mx:.3g}")
    print(f"비교: JSON·CSV {checked}개, 예측 원값 파일 {npk}개·배열 {narr}개 → " + ("전부 같음" if bad == 0 else f"다른 것 {bad}곳"))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
