import unittest
from datetime import date, datetime
from zoneinfo import ZoneInfo

import first_prize_backtest
from predictor import (
    first_prize_predictions,
    today_in_india,
    walk_forward_first_prize_validation,
)
from lottery_model_v2 import (
    UNIFORM_LOG_LOSS,
    ending_probabilities,
    top_picks,
    walk_forward_log_loss,
)
from scraper import DRAW_NO_RE, parse_result_text


class ParseResultTextTests(unittest.TestCase):
    def test_parses_ordinal_draw_number_and_consolation_tickets(self):
        text = """\
LOTTERY NO.DL-73rd DRAW held on:- 14/10/2026
1st Prize Rs :10000000/- 1) DM 669350 (ADIMALY)
Cons Prize-Rs :5000/- DA 669350DB 669350DC 669350 DD 669350
2nd Prize Rs :3000000/- 1) DL 508275 (IRINJALAKUDA)
"""

        draw_numbers = DRAW_NO_RE.findall(text)
        rows = parse_result_text(text)

        self.assertEqual(draw_numbers, [("DL", "73")])
        self.assertEqual(
            [(row["tier"], row["ticket"], row["prize_amount"]) for row in rows],
            [
                ("1", "DM669350", "Rs :10000000/-"),
                ("CONS", "DA669350", "Rs :5000/-"),
                ("CONS", "DB669350", "Rs :5000/-"),
                ("CONS", "DC669350", "Rs :5000/-"),
                ("CONS", "DD669350", "Rs :5000/-"),
                ("2", "DL508275", "Rs :3000000/-"),
            ],
        )
        self.assertTrue(all(row["last4"] == "9350" for row in rows[:5]))
        self.assertTrue(all(row["last3"] == "350" for row in rows[:5]))


class FirstPrizePredictionTests(unittest.TestCase):
    def test_today_uses_india_local_date(self):
        self.assertEqual(
            today_in_india(),
            datetime.now(ZoneInfo("Asia/Kolkata")).date(),
        )

    def test_backtest_reports_expected_random_forecast_rate(self):
        history = {
            "Friday lottery": [
                (date(2026, 9, 4), ("111",)),
                (date(2026, 9, 11), ("222",)),
                (date(2026, 9, 18), ("333",)),
                (date(2026, 9, 25), ("444",)),
            ]
        }

        experiments = walk_forward_first_prize_validation(
            history,
            min_history=2,
            candidate_counts=(10,),
            decay_values=(1.0,),
            history_windows=(None,),
            weekday_only_values=(False,),
        )

        self.assertAlmostEqual(
            experiments[0]["random_forecast_hit_rate"],
            0.01,
            places=12,
        )


class FirstPrizeModelV2Tests(unittest.TestCase):
    def test_digit_model_probabilities_sum_to_one_and_use_prior_only(self):
        history = {
            "LOTTERY": [
                (date(2026, 10, 1), ("111",)),
                (date(2026, 10, 2), ("777",)),
            ]
        }

        probabilities = ending_probabilities(
            history,
            "LOTTERY",
            date(2026, 10, 3),
            digit_pseudo=1.0,
            lottery_shrinkage=10.0,
        )

        self.assertAlmostEqual(sum(probabilities.values()), 1.0)
        self.assertEqual(len(top_picks(probabilities, top=10)), 10)

    def test_walk_forward_log_loss_reports_uniform_baseline(self):
        history = {
            "LOTTERY": [
                (date(2026, month, day), (f"{day:03d}",))
                for month, day in ((1, 1), (1, 2), (1, 3))
            ]
        }

        result = walk_forward_log_loss(
            history,
            min_pooled_history=2,
            top=10,
        )

        self.assertEqual(result["uniform_log_loss"], UNIFORM_LOG_LOSS)
        self.assertEqual(result["forecasts"], 1)


class FirstPrizeBacktestCliTests(unittest.TestCase):
    def test_module_exports_cli_entry_point(self):
        self.assertTrue(callable(first_prize_backtest.main))

    def test_returns_five_unique_picks_for_matching_draw_weekday(self):
        history = {
            "Friday lottery": [
                (date(2026, 10, 2), ("123",)),
                (date(2026, 10, 9), ("456",)),
                (date(2026, 10, 16), ("123",)),
            ],
            "Monday lottery": [
                (date(2026, 10, 5), ("111",)),
                (date(2026, 10, 12), ("222",)),
                (date(2026, 10, 19), ("333",)),
            ],
        }

        forecasts = first_prize_predictions(history, date(2026, 10, 23), top=10)

        self.assertEqual(set(forecasts), {"Friday lottery"})
        picks = forecasts["Friday lottery"]["last3"]
        self.assertEqual(len(picks), 10)
        self.assertEqual(len(set(picks)), 10)
        self.assertEqual(picks[0], "123")
        self.assertTrue(all(len(pick) == 3 and pick.isdigit() for pick in picks))

    def test_keeps_leading_zeroes_in_first_prize_endings(self):
        history = {
            "Friday lottery": [
                (date(2026, 10, 2), ("007",)),
                (date(2026, 10, 9), ("007",)),
            ]
        }

        forecast = first_prize_predictions(history, date(2026, 10, 16))

        self.assertEqual(forecast["Friday lottery"]["last3"][0], "007")

    def test_walk_forward_backtest_uses_only_prior_draws(self):
        history = {
            "Friday lottery": [
                (date(2026, 9, 4), ("111",)),
                (date(2026, 9, 11), ("222",)),
                (date(2026, 9, 18), ("333",)),
                (date(2026, 9, 25), ("444",)),
            ]
        }

        experiments = walk_forward_first_prize_validation(
            history,
            min_history=2,
            candidate_counts=(10,),
            decay_values=(1.0,),
            history_windows=(None,),
            weekday_only_values=(False,),
        )

        self.assertTrue(experiments)
        self.assertEqual(experiments[0]["forecasts"], 2)
        self.assertEqual(experiments[0]["pick_hits"], 0)
        self.assertEqual(experiments[0]["candidate_count"], 10)


if __name__ == "__main__":
    unittest.main()
