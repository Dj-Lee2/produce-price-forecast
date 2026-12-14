"""합성 농산물 한 품목의 가격과 반입량으로 예측 방법을 비교한다."""

from datetime import date

import numpy as np

from forecast import Forecaster, H_ALL, future_trading_days, soon_id, soon_label


def synthetic(seed=73):
    """계절 및 요일 패턴, 무작위 변동을 가진 가상 거래일 1,560개를 생성한다."""
    rng = np.random.default_rng(seed)
    days = future_trading_days(date(2019, 12, 31), 1560)
    t = np.arange(len(days))
    season = np.sin(2 * np.pi * t / 313)
    weekly = np.cos(2 * np.pi * t / 6)
    volume = np.exp(4.5 + 0.32 * season + 0.12 * weekly + rng.normal(0, 0.14, len(t)))
    price = 1800 * np.exp(0.00008 * t - 0.22 * season + 0.045 * weekly
                          - 0.001 * volume + rng.normal(0, 0.025, len(t)))
    return days, price, volume


def main():
    days, price, volume = synthetic()
    model = Forecaster(days, price, volume)
    predictions = model.predict()
    report = model.backtest(120)
    last = price[:, None].repeat(len(H_ALL), axis=1)
    lower, upper = model.intervals(last)
    print(f"합성 농산물 | 기준일 {days[-1]} | 마지막 가격 {price[-1]:,.0f}원/kg")
    print("예측값 (원/kg) | 마지막 열은 직전가 방식의 참고 구간(목표 80%)")
    print("대상             직전가   중앙값   요일별   계절비   유사일    직전가 구간")
    labels = [d.isoformat() for d in future_trading_days(days[-1], 10)]
    labels += [soon_label(soon_id(days[-1]) + k) for k in (2, 3)]
    for j, label in enumerate(labels):
        values = " ".join(f"{row[j]:8.0f}" for row in predictions.values())
        print(f"{label:<12}{values}    {lower[-1, j]:.0f}~{upper[-1, j]:.0f}")
    print("\n과거 120개 기준일 | 방법별 MAE(원/kg) / MAPE(%) | n은 평가한 기준일 수")
    print("대상      n      직전가       중앙값       요일별       계절비       유사일")
    for j, label in enumerate(H_ALL):
        values = " ".join(f"{r[j].mae:6.1f}/{r[j].mape:4.1f}%" for r in report.values())
        print(f"{label:<5} {report['last'][j].count:4d} {values}")


if __name__ == "__main__":
    main()
