from __future__ import annotations

import unittest

from openapply_orchestrator.field_policy import FieldAction, classify_field, market_answers
from openapply_orchestrator.market_policy import Market


class FieldPolicyTests(unittest.TestCase):
    def test_singapore_authorization_and_work_pass(self) -> None:
        auth = classify_field("Are you authorized to work in Singapore?", Market.SG)
        self.assertEqual(auth.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(auth.category, "work_authorization")
        self.assertEqual(auth.value, "No")

        without = classify_field("Are you legally authorized to work in Singapore without sponsorship?", Market.SG)
        self.assertEqual(without.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(without.value, "No")

        work_pass = classify_field("Do you require a work pass?", Market.SG)
        self.assertEqual(work_pass.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(work_pass.category, "sponsorship")
        self.assertEqual(work_pass.value, "Yes")

        status = classify_field("What type of employment pass do you hold?", Market.SG)
        self.assertEqual(status.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(status.category, "visa_status")
        self.assertIn("Employment Pass", status.value or "")

    def test_hong_kong_authorization_and_sponsorship(self) -> None:
        right = classify_field("Do you have the right to work in Hong Kong?", Market.HK)
        self.assertEqual(right.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(right.value, "No")

        sponsorship = classify_field("Will you require sponsorship?", Market.HK)
        self.assertEqual(sponsorship.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(sponsorship.value, "Yes")

        status = classify_field("Current visa status", Market.HK)
        self.assertEqual(status.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(status.category, "visa_status")
        self.assertIn("employment visa", (status.value or "").lower())

    def test_usa_h1b_answers(self) -> None:
        auth = classify_field("Are you legally authorized to work in the United States?", Market.US)
        self.assertEqual(auth.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(auth.value, "Yes")

        without = classify_field("Are you authorized to work in the US without sponsorship?", Market.US)
        self.assertEqual(without.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(without.value, "No")

        sponsorship = classify_field("Will you now or in the future require sponsorship?", Market.US)
        self.assertEqual(sponsorship.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(sponsorship.value, "Yes")

        status = classify_field("What is your current visa status?", Market.US)
        self.assertEqual(status.action, FieldAction.MARKET_OVERRIDE)
        self.assertIn("H-1B", status.value or "")

    def test_salary_and_human_fields(self) -> None:
        sg_salary = classify_field("Expected salary", Market.SG)
        self.assertEqual(sg_salary.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(sg_salary.value, "SGD 8,500 per month")

        hk_salary = classify_field("What are your salary expectations?", Market.HK)
        self.assertEqual(hk_salary.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(hk_salary.value, "HKD 45,000 per month")

        us_salary = classify_field("Desired compensation", Market.US)
        self.assertEqual(us_salary.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(us_salary.value, "USD 8,000 per month")

        notice = classify_field("Notice period", Market.SG)
        self.assertEqual(notice.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(notice.value, "30 days")

        nationality = classify_field("Nationality", Market.HK)
        self.assertEqual(nationality.action, FieldAction.HUMAN_REQUIRED)

        location = classify_field("Where are you currently based?", Market.US)
        self.assertEqual(location.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(location.value, "Guangzhou, China")

        country = classify_field("Country of residence", Market.SG)
        self.assertEqual(country.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(country.value, "China")

        city = classify_field("Current city", Market.HK)
        self.assertEqual(city.action, FieldAction.MARKET_OVERRIDE)
        self.assertEqual(city.value, "Guangzhou")

        location_yes_no = classify_field("Are you currently based in Singapore?", Market.SG)
        self.assertEqual(location_yes_no.action, FieldAction.HUMAN_REQUIRED)

        address = classify_field("Home address", Market.US)
        self.assertEqual(address.action, FieldAction.HUMAN_REQUIRED)

        first_name = classify_field("First name", Market.US)
        self.assertEqual(first_name.action, FieldAction.AUTO)

    def test_market_answers_only_returns_overrides(self) -> None:
        labels = [
            "Are you authorized to work in Singapore?",
            "Expected salary",
            "Notice period",
            "First name",
        ]
        answers = market_answers(labels, Market.SG)
        self.assertEqual(
            answers,
            {
                "Are you authorized to work in Singapore?": "No",
                "Expected salary": "SGD 8,500 per month",
                "Notice period": "30 days",
            },
        )


if __name__ == "__main__":
    unittest.main()
