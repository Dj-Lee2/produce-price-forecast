"""합성 시계열을 이용한 달력·예측·평가 회귀 테스트."""

import unittest
from datetime import date, timedelta

import numpy as np

import forecast as f
from demo import synthetic


class ForecastTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.days, cls.price, cls.volume = synthetic()
        cls.model = f.Forecaster(cls.days, cls.price, cls.volume)

    def test_calendar(self):
        leap = date(2024, 2, 29)
        self.assertEqual(f.soon_bounds(f.soon_id(leap)), (date(2024, 2, 21), leap))
        self.assertEqual(f.soon_label(f.soon_id(date(2023, 12, 31)) + 1), '2024.01 상순')
        saturday = date(2024, 2, 24)
        self.assertEqual(f.future_trading_days(saturday, 1), [date(2024, 2, 26)])

    def test_daily_and_period_targets(self):
        i = self.days.index(date(2024, 1, 27))
        self.assertEqual(self.model.target[i, 0], self.price[i + 1])
        self.assertEqual(self.model.target[i, 9], self.price[i + 10])
        for col, lo, hi in [(10, 11, 20), (11, 21, 29)]:
            values = [p for day, p in zip(self.days, self.price)
                      if date(2024, 2, lo) <= day <= date(2024, 2, hi)]
            self.assertAlmostEqual(self.model.target[i, col], np.mean(values))
            self.assertEqual(self.model.ends[i, col], date(2024, 2, hi).toordinal())

    def test_unfinished_period_is_not_scored(self):
        stop = self.days.index(date(2024, 2, 16)) + 1
        m = f.Forecaster(self.days[:stop], self.price[:stop], self.volume[:stop])
        i = self.days.index(date(2024, 1, 27))
        self.assertTrue(np.isnan(m.target[i, 10]))
        self.assertTrue(np.isnan(m.target[-1]).all())

    def test_weekday_pattern(self):
        px = [10 + d.weekday() for d in self.days]
        m = f.Forecaster(self.days, px, self.volume)
        i = 99
        np.testing.assert_allclose(m.predict(i)['weekday'], m.target[i])
        np.testing.assert_allclose(m.predict(i)['last'], px[i])
        np.testing.assert_allclose(m.predict(i)['median7'], np.median(px[i-6:i+1]))

    def test_no_previous_year(self):
        pred = self.model.predict(60)
        for method in ('seasonal', 'analog'):
            np.testing.assert_allclose(pred[method], pred['median7'])

    def test_seasonal_ratios(self):
        i = 400
        j = self.days.index(self.days[i] - timedelta(days=364))
        expected = self.model.target[j] * np.median(self.price[i-6:i+1]) / np.median(self.price[j-6:j+1])
        np.testing.assert_allclose(self.model.predict(i)['seasonal'], expected)

    def test_no_future_information(self):
        i = len(self.days) - 80
        short = f.Forecaster(self.days[:i+1], self.price[:i+1], self.volume[:i+1])
        full = self.model.predict(i)
        truncated = short.predict()
        self.assertFalse(np.allclose(full['analog'], full['median7']))
        for name in full:
            np.testing.assert_allclose(full[name], truncated[name], rtol=1e-10)

    def test_interval_uses_only_resolved_targets(self):
        i = len(self.days) - 80
        stop = i + 1
        short = f.Forecaster(self.days[:stop], self.price[:stop], self.volume[:stop])
        expected = self.model.intervals(self.model.price[:, None].repeat(12, axis=1))
        actual = short.intervals(short.price[:, None].repeat(12, axis=1))
        for a, b in zip(actual, expected):
            self.assertTrue(np.isfinite(a[-1]).all())
            np.testing.assert_allclose(a[-1], b[i])
        self.assertTrue((actual[0][-1] <= actual[1][-1]).all())
        self.assertTrue(np.isnan(actual[0][0]).all())

    def test_fixed_interval_reference(self):
        model = self.model
        p = self.price[:, None].repeat(12, axis=1)
        lower, upper = model.intervals(p, method='fixed')
        end = self.days[-1].replace(day=1)
        start = end.replace(year=end.year - 1)
        for j in (0, 9, 10, 11):
            errors = [np.log(model.target[i, j] / self.price[i])
                      for i, day in enumerate(self.days)
                      if day >= start and model.ends[i, j] < end.toordinal()]
            reference = self.price[-1] * np.exp(np.quantile(errors, [0.1, 0.9]))
            np.testing.assert_allclose([lower[-1, j], upper[-1, j]], reference)

    def test_shared_scoring(self):
        metrics = f.score(np.array([10., 20., np.nan]), np.array([12., 16., 50.]))
        self.assertEqual(metrics.count, 2)
        self.assertEqual(metrics.mae, 3)
        self.assertAlmostEqual(metrics.mape, 20)
        report = self.model.backtest(50)
        self.assertEqual(set(report), {'last', 'median7', 'weekday', 'seasonal', 'analog'})
        for scores in report.values():
            self.assertEqual(len(scores), 12)
            self.assertEqual(scores[0].count, 50)
            self.assertEqual(scores[9].count, 41)

    def test_invalid_inputs(self):
        for bad in (0, -1, np.nan, np.inf):
            px = self.price.copy()
            px[5] = bad
            with self.assertRaises(ValueError):
                f.Forecaster(self.days, px, self.volume)
        with self.assertRaises(ValueError):
            f.Forecaster(self.days[1:], self.price, self.volume)
        with self.assertRaises(ValueError):
            f.Forecaster(self.days[:5] + self.days[6:], np.delete(self.price, 5), np.delete(self.volume, 5))
        with self.assertRaises(ValueError):
            self.model.predict(-1)

    def test_repeatable_generator(self):
        d, p, v = synthetic()
        self.assertEqual(self.days, d)
        np.testing.assert_array_equal(self.price, p)
        np.testing.assert_array_equal(self.volume, v)


if __name__ == '__main__':
    unittest.main()
