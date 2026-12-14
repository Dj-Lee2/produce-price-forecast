"""1~10일 최종 규칙 대안 비교(walk-forward) — 공개 결과(results/item_*.json)만 읽는다(재학습 없음).

배경(2026-10-17 재검토): 성과 기반 조합(gate)의 1~10일 우위는 깐마늘 2025~2026 국면에서 사후 추가한 요일 기준선(dow)을
고른 효과이고, 깐마늘을 뺀 4품목은 중앙값 조합이 5년 매해 더 낫다. 규칙을 '전 기간을 보고' 고르는 대신, 해마다 그 전 연도까지의
성적만으로 고르는 walk-forward 와 사전 정의 가능한 국면 규칙을 같은 칸(모든 모델 예측·정답 있는 칸)에서 비교한다.

대안(1~10일; 2·3순은 전부 중앙값 조합으로 고정)
  R0 gate 전부(현행 ens_final)                    R1 중앙값 전부
  R2 4품목 중앙값 + 깐마늘 gate(사후 지식 — 참고용)  R3 품목별 walk-forward(Y년 규칙 = Y 이전 연도 성적으로 gate/중앙값 선택)
  R4 국면 규칙: 최근 3주 관측에서 화·목·토 가격 중앙값 / 월·수·금 가격 중앙값 의 비(작은 쪽/큰 쪽)가 문턱 미만이면 요일 기준선(dow),
     아니면 중앙값 조합 — 기준일까지 자료만 쓰는 사전 규칙(문턱 0.6/0.7/0.8 민감도)
  R5 품목별 walk-forward(R3) + 국면 규칙(R4, 0.7)
평가: 2023~2026(첫 해는 선택 근거가 없어 제외) 합산·연도별·품목별 MAPE, 현행 대비 차이.
합격 기준(재검토 E3): 합산 MAPE가 현행 R0보다 0.1%p 이상 나쁘지 않고 품목별 0.5%p 이상 악화 없음.
사용: .venv/bin/python exp_rule_walkforward.py  → results/exp_rule.json
"""
import json
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent
RES = ROOT / "results"
meta = json.loads((RES / "meta.json").read_text())
items = [x["key"] for x in meta["items"]]
models = [x["id"] for x in meta["models"]]
YEARS = ["2022", "2023", "2024", "2025", "2026"]

D = {}
for k in items:
    it = json.loads((RES / f"item_{k}.json").read_text())
    T = np.array(it["target"], float)
    P = {m: np.array(it["pred"][m], float) for m in models}
    mask = np.isfinite(T) & (T > 0) & np.logical_and.reduce([np.isfinite(P[m]) for m in models])
    mask[:, 10:] = False  # 1~10일만
    years = np.array([s[:4] for s in it["origins"]])
    h = it["history"]
    dates = np.array(h["dates"]); price = np.array(h["price"], float)
    dow = np.array([__import__("datetime").date.fromisoformat(s).weekday() for s in h["dates"]])
    D[k] = dict(T=T, P=P, mask=mask, years=years, oi=np.array(it["origin_idx"]), price=price, dow=dow, name=it["name"])


def regime_flag(k, i, weeks=3, thr=0.7):
    """기준일 i(history 인덱스)까지 최근 weeks주 관측: 화·목·토 중앙값 vs 월·수·금 중앙값, 작은/큰 < thr 이면 국면."""
    d = D[k]
    lo = max(0, i - 7 * weeks)
    sel = slice(lo + 1, i + 1)
    px, dw = d["price"][sel], d["dow"][sel]
    a = px[np.isin(dw, [1, 3, 5])]; b = px[np.isin(dw, [0, 2, 4])]
    if len(a) < 3 or len(b) < 3:
        return False
    ma, mb = np.median(a), np.median(b)
    return min(ma, mb) / max(ma, mb) < thr


def _sel2(k, sel):
    sel = np.asarray(sel)
    return D[k]["mask"] & (sel[:, None] if sel.ndim == 1 else sel)


def mape(k, pred, sel):
    ok = _sel2(k, sel)
    return float(np.mean(np.abs(pred[ok] / D[k]["T"][ok] - 1)) * 100) if ok.any() else np.nan


def ape_sum(k, pred, sel):
    ok = _sel2(k, sel)
    return float(np.sum(np.abs(pred[ok] / D[k]["T"][ok] - 1))), int(ok.sum())


def build(rule):
    """rule(k, year) -> 예측 배열(기준일×12). 반환: 품목별 배열."""
    out = {}
    for k in items:
        n = D[k]["T"].shape[0]
        A = np.full((n, 12), np.nan)
        for y in YEARS:
            sel = D[k]["years"] == y
            if sel.any():
                A[sel] = rule(k, y)[sel]
        out[k] = A
    return out


