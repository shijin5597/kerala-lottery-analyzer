"""Lower-variance first-prize last-three-digit model and walk-forward scoring."""

from __future__ import annotations

import math
from collections import Counter
from datetime import date

UNIFORM_LOG_LOSS = math.log(1000)


def _digit_probabilities(counts: list[int], pseudo: float) -> list[float]:
    total = sum(counts) + 10 * pseudo
    return [(count + pseudo) / total for count in counts]


def ending_probabilities(
    history: dict[str, list[tuple[date, tuple[str, ...]]]],
    target_lottery: str,
    target_date: date,
    *,
    digit_pseudo: float = 50.0,
    lottery_shrinkage: float = 1000.0,
) -> dict[str, float]:
    """Return probabilities for all last-three endings before a target date."""
    pooled = [[0] * 10 for _ in range(3)]
    own = [[0] * 10 for _ in range(3)]
    pooled_draw_count = 0
    own_draw_count = 0

    for lottery, draws in history.items():
        for draw_date, endings in draws:
            if draw_date >= target_date:
                continue
            for ending in set(endings):
                digits = [int(digit) for digit in ending.zfill(3)]
                for position, digit in enumerate(digits):
                    pooled[position][digit] += 1
                    if lottery == target_lottery:
                        own[position][digit] += 1
                pooled_draw_count += 1
                if lottery == target_lottery:
                    own_draw_count += 1

    if pooled_draw_count == 0:
        return {f"{number:03d}": 0.001 for number in range(1000)}

    position_probabilities = []
    for position in range(3):
        pooled_probabilities = _digit_probabilities(
            pooled[position],
            digit_pseudo,
        )
        if math.isinf(lottery_shrinkage) or own_draw_count == 0:
            position_probabilities.append(pooled_probabilities)
            continue

        position_probabilities.append(
            [
                (
                    own[position][digit]
                    + lottery_shrinkage * pooled_probabilities[digit]
                )
                / (own_draw_count + lottery_shrinkage)
                for digit in range(10)
            ]
        )

    return {
        f"{number:03d}": (
            position_probabilities[0][number // 100]
            * position_probabilities[1][(number // 10) % 10]
            * position_probabilities[2][number % 10]
        )
        for number in range(1000)
    }


def top_picks(probabilities: dict[str, float], top: int = 10) -> list[str]:
    """Return endings ordered by model probability."""
    return [
        ending
        for ending, _ in sorted(
            probabilities.items(),
            key=lambda item: (-item[1], item[0]),
        )[:top]
    ]


def _random_forecast_hit_rate(actual_count: int, picks: int) -> float:
    misses = 1.0
    for index in range(min(picks, 1000)):
        misses *= (1000 - actual_count - index) / (1000 - index)
    return 1.0 - misses


def walk_forward_log_loss(
    history: dict[str, list[tuple[date, tuple[str, ...]]]],
    *,
    min_pooled_history: int = 365,
    top: int = 10,
    digit_pseudo: float = 50.0,
    lottery_shrinkage: float = 1000.0,
) -> dict:
    """Score the model on chronological draws using only earlier history."""
    events = sorted(
        (draw_date, lottery, endings)
        for lottery, draws in history.items()
        for draw_date, endings in draws
    )

    pooled_draw_count = 0
    log_loss_sum = 0.0
    paired_difference_sum = 0.0
    paired_difference_square_sum = 0.0
    hit_count = 0
    forecast_count = 0

    for draw_date, lottery, endings in events:
        if pooled_draw_count >= min_pooled_history:
            probabilities = ending_probabilities(
                history,
                lottery,
                draw_date,
                digit_pseudo=digit_pseudo,
                lottery_shrinkage=lottery_shrinkage,
            )
            actual = set(endings)
            actual_probability = min(
                1.0,
                sum(probabilities[ending] for ending in actual),
            )
            model_log_loss = -math.log(max(actual_probability, 1e-12))
            uniform_log_loss = -math.log(len(actual) / 1000)
            difference = model_log_loss - uniform_log_loss

            log_loss_sum += model_log_loss
            paired_difference_sum += difference
            paired_difference_square_sum += difference * difference
            hit_count += bool(set(top_picks(probabilities, top)) & actual)
            forecast_count += 1

        pooled_draw_count += len(set(endings))

    if not forecast_count:
        return {"forecasts": 0}

    mean_difference = paired_difference_sum / forecast_count
    variance = max(
        paired_difference_square_sum / forecast_count
        - mean_difference * mean_difference,
        0.0,
    )
    standard_error = math.sqrt(variance / forecast_count)
    return {
        "forecasts": forecast_count,
        "top": top,
        "log_loss": log_loss_sum / forecast_count,
        "uniform_log_loss": UNIFORM_LOG_LOSS,
        "log_loss_diff_vs_uniform": mean_difference,
        "log_loss_diff_95ci": (
            mean_difference - 1.96 * standard_error,
            mean_difference + 1.96 * standard_error,
        ),
        "top_hit_rate": hit_count / forecast_count,
        "random_top_hit_rate": top / 1000,
    }
