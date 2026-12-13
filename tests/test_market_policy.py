from __future__ import annotations

import unittest

from openapply_orchestrator.market_policy import Market, all_policies, detect_market, policy_for


class MarketPolicyTests(unittest.TestCase):
    def test_targets_and_answers(self) -> None:
        sg = policy_for(Market.SG)
        self.assertEqual(sg.currency, "SGD")
        self.assertEqual(sg.target_salary, 8_500)
        self.assertEqual(sg.annual_target, 102_000)
        self.assertFalse(sg.work_authorized)
        self.assertTrue(sg.requires_sponsorship)
        self.assertEqual(sg.work_authorization_answer, "No")
        self.assertEqual(sg.sponsorship_answer, "Yes")
        self.assertEqual(sg.page_size, "A4")

        hk = policy_for(Market.HK)
        self.assertEqual(hk.currency, "HKD")
        self.assertEqual(hk.target_salary, 45_000)
        self.assertEqual(hk.annual_target, 540_000)
        self.assertFalse(hk.work_authorized)
        self.assertTrue(hk.requires_sponsorship)

        us = policy_for(Market.US)
        self.assertEqual(us.currency, "USD")
        self.assertEqual(us.target_salary, 8_000)
        self.assertEqual(us.annual_target, 96_000)
        self.assertTrue(us.work_authorized)
        self.assertTrue(us.requires_sponsorship)
        self.assertIn("H-1B", us.visa_status_answer)

    def test_detect_market(self) -> None:
        self.assertEqual(detect_market("Singapore"), Market.SG)
        self.assertEqual(detect_market("Singapore, SG"), Market.SG)
        self.assertEqual(detect_market("Hong Kong SAR"), Market.HK)
        self.assertEqual(detect_market("Kowloon, Hong Kong"), Market.HK)
        self.assertEqual(detect_market("New York, NY, USA"), Market.US)
        self.assertEqual(detect_market("Remote (US)"), Market.US)
        self.assertEqual(detect_market("Remote - APAC"), None)  # ambiguous SG/HK
        self.assertEqual(detect_market(""), None)

    def test_all_policies_order(self) -> None:
        self.assertEqual([p.market for p in all_policies()], [Market.SG, Market.HK, Market.US])


if __name__ == "__main__":
    unittest.main()