def pick_prior(k, y, by_item=True):
    """Y 이전 연도 성적으로 gate/median 선택(품목별 또는 5품목 합산)."""
    prev = D[k]["years"] < y
    if not prev.any():
        return None
    ks = [k] if by_item else items
    sc = {}
    for m in ("ens_gate", "ens_median"):
        tot = n = 0.0
        for kk in ks:
            s, c = ape_sum(kk, D[kk]["P"][m], D[kk]["years"] < y); tot += s; n += c
        sc[m] = tot / n
    return min(sc, key=sc.get)


rules = {
    "R0 gate(현행)": lambda k, y: D[k]["P"]["ens_gate"],
    "R1 median": lambda k, y: D[k]["P"]["ens_median"],
    "R2 median+garlic gate(사후)": lambda k, y: D[k]["P"]["ens_gate"] if k == "garlic" else D[k]["P"]["ens_median"],
    "R3 walk-forward 품목별": lambda k, y: D[k]["P"][pick_prior(k, y) or "ens_median"],
    "R3b walk-forward 5품목 공통": lambda k, y: D[k]["P"][pick_prior(k, y, by_item=False) or "ens_median"],
}
for thr in (0.6, 0.7, 0.8):
    def r4(k, y, thr=thr):
        d = D[k]; n = d["T"].shape[0]
        A = d["P"]["ens_median"].copy()
        flags = np.array([regime_flag(k, int(d["oi"][i]), thr=thr) for i in range(n)])
        A[flags] = d["P"]["dow"][flags]
        return A
    rules[f"R4 국면규칙(dow, thr={thr})"] = r4


def r5(k, y):
    base = D[k]["P"][pick_prior(k, y) or "ens_median"].copy()
    d = D[k]; n = d["T"].shape[0]
    flags = np.array([regime_flag(k, int(d["oi"][i]), thr=0.7) for i in range(n)])
    base[flags] = d["P"]["dow"][flags]
    return base
rules["R5 walk-forward+국면규칙(0.7)"] = r5


def r6(k, y):
    """R6: 현행 gate 유지 + 국면 규칙(0.7)만 덧붙임(깐마늘 국면에서 dow) — 기존 성과 기반 조합을 유지하는 안"""
    base = D[k]["P"]["ens_gate"].copy()
    d = D[k]; n = d["T"].shape[0]
    flags = np.array([regime_flag(k, int(d["oi"][i]), thr=0.7) for i in range(n)])
    base[flags] = d["P"]["dow"][flags]
    return base
rules["R6 gate+국면규칙(0.7)"] = r6

EV_YEARS = YEARS[1:]
report = {"eval_years": EV_YEARS, "rules": {}}
for name, rule in rules.items():
    A = build(rule)
    row = {"by_item": {}, "by_year": {}}
    tot = n = 0.0
    for k in items:
        s, c = ape_sum(k, A[k], np.isin(D[k]["years"], EV_YEARS)); tot += s; n += c
        row["by_item"][k] = round(mape(k, A[k], np.isin(D[k]["years"], EV_YEARS)), 2)
    row["pooled_2023_2026"] = round(100 * tot / n, 3)
    row["macro_2023_2026"] = round(float(np.mean(list(row["by_item"].values()))), 3)
    for y in YEARS:
        row["by_year"][y] = round(float(np.mean([mape(k, A[k], D[k]["years"] == y) for k in items])), 2)
    # 국면 규칙 발동 비율(깐마늘·그 외)
    if "국면" in name:
        thr = float(name.split("thr=")[1].rstrip(")")) if "thr=" in name else 0.7
        fl = {k: float(np.mean([regime_flag(k, int(D[k]["oi"][i]), thr=thr) for i in range(D[k]["T"].shape[0])])) * 100 for k in items}
        row["regime_share_pct"] = {k: round(v, 1) for k, v in fl.items()}
    report["rules"][name] = row

base = report["rules"]["R0 gate(현행)"]
for name, row in report["rules"].items():
    worst = max(row["by_item"][k] - base["by_item"][k] for k in items)
    row["vs_R0_pooled_pp"] = round(row["pooled_2023_2026"] - base["pooled_2023_2026"], 3)
    row["vs_R0_worst_item_pp"] = round(worst, 2)
    row["pass_E3"] = bool(row["vs_R0_pooled_pp"] <= 0.1 and worst <= 0.5)
(RES / "exp_rule.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
print(f"{'규칙':34s} {'합산':>7s} {'macro':>7s} {'vsR0':>6s} {'최악품목':>8s} 합격  연도별(2022~2026)  품목별")
for name, row in report["rules"].items():
    print(f"{name:34s} {row['pooled_2023_2026']:7.3f} {row['macro_2023_2026']:7.3f} {row['vs_R0_pooled_pp']:+6.2f} {row['vs_R0_worst_item_pp']:+8.2f} {'O' if row['pass_E3'] else 'X'}   "
          f"{[row['by_year'][y] for y in YEARS]}  {row['by_item']}" + (f"  국면비율 {row['regime_share_pct']}" if "regime_share_pct" in row else ""))
print("EXP_RULE_DONE")
