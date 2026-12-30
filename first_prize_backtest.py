"""Run future-only first-prize ranking experiments against PostgreSQL history."""

from __future__ import annotations

import argparse
import json

from predictor import (
    load_first_prize_history,
    walk_forward_first_prize_validation,
)
from lottery_model_v2 import walk_forward_log_loss as v2_walk_forward_log_loss
from scraper import database_connection


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare first-prize last-three-digit ranking settings."
    )
    parser.add_argument(
        "--min-history",
        type=int,
        default=20,
        help="Minimum prior draws required before each test forecast.",
    )
    parser.add_argument(
        "--output",
        choices=("table", "json"),
        default="table",
        help="Print a compact table or JSON rows.",
    )
    parser.add_argument(
        "--model",
        choices=("v1", "v2"),
        default="v2",
        help="Choose the first-prize model to evaluate.",
    )
    parser.add_argument(
        "--min-pooled-history",
        type=int,
        default=365,
        help="For v2, minimum pooled prior draws before scoring a forecast.",
    )
    args = parser.parse_args()

    with database_connection() as conn:
        history = load_first_prize_history(conn)

    if args.model == "v2":
        result = v2_walk_forward_log_loss(
            history,
            min_pooled_history=args.min_pooled_history,
            top=10,
        )
        if args.output == "json":
            print(json.dumps(result, indent=2, default=str))
        else:
            print(result)
        return

    experiments = walk_forward_first_prize_validation(
        history,
        min_history=args.min_history,
    )
    experiments.sort(
        key=lambda row: (
            row["forecast_hit_rate"] - row["random_forecast_hit_rate"],
            row["forecast_hit_rate"],
        ),
        reverse=True,
    )

    if args.output == "json":
        print(json.dumps(experiments, indent=2, default=str))
        return

    for row in experiments:
        print(
            f"{row['lottery']:25} "
            f"top={row['candidate_count']:2} "
            f"decay={row['decay']:0.2f} "
            f"window={str(row['history_window']):>4} "
            f"weekday={str(row['weekday_only']):>5} "
            f"forecasts={row['forecasts']:3} "
            f"hits={row['pick_hits']:3} "
            f"model={row['forecast_hit_rate']:0.1%} "
            f"random={row['random_forecast_hit_rate']:0.1%}"
        )


if __name__ == "__main__":
    main()
