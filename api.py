"""직접 돌려보기 API — 모형 하나의 파라미터를 바꿔 같은 백테스트로 다시 계산하고, 기본 설정·7일 중앙값과 비교한다.

- POST /api/run  {"item":"onion","model":"analog","params":{"k":30}}  → {"job": id}
- GET  /api/job/<id>                                                  → 상태·결과
- GET  /api/schema                                                    → 화면에 그릴 파라미터 목록
계산은 한 번에 하나(대기열 최대 6), 결과는 디스크 캐시(같은 설정이면 바로). 서버 보호: nice + 스레드 1.
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import backtest as bt  # noqa: E402

ROOT = Path(__file__).resolve().parent
RUNS = bt.OUT / "runs"
RUNS.mkdir(parents=True, exist_ok=True)

# 화면에서 바꿀 수 있는 파라미터(범위는 references.md 조사 결과)
SCHEMA = {
    "median7": {"name": "기준선(N일 중앙값)", "secs": 2, "params": [
        {"key": "window", "label": "창 길이(거래일)", "type": "int", "min": 3, "max": 30, "step": 1, "default": 7},
        {"key": "agg", "label": "대표값", "type": "choice", "options": [["median", "중앙값"], ["mean", "평균"]], "default": "median"},
    ]},
    "seasonal": {"name": "계절 단순 예측", "secs": 5, "params": [
        {"key": "years", "label": "참고할 과거 연수", "type": "int", "min": 1, "max": 6, "step": 1, "default": 3},
        {"key": "agg", "label": "합치는 법", "type": "choice", "options": [["mean", "평균"], ["median", "중앙값"]], "default": "mean"},
    ]},
    "analog": {"name": "유사 사례(k-NN)", "secs": 25, "params": [
        {"key": "k", "label": "고를 사례 수 k", "type": "int", "min": 5, "max": 60, "step": 1, "default": 20},
        {"key": "season_days", "label": "계절 창(±일)", "type": "int", "min": 15, "max": 120, "step": 5, "default": 45},
        {"key": "combine", "label": "사례 결과 합치기", "type": "choice", "options": [["median", "중앙값"], ["mean", "평균"]], "default": "median"},
    ]},
    "ets": {"name": "지수평활(ETS)", "secs": 60, "params": [
        {"key": "window", "label": "학습 창(거래일)", "type": "int", "min": 60, "max": 750, "step": 10, "default": 250},
        {"key": "trend", "label": "추세", "type": "choice", "options": [["damped", "감쇠 추세"], ["add", "직선 추세"], ["none", "추세 없음"]], "default": "damped"},
    ]},
    "decomp": {"name": "계절분해+ETS·Theta", "secs": 90, "params": [
        {"key": "window", "label": "학습 창(거래일)", "type": "int", "min": 120, "max": 750, "step": 10, "default": 250},
        {"key": "smooth", "label": "계절 평활(±일)", "type": "int", "min": 3, "max": 45, "step": 1, "default": 15},
    ]},
    "ridge_vol": {"name": "릿지 회귀(가격+반입량)", "secs": 20, "params": [
        {"key": "alpha", "label": "규제 세기 alpha", "type": "float", "min": 0.01, "max": 100, "step": 0.01, "log": True, "default": 10},
        {"key": "half_life", "label": "최근 자료 가중 반감기(년, 0=없음)", "type": "float", "min": 0, "max": 5, "step": 0.5, "default": 0},
    ]},
    "lgbm_vol": {"name": "LightGBM(+반입량)", "secs": 150, "params": [
        {"key": "features", "label": "특징", "type": "choice", "options": [["price", "가격만"], ["vol", "+반입량"], ["phase", "+반입량+작형 비중"]], "default": "vol"},
        {"key": "n_estimators", "label": "나무 수", "type": "int", "min": 50, "max": 1000, "step": 50, "default": 400},
        {"key": "learning_rate", "label": "학습률", "type": "float", "min": 0.01, "max": 0.2, "step": 0.01, "default": 0.04},
        {"key": "num_leaves", "label": "잎 수", "type": "int", "min": 4, "max": 63, "step": 1, "default": 15},
        {"key": "min_child_samples", "label": "잎 최소 표본", "type": "int", "min": 5, "max": 200, "step": 5, "default": 40},
        {"key": "objective", "label": "손실", "type": "choice", "options": [["l1", "절대오차(L1)"], ["l2", "제곱오차(L2)"], ["huber", "Huber"]], "default": "l1"},
        {"key": "half_life", "label": "최근 자료 가중 반감기(년, 0=없음)", "type": "float", "min": 0, "max": 5, "step": 0.5, "default": 0},
        {"key": "refit", "label": "다시 학습", "type": "choice", "options": [["Q", "분기마다(빠름)"], ["M", "매달(기본 결과와 같음)"]], "default": "Q"},
    ]},
    "hybrid": {"name": "계절분해-LightGBM 잔차 보정", "secs": 30, "params": [
        {"key": "base_model", "label": "바탕 통계 모델", "type": "choice", "options": [["decomp", "계절분해+ETS·Theta"], ["ets", "지수평활(ETS)"]], "default": "decomp"},
        {"key": "shrink", "label": "보정 반영 비율", "type": "float", "min": 0, "max": 1, "step": 0.1, "default": 1.0},
        {"key": "phase", "label": "작형 비중 특징", "type": "choice", "options": [["on", "넣음"], ["off", "뺌"]], "default": "on"},
        {"key": "num_leaves", "label": "잎 수", "type": "int", "min": 3, "max": 31, "step": 1, "default": 7},
        {"key": "n_estimators", "label": "나무 수", "type": "int", "min": 50, "max": 600, "step": 50, "default": 200},
    ]},
    "chronos": {"name": "Chronos-Bolt(사전학습)", "secs": 40, "params": [
        {"key": "size", "label": "모델 크기", "type": "choice", "options": [["tiny", "tiny(9M)"], ["small", "small(48M)"]], "default": "small"},
        {"key": "context", "label": "넣는 과거 길이(거래일)", "type": "int", "min": 64, "max": 1024, "step": 32, "default": 512},
        {"key": "use_log", "label": "가격 변환", "type": "choice", "options": [["log", "로그"], ["raw", "그대로"]], "default": "log"},
    ]},
    "ens_gate": {"name": "성과 기반 예측 조합", "secs": 20, "params": [
        {"key": "topk", "label": "선택할 모델 수(상위 k)", "type": "int", "min": 1, "max": 8, "step": 1, "default": 3},
        {"key": "window", "label": "성적 보는 기간(개월)", "type": "int", "min": 3, "max": 24, "step": 1, "default": 12},
        {"key": "shrink", "label": "오차 가중 비율(0=균등, 1=역오차만)", "type": "float", "min": 0, "max": 1, "step": 0.1, "default": 0.5},
    ]},
    "interval": {"name": "예측구간(ACI)", "secs": 15, "model_pick": True, "params": [
        {"key": "method", "label": "방식", "type": "choice", "options": [["aci", "적응형(ACI)"], ["fixed", "고정 분위수"]], "default": "aci"},
        {"key": "coverage", "label": "목표 포함률", "type": "float", "min": 0.5, "max": 0.95, "step": 0.05, "default": 0.8},
        {"key": "window", "label": "오차 보는 기간(개월)", "type": "int", "min": 3, "max": 24, "step": 1, "default": 12},
        {"key": "gamma", "label": "적응 속도 gamma", "type": "float", "min": 0.001, "max": 0.05, "step": 0.001, "default": 0.01},
        {"key": "group_soon", "label": "2·3순 갱신 단위", "type": "choice", "options": [["soon", "같은 순 정답마다 한 번"], ["origin", "기준일마다"]], "default": "soon"},
    ]},
}


def clean_params(model: str, raw: dict) -> dict:
    spec = SCHEMA[model]["params"]
    out = {}
    for p in spec:
        v = raw.get(p["key"], p["default"])
        if p["type"] == "choice":
            ok = [o[0] for o in p["options"]]
            v = v if v in ok else p["default"]
        else:
            try:
                v = float(v)
            except (TypeError, ValueError):
                v = p["default"]
            v = min(max(v, p["min"]), p["max"])
            if p["type"] == "int":
                v = int(round(v))
        out[p["key"]] = v
    return out


def data_version() -> str:
    m = bt.OUT / "meta.json"
    return json.loads(m.read_text()).get("generated", "") if m.exists() else ""


def load_preds(item: str, d) -> dict:
    """공개 결과의 모델별 예측(base_*.npz + 보조 npz). 저장된 기준일이 현재 자료와 맞는지 backtest.load_base_preds가 확인한다."""
    return bt.load_base_preds(item, d)


def scores(c, P, ev):
    """기간별 MAPE(%) 12개 + 단기·중기 평균, 그리고 월별 단기 MAPE."""
    T = c["tgt"][ev]
    E = np.abs(P[ev] / T - 1)
    by_h = [None if np.all(np.isnan(E[:, j])) else round(float(np.nanmean(E[:, j]) * 100), 3) for j in range(E.shape[1])]
    months = pd.DatetimeIndex(c["d"].dates[ev]).to_period("M").astype(str)
    monthly = pd.Series(np.nanmean(E[:, :10], axis=1)).groupby(months.values).mean() * 100
    return {
        "by_h": by_h,
        "short": round(float(np.nanmean(E[:, :10]) * 100), 3),
        "mid": round(float(np.nanmean(E[:, 10:]) * 100), 3),
        "monthly": {k: round(float(v), 2) for k, v in monthly.items()},
    }


def run_job(spec: dict, progress) -> dict:
    item, model, params = spec["item"], spec["model"], spec["params"]
    c = bt.item_context(item)
    ev = c["origins"][c["d"].dates[c["origins"]] >= bt.EVAL_START]
    n = len(c["d"].dates)
    base = load_preds(item, c["d"])
    progress("계산 중")
    if model in ("median7", "seasonal", "analog", "ets", "decomp"):
        ctx = bt.simple_ctx(c)
        ctx["p"] = params
        fn = bt.SIMPLE[model]
        Pm = np.full((n, len(bt.H_ALL)), np.nan)
        for k, i in enumerate(ev):
            Pm[i] = fn(c["d"], c["f"], i, ctx)
            if k % 100 == 0:
                progress(f"기준일 {k}/{len(ev)}")
        default = base[model]
    elif model in ("ridge_vol", "lgbm_vol"):
        f = c["f"]
        vf = bt.PRICE_FEATS + bt.VOL_FEATS
        feats = {"price": bt.PRICE_FEATS, "vol": vf, "phase": vf + bt.phase_feats(f)}[params.get("features", "vol")]
        kind = "ridge" if model == "ridge_vol" else "lgbm"
        Pm = bt.learned_predictions(c["d"], f, c["tgt"], c["tgt_end"], c["origins"], c["months"], kind, feats, params)
        default = base[{"ridge_vol": "ridge_vol"}.get(model) or {"price": "lgbm_price", "vol": "lgbm_vol", "phase": "lgbm_phase"}[params.get("features", "vol")]]
        miss = np.isnan(Pm) & ~np.isnan(base["median7"])
        Pm[miss] = base["median7"][miss]
    elif model == "chronos":
        tmp = RUNS / f"_chronos_{os.getpid()}"
        tmp.mkdir(exist_ok=True)
        saved = bt.BASE_DIR
        try:
            bt.BASE_DIR = tmp
            bt.run_chronos([item], size=params["size"], context=params["context"], use_log=params["use_log"] == "log")
            Pm = bt.read_preds(tmp / f"chronos_{item}.npz")["preds"]["chronos"][:n]
        finally:
            bt.BASE_DIR = saved
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
        default = base["chronos"]
    elif model == "hybrid":
        tmp = RUNS / f"_hybrid_{os.getpid()}"
        tmp.mkdir(exist_ok=True)
        try:
            hp = {**params, "phase": params["phase"] == "on"}
            bt.run_hybrid(item, base_model=params["base_model"], params=hp, out_dir=tmp)
            Pm = bt.read_preds(tmp / f"hybrid_{item}.npz")["preds"]["hybrid"][:n]
        finally:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
        default = base["hybrid"]
    elif model == "ens_gate":
        r = bt.finish(item, gate_cfg=params, write=False, intervals_for=["ens_gate"])
        Pm = r["preds"]["ens_gate"]
        default = bt.finish(item, write=False, intervals_for=["ens_gate"])["preds"]["ens_gate"]
    elif model == "interval":
        target_model = spec.get("target_model", "ens_gate")
        icfg = {**params, "group_soon": params.get("group_soon", "soon") == "soon"}
        r = bt.finish(item, interval_cfg=icfg, write=False, intervals_for=[target_model])
        P = r["preds"][target_model]
        L, U = r["lo"][target_model], r["hi"][target_model]
        T = c["tgt"][ev]
        ok = ~np.isnan(T) & ~np.isnan(L[ev])
        inside = (T >= L[ev]) & (T <= U[ev])
        width = (U[ev] - L[ev]) / P[ev]
        cov_h = [round(float(np.mean(inside[:, j][ok[:, j]]) * 100), 2) if ok[:, j].any() else None for j in range(T.shape[1])]
        wid_h = [round(float(np.nanmean(np.where(ok[:, j], width[:, j], np.nan)) * 100), 2) if ok[:, j].any() else None for j in range(T.shape[1])]
        months = pd.DatetimeIndex(c["d"].dates[ev]).to_period("M").astype(str)
        mcov = pd.Series(np.nanmean(np.where(ok[:, :10], inside[:, :10], np.nan), axis=1)).groupby(months.values).mean() * 100
        return {"kind": "interval", "target_model": target_model, "coverage": round(float(np.mean(inside[ok]) * 100), 2),
                "width": round(float(np.nanmean(np.where(ok, width, np.nan)) * 100), 2), "by_h_cov": cov_h, "by_h_width": wid_h,
                "monthly_cov": {k: round(float(v), 1) for k, v in mcov.items()}, "goal": params["coverage"] * 100}
    else:
        raise ValueError("unknown model")
    return {"kind": "accuracy", "mine": scores(c, Pm, ev), "default": scores(c, default, ev), "median7": scores(c, base["median7"], ev)}


class Jobs:
    def __init__(self):
        self.q: queue.Queue = queue.Queue(maxsize=6)
        self.state: dict[str, dict] = {}
        self.lock = threading.Lock()
        threading.Thread(target=self.worker, daemon=True).start()

    def submit(self, spec: dict) -> tuple[str, dict]:
        key = hashlib.sha256(json.dumps({**spec, "v": data_version()}, sort_keys=True).encode()).hexdigest()[:16]
        cache = RUNS / f"{key}.json"
        with self.lock:
            if cache.exists():
                self.state[key] = {"status": "done", "result": json.loads(cache.read_text()), "spec": spec}
                return key, self.state[key]
            if key in self.state and self.state[key]["status"] in ("queued", "running"):
                return key, self.state[key]
            self.state[key] = {"status": "queued", "spec": spec, "t": time.time(), "msg": "대기 중"}
        try:
            self.q.put_nowait(key)
        except queue.Full:
            with self.lock:
                self.state[key] = {"status": "error", "msg": "지금 계산이 밀려 있습니다. 잠시 뒤 다시 눌러 주세요.", "spec": spec}
        return key, self.state[key]

    def worker(self):
        try:
            os.nice(10)
        except OSError:
            pass
        while True:
            key = self.q.get()
            st = self.state[key]
            st.update(status="running", started=time.time(), msg="시작")
            try:
                res = run_job(st["spec"], lambda m: st.update(msg=m))
                res["secs"] = round(time.time() - st["started"], 1)
                res["spec"] = st["spec"]
                (RUNS / f"{key}.json").write_text(json.dumps(res, ensure_ascii=False))
                st.update(status="done", result=res)
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                st.update(status="error", msg=f"계산 실패: {type(e).__name__}")

    def get(self, key):
        st = self.state.get(key)
        if st is None and (RUNS / f"{key}.json").exists():
            return {"status": "done", "result": json.loads((RUNS / f"{key}.json").read_text())}
        if st is None:
            return None
        out = {k: v for k, v in st.items() if k in ("status", "msg", "result")}
        if st["status"] == "queued":
            out["ahead"] = sum(1 for s in self.state.values() if s["status"] in ("queued", "running")) - 1
        return out


JOBS = Jobs()
ITEM_KEYS = set(bt.ITEMS)
MODEL_KEYS = {m[0] for m in bt.MODEL_INFO}


class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/schema":
            return self._json(200, {"models": SCHEMA, "items": [{"key": k, "name": v["name"]} for k, v in bt.ITEMS.items()]})
        m = re.fullmatch(r"/api/job/([0-9a-f]{16})", self.path)
        if m:
            st = JOBS.get(m.group(1))
            return self._json(200 if st else 404, st or {"status": "missing"})
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/api/run":
            return self._json(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > 4096:
            return self._json(413, {"error": "too large"})
        try:
            body = json.loads(self.rfile.read(n))
            item, model = body["item"], body["model"]
            assert item in ITEM_KEYS and model in SCHEMA
            spec = {"item": item, "model": model, "params": clean_params(model, body.get("params") or {})}
            if model == "interval":
                tm = body.get("target_model", "ens_gate")
                spec["target_model"] = tm if tm in MODEL_KEYS else "ens_gate"
        except Exception:  # noqa: BLE001
            return self._json(400, {"error": "bad request"})
        key, st = JOBS.submit(spec)
        return self._json(200, {"job": key, "status": st["status"]})


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8611
    ThreadingHTTPServer(("localhost", port), H).serve_forever()
