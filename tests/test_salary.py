from __future__ import annotations

import unittest

from openapply_orchestrator.market_policy import Market, policy_for
from openapply_orchestrator.salary import check_floor, parse_salary


class SalaryTests(unittest.TestCase):
    def test_sgd_monthly(self) -> None:
        salary = parse_salary("S$8,500 per month", default_currency="SGD", default_period="month")
        assert salary is not None
        self.assertEqual(salary.currency, "SGD")
        self.assertFalse(salary.currency_inferred)
        self.assertEqual(salary.period, "month")
        self.assertEqual(salary.min_amount, 8_500)
        self.assertEqual(salary.annual_min, 102_000)
        self.assertTrue(check_floor(salary, policy_for(Market.SG)).passes)

    def test_hkd_monthly(self) -> None:
        salary = parse_salary("HK$45,000/month", default_currency="HKD", default_period="month")
        assert salary is not None
        self.assertEqual(salary.currency, "HKD")
        self.assertFalse(salary.currency_inferred)
        self.assertEqual(salary.period, "month")
        self.assertEqual(salary.annual_min, 540_000)
        self.assertTrue(check_floor(salary, policy_for(Market.HK)).passes)

    def test_usd_monthly(self) -> None:
        salary = parse_salary("USD 8,000 per month", default_currency="USD", default_period="month")
        assert salary is not None
        self.assertEqual(salary.currency, "USD")
        self.assertEqual(salary.period, "month")
        self.assertEqual(salary.annual_min, 96_000)
        self.assertTrue(check_floor(salary, policy_for(Market.US)).passes)

    def test_sgd_annual_range(self) -> None:
        salary = parse_salary("SGD 102,000 - 120,000 per annum", default_currency="SGD", default_period="year")
        assert salary is not None
        self.assertEqual(salary.currency, "SGD")
        self.assertEqual(salary.period, "year")
        self.assertEqual(salary.min_amount, 102_000)
        self.assertEqual(salary.max_amount, 120_000)
        self.assertEqual(salary.annual_min, 102_000)
        self.assertEqual(salary.annual_max, 120_000)

    def test_bare_dollar_in_singapore_is_sgd_not_usd(self) -> None:
        salary = parse_salary("$8,000 per month", default_currency="SGD", default_period="month")
        assert salary is not None
        self.assertEqual(salary.currency, "SGD")
        self.assertTrue(salary.currency_inferred)
        self.assertEqual(salary.period, "month")
        self.assertEqual(salary.annual_min, 96_000)

    def test_usd_range(self) -> None:
        salary = parse_salary("$120,000 - $150,000", default_currency="USD", default_period="year")
        assert salary is not None
        self.assertEqual(salary.currency, "USD")
        self.assertEqual(salary.period, "year")
        self.assertEqual(salary.min_amount, 120_000)
        self.assertEqual(salary.max_amount, 150_000)

    def test_suffix_currency_and_k(self) -> None:
        salary = parse_salary("8,500 SGD per month", default_currency="SGD", default_period="month")
        assert salary is not None
        self.assertEqual(salary.currency, "SGD")
        self.assertEqual(salary.period, "month")
        self.assertEqual(salary.min_amount, 8_500)

        salary = parse_salary("S$8.5k/month", default_currency="SGD", default_period="month")
        assert salary is not None
        self.assertEqual(salary.currency, "SGD")
        self.assertEqual(salary.min_amount, 8_500)

    def test_hkd_annual(self) -> None:
        salary = parse_salary("HK$540,000 per annum", default_currency="HKD", default_period="year")
        assert salary is not None
        self.assertEqual(salary.currency, "HKD")
        self.assertEqual(salary.period, "year")
        self.assertEqual(salary.annual_min, 540_000)

    def test_floor_failure_and_currency_mismatch(self) -> None:
        sg = policy_for(Market.SG)
        low = parse_salary("S$7,500 per month", default_currency="SGD", default_period="month")
        assert low is not None
        self.assertFalse(check_floor(low, sg).passes)

        wrong = parse_salary("USD 8,000 per month", default_currency="USD", default_period="month")
        assert wrong is not None
        check = check_floor(wrong, sg)
        self.assertFalse(check.passes)
        self.assertTrue(check.currency_mismatch)

    def test_unparseable(self) -> None:
        self.assertIsNone(parse_salary("Competitive", default_currency="SGD", default_period="month"))


if __name__ == "__main__":
    unittest.main()
