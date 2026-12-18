import unittest
from unittest.mock import patch

from app.contests import bonuses


class BonusTests(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(bonuses.describe({}), "")
        self.assertEqual(bonuses.breakdown({}, {"comment": True}), {})
        _, rows = bonuses.editor({})
        buttons = {action: label for row in rows for label, action in row}
        self.assertEqual(set(buttons), {"bonus." + k for k in bonuses.LABELS} | {"bonusDone"})
        self.assertTrue(buttons["bonus.cap"].endswith("5"))

    def test_cap_and_order(self):
        d = {"bonuses": {"comment": 1, "discord": 1, "hours": 1, "friends": 3}}
        facts = {"comment": True, "discord": True, "hours": 5, "friends": 2}
        self.assertEqual(bonuses.breakdown(d, facts),
                         {"comment": 1, "discord": 1, "hours": 1, "friends": 2})
        d["bonuses"]["cap"] = 20
        self.assertEqual(bonuses.breakdown(d, {"hours": 4, "friends": 2}), {"friends": 6})
        self.assertEqual(bonuses.breakdown(d, {"hours": 80}), {"hours": 1})
        self.assertIn("+3", bonuses.describe(d))
        d["bonuses"]["cap"] = 0
        self.assertEqual(bonuses.breakdown(d, facts), {})
        self.assertEqual(bonuses.describe(d), "")

    def test_invalid_facts(self):
        d = {"bonuses": {"comment": 1, "discord": 1, "hours": 1, "friends": 3}}
        facts = {"comment": 1, "discord": "true", "hours": "5", "friends": -1}
        self.assertEqual(bonuses.breakdown(d, facts), {})

    def test_parse(self):
        for key in bonuses.LABELS:
            self.assertIn(bonuses.LABELS[key], bonuses.prompt(key))
            self.assertEqual(bonuses.parse(key, "0"), 0)
            self.assertEqual(bonuses.parse(key, " 12 "), 12)
        for value in ("-1", "1.5", "", "1_0", "abc", None):
            with self.assertRaises(ValueError):
                bonuses.parse("hours", value)
        with self.assertRaises(ValueError):
            bonuses.parse("unknown", "5")

    def test_draw_intervals(self):
        weights = {1: 2, 2: 3, 3: 0}
        for ticket in range(5):
            with patch("app.contests.bonuses.secrets.randbelow", side_effect=[ticket, 0]) as rand:
                winners = bonuses.draw(weights, 4)
                self.assertEqual(winners, [1, 2] if ticket < 2 else [2, 1])
                self.assertEqual([c.args[0] for c in rand.call_args_list], [5, weights[winners[1]]])
        self.assertEqual(bonuses.draw(weights, 0), [])
        self.assertEqual(bonuses.draw({}, 2), [])


if __name__ == "__main__":
    unittest.main()
