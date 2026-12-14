"""실험: 2·3순 예측을 '순 평균 직접 예측' vs '일별 예측 후 평균(bottom-up)' vs 둘의 평균으로 비교.

같은 LightGBM(+반입량) 설정, 같은 롤링 기준시점 검증(매월 1일 재학습, 전날까지 확정된 표본만).
- ① direct  : 기존 결과(base_<품목>.npz의 lgbm_vol, 목표 = log(순 평균 / 기준가격))
- ② bottomup: 목표 = log(h거래일 뒤 가격 / 기준가격), h = H_MIN..H_MAX를 한 모델로(h는 특징 변수) 학습 →
               해당 순에 드는 거래일마다 예측 → 가격으로 바꿔 평균
- ③ combo   : ①과 ②의 산술평균(시간 계층 결합의 가장 단순한 형태)
결과: results/exp_soon.json
사용: OMP_NUM_THREADS=1 nice -n 10 .venv/bin/python exp_soon_bottomup.py
"""
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

import backtest as B

H_MIN, H_MAX = 6, 40  # 2순 첫날(빠르면 약 9거래일 뒤)~3순 마지막 날(늦으면 약 35거래일 뒤)을 덮는 범위


def run(key: str) -> dict:
    import lightgbm as lgb

    t0 = time.time()
    c = B.item_context(key)
    d, f = c["d"], c["f"]
    n = len(d.dates)
    feats = B.PRICE_FEATS + B.VOL_FEATS
    X = f[feats].to_numpy(float)
    anc = f["anchor"].to_numpy(float)
    price = d.price
    dv = d.dates.values
    valid = ~np.isnan(anc) & (np.arange(n) >= 60)
    hs = np.arange(H_MIN, H_MAX + 1)
    bu = np.full((n, 2), np.nan)
    for m0 in c["months"]:
        m1 = m0 + pd.offsets.MonthBegin(1)
        test = np.where((d.dates >= m0) & (d.dates < m1) & valid)[0]
        if len(test) == 0:
            continue
        cutoff = np.datetime64(m0 - pd.Timedelta(days=1))
        rows, ys, hh = [], [], []
        for h in hs:
            j = np.arange(n) + h
            ok = valid & (j < n)
            ok[ok] &= dv[j[ok]] <= cutoff  # 정답(h거래일 뒤 가격)이 학습 시점 전에 확정된 표본만
            idx = np.where(ok)[0]
            rows.append(idx)
            ys.append(np.log(price[idx + h] / anc[idx]))
            hh.append(np.full(len(idx), h))
        r = np.concatenate(rows)
        if len(r) < 2000:
            continue
        Xtr = np.column_stack([X[r], np.concatenate(hh)])
        mdl = lgb.LGBMRegressor(objective="l1", n_estimators=400, learning_rate=0.04, num_leaves=15, min_child_samples=40,
                                subsample=0.8, subsample_freq=1, colsample_bytree=0.8, reg_lambda=1.0, verbose=-1, n_jobs=1)
        mdl.fit(Xtr, np.concatenate(ys))
        for i in test:
            for kk, k in enumerate((2, 3)):
                st = [s for s in B.soon_steps(d.dates[i], int(c["sids"][i]), k) if H_MIN <= s <= H_MAX]
                if not st:
                    continue
                Xt = np.column_stack([np.repeat(X[i:i + 1], len(st), axis=0), np.array(st)])
                bu[i, kk] = float(np.mean(anc[i] * np.exp(mdl.predict(Xt))))
    base = B.read_preds(B.BASE_DIR / f"base_{key}.npz")["preds"]
    direct = base["lgbm_vol"][:n, 10:12]
    tgt = c["tgt"][:, 10:12]
    ev = (d.dates >= B.EVAL_START) & ~np.isnan(tgt).any(axis=1) & ~np.isnan(bu).any(axis=1) & ~np.isnan(direct).any(axis=1)
    combo = (direct + bu) / 2
    ape = lambda P: np.abs(P[ev] / tgt[ev] - 1) * 100  # noqa: E731
    out = {"key": key, "name": B.ITEMS[key]["name"], "n": int(ev.sum()), "secs": round(time.time() - t0)}
    for nm, P in (("direct", direct), ("bottomup", bu), ("combo", combo)):
        e = ape(P)
        out[nm] = {"s2": round(float(e[:, 0].mean()), 3), "s3": round(float(e[:, 1].mean()), 3), "mid": round(float(e.mean()), 3)}
    # 기준시점별 승률(② 또는 ③이 ①보다 오차가 작은 비율)
    ed, eb, ec = ape(direct).mean(1), ape(bu).mean(1), ape(combo).mean(1)
    out["win_bottomup_vs_direct"] = round(float(np.mean(eb < ed)) * 100, 1)
    out["win_combo_vs_direct"] = round(float(np.mean(ec < ed)) * 100, 1)
    np.save(B.BASE_DIR / f"exp_bu_{key}.npy", bu)
    return out


if __name__ == "__main__":
    keys = sys.argv[1:] or list(B.ITEMS)
    res = []
    with ProcessPoolExecutor(max_workers=len(keys)) as ex:
        for r in ex.map(run, keys):
            print(json.dumps(r, ensure_ascii=False), flush=True)
            res.append(r)
    avg = {nm: {p: round(float(np.mean([r[nm][p] for r in res])), 3) for p in ("s2", "s3", "mid")} for nm in ("direct", "bottomup", "combo")}
    (B.OUT / "exp_soon.json").write_text(json.dumps({"items": res, "avg": avg, "h_range": [H_MIN, H_MAX]}, ensure_ascii=False, indent=1))
    print("AVG", json.dumps(avg, ensure_ascii=False))
    print("EXP_DONE")
