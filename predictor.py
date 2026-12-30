"""Frequency/recency-weighted 'predictions' + a walk-forward backtest.

Honest note: Kerala draws are random, so every number is equally likely
(1 in 10,000 for a given last-4). The backtest lets you verify that these
rankings do no better than picking numbers at random.
"""
import os, random, re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg2

DECAY = 0.97  # older draws count slightly less
INDIA_TIMEZONE = ZoneInfo("Asia/Kolkata")


def resolve_database_url(dsn=None):
    """Resolve an explicitly supplied or environment-configured database URL."""
    database_url = dsn or os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("Set DATABASE_URL or pass a database URL explicitly.")
    if "connect_timeout=" not in database_url:
        separator = "&" if "?" in database_url else "?"
        database_url = f"{database_url}{separator}connect_timeout=15"
    return database_url


def today_in_india():
    """Return the current date in the lottery's local timezone."""
    return datetime.now(INDIA_TIMEZONE).date()


def load_from_connection(conn, min_prize_amount=5000):
    """Load only result rows at or above the requested prize threshold."""
    cur = conn.cursor()
    cur.execute("""SELECT d.lottery, d.draw_date, r.last4, r.last3, r.prize_amount
                   FROM draws d JOIN results r ON r.draw_id = d.id
                   ORDER BY d.draw_date""")
    tmp = defaultdict(lambda: defaultdict(lambda: ([], [])))
    for lot, dt, l4, l3, prize_amount in cur.fetchall():
        amount_digits = re.sub(r"\D", "", prize_amount or "")
        if not amount_digits or int(amount_digits) < min_prize_amount:
            continue
        tmp[lot][dt][0].append(l4)
        tmp[lot][dt][1].append(l3)
    return {lot: [(dt, a, b) for dt, (a, b) in sorted(days.items())] for lot, days in tmp.items()}


def load(min_prize_amount=5000, dsn=None):
    """Load qualifying draw results grouped by lottery, oldest first."""
    with psycopg2.connect(resolve_database_url(dsn)) as conn:
        return load_from_connection(conn, min_prize_amount)


def load_first_prize_history(conn):
    """Load unique first-prize three-digit endings, grouped by draw."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT d.lottery, d.draw_date, d.id, r.last3
               FROM draws AS d
               JOIN results AS r ON r.draw_id = d.id
               WHERE r.tier = '1'
                 AND d.imported_at IS NOT NULL
               ORDER BY d.lottery, d.draw_date, d.id, r.ticket"""
        )
        rows = cur.fetchall()

    grouped = defaultdict(lambda: defaultdict(set))
    for lottery, draw_date, draw_id, last3 in rows:
        grouped[lottery][(draw_date, draw_id)].add(last3.strip().zfill(3))

    return {
        lottery: [
            (draw_date, tuple(sorted(endings)))
            for (draw_date, _), endings in sorted(draws.items())
        ]
        for lottery, draws in grouped.items()
    }


def _rank_first_prize_endings(draws, top=10, decay=DECAY, history_window=None):
    """Rank endings from prior draws using recency, frequency, and last appearance."""
    if history_window is not None:
        draws = draws[-history_window:]

    weighted_counts = Counter()
    seen_counts = Counter()
    last_seen = {}
    draw_count = len(draws)
    for index, (_, endings) in enumerate(draws):
        weight = decay ** (draw_count - 1 - index)
        for ending in set(endings):
            weighted_counts[ending] += weight
            seen_counts[ending] += 1
            last_seen[ending] = index

    ranked = sorted(
        (f"{number:03d}" for number in range(1000)),
        key=lambda ending: (
            -weighted_counts[ending],
            -seen_counts[ending],
            -last_seen.get(ending, -1),
            ending,
        ),
    )
    return ranked[:top]


def first_prize_predictions(history, target_date, top=10):
    """Rank last-three endings for lotteries whose usual draw weekday matches target."""
    top = max(10, top)
    if top > 1000:
        raise ValueError("There are only 1,000 possible three-digit endings.")

    forecasts = {}
    for lottery, draws in history.items():
        if not draws:
            continue

        weekday_counts = Counter(draw_date.weekday() for draw_date, _ in draws)
        latest_for_weekday = {
            weekday: max(
                draw_date for draw_date, _ in draws if draw_date.weekday() == weekday
            )
            for weekday in weekday_counts
        }
        usual_weekday = max(
            weekday_counts,
            key=lambda weekday: (
                weekday_counts[weekday],
                latest_for_weekday[weekday],
            ),
        )
        if usual_weekday != target_date.weekday():
            continue

        forecasts[lottery] = {
            "draws": len(draws),
            "last_draw": draws[-1][0],
            "last3": _rank_first_prize_endings(draws, top=top),
        }

    return forecasts


def walk_forward_first_prize_validation(
    history,
    min_history=20,
    candidate_counts=(5, 10, 20, 50),
    decay_values=(0.90, 0.95, 0.97, 0.99, 1.00),
    history_windows=(20, 50, 100, None),
    weekday_only_values=(False, True),
):
    """Compare first-prize ranking settings using only earlier draws."""
    experiments = []
    for lottery, draws in sorted(history.items()):
        if len(draws) < min_history + 1:
            continue

        for decay in decay_values:
            for history_window in history_windows:
                for weekday_only in weekday_only_values:
                    for top in candidate_counts:
                        actual_hits = 0
                        forecast_hits = 0
                        forecast_count = 0
                        actual_count = 0
                        random_pick_rate = 0.0
                        random_any_hit_rate = 0.0

                        for target_index in range(min_history, len(draws)):
                            prior_draws = draws[:target_index]
                            target_date, target_endings = draws[target_index]
                            usual_weekday = max(
                                Counter(
                                    draw_date.weekday()
                                    for draw_date, _ in prior_draws
                                ),
                                key=lambda weekday: (
                                    sum(
                                        draw_date.weekday() == weekday
                                        for draw_date, _ in prior_draws
                                    ),
                                    max(
                                        draw_date
                                        for draw_date, _ in prior_draws
                                        if draw_date.weekday() == weekday
                                    ),
                                ),
                            )
                            if usual_weekday != target_date.weekday():
                                continue

                            ranking_draws = prior_draws
                            if weekday_only:
                                ranking_draws = [
                                    row
                                    for row in prior_draws
                                    if row[0].weekday() == target_date.weekday()
                                ]
                            if history_window is not None:
                                ranking_draws = ranking_draws[-history_window:]
                            if not ranking_draws:
                                continue

                            picks = _rank_first_prize_endings(
                                ranking_draws,
                                top=top,
                                decay=decay,
                            )
                            actual = set(target_endings)
                            matches = set(picks) & actual
                            actual_hits += len(matches)
                            forecast_hits += bool(matches)
                            forecast_count += 1
                            actual_count += len(actual)

                            random_pick_rate += len(actual) / 1000.0
                            random_any_hit_rate += _random_any_hit_rate(
                                len(actual), 1000, top
                            )

                        if forecast_count:
                            experiments.append(
                                {
                                    "lottery": lottery,
                                    "decay": decay,
                                    "history_window": history_window,
                                    "weekday_only": weekday_only,
                                    "candidate_count": top,
                                    "forecasts": forecast_count,
                                    "pick_hits": actual_hits,
                                    "forecast_hits": forecast_hits,
                                    "pick_hit_rate": actual_hits
                                    / (forecast_count * top),
                                    "forecast_hit_rate": forecast_hits
                                    / forecast_count,
                                    "random_pick_rate": random_pick_rate
                                    / forecast_count,
                                    "random_forecast_hit_rate": random_any_hit_rate
                                    / forecast_count,
                                }
                            )

    return experiments


def save_first_prize_predictions(
    conn,
    forecasts,
    target_date,
    prediction_date=None,
):
    """Persist an immutable daily first-prize forecast for each lottery."""
    snapshot_date = prediction_date or today_in_india()
    inserted = 0
    with conn, conn.cursor() as cur:
        for lottery, forecast in forecasts.items():
            for rank, value in enumerate(forecast["last3"], start=1):
                cur.execute(
                    """INSERT INTO first_prize_predictions
                           (prediction_date, lottery, target_draw_date, rank, predicted_value)
                       VALUES (%s, %s, %s, %s, %s)
                       ON CONFLICT DO NOTHING
                       RETURNING id""",
                    (snapshot_date, lottery, target_date, rank, value),
                )
                inserted += cur.fetchone() is not None
    return inserted


def evaluate_first_prize_predictions(conn, through_date=None):
    """Evaluate saved picks against imported first-prize results for their target draw."""
    cutoff = through_date or today_in_india()
    with conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE first_prize_predictions AS p
               SET is_hit = EXISTS (
                       SELECT 1
                       FROM draws AS d
                       JOIN results AS r ON r.draw_id = d.id
                       WHERE d.lottery = p.lottery
                         AND d.draw_date = p.target_draw_date
                         AND d.imported_at IS NOT NULL
                         AND r.tier = '1'
                         AND r.last3 = p.predicted_value
                   ),
                   evaluated_draw_no = (
                       SELECT d.draw_no
                       FROM draws AS d
                       WHERE d.lottery = p.lottery
                         AND d.draw_date = p.target_draw_date
                         AND d.imported_at IS NOT NULL
                         AND EXISTS (
                             SELECT 1
                             FROM results AS r
                             WHERE r.draw_id = d.id
                               AND r.tier = '1'
                         )
                       ORDER BY d.id
                       LIMIT 1
                   ),
                   evaluated_at = now()
               WHERE p.is_hit IS NULL
                 AND p.target_draw_date <= %s
                 AND EXISTS (
                       SELECT 1
                       FROM draws AS d
                       WHERE d.lottery = p.lottery
                         AND d.draw_date = p.target_draw_date
                         AND d.imported_at IS NOT NULL
                         AND EXISTS (
                             SELECT 1
                             FROM results AS r
                             WHERE r.draw_id = d.id
                               AND r.tier = '1'
                         )
                   )""",
            (cutoff,),
        )
        return cur.rowcount


def get_first_prize_prediction_stats(conn):
    """Summarize evaluated picks and forecasts without counting pending results."""
    with conn.cursor() as cur:
        cur.execute(
            """WITH forecasts AS (
                   SELECT prediction_date, lottery, target_draw_date,
                          COUNT(*) FILTER (WHERE is_hit IS NOT NULL) AS evaluated_picks,
                          COUNT(*) FILTER (WHERE is_hit IS TRUE) AS hit_picks
                   FROM first_prize_predictions
                   GROUP BY prediction_date, lottery, target_draw_date
               )
               SELECT COALESCE(SUM(evaluated_picks), 0),
                      COALESCE(SUM(hit_picks), 0),
                      COUNT(*) FILTER (WHERE evaluated_picks > 0),
                      COUNT(*) FILTER (WHERE evaluated_picks > 0 AND hit_picks > 0)
               FROM forecasts"""
        )
        evaluated_picks, hit_picks, evaluated_forecasts, forecasts_with_hits = cur.fetchone()
    return {
        "evaluated_picks": evaluated_picks,
        "hit_picks": hit_picks,
        "evaluated_forecasts": evaluated_forecasts,
        "forecasts_with_hits": forecasts_with_hits,
    }


def get_first_prize_prediction_log(conn, limit=500):
    """Return recent saved first-prize picks for history display."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT prediction_date, target_draw_date, lottery, rank,
                      predicted_value, is_hit, evaluated_draw_no
               FROM first_prize_predictions
               ORDER BY prediction_date DESC, target_draw_date DESC, lottery, rank
               LIMIT %s""",
            (limit,),
        )
        columns = [description[0] for description in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]


def score(draws, idx, top=5):
    """Rank values using recency-weighted counts. idx 1 => last4, 2 => last3."""
    w, n = Counter(), len(draws)
    for i, row in enumerate(draws):
        weight = DECAY ** (n - 1 - i)
        for v in row[idx]:
            w[v] += weight
    return [v for v, _ in w.most_common(top)]


def next_draw_date(draws):
    if not draws:
        return None
    wd = Counter(d[0].weekday() for d in draws).most_common(1)[0][0]
    t = today_in_india() + timedelta(days=1)
    while t.weekday() != wd:
        t += timedelta(days=1)
    return t


def predictions_from_history(history, top=5):
    out = {}
    for lot, draws in history.items():
        out[lot] = {
            "draws": len(draws),
            "last_draw": draws[-1][0],
            "next_draw": next_draw_date(draws),
            "last4": score(draws, 1, top),
            "last3": score(draws, 2, top),
        }
    return out


def predict(top=5, min_prize_amount=5000):
    return predictions_from_history(load(min_prize_amount), top=top)


def save_daily_predictions(
    conn,
    history,
    top=5,
    min_prize_amount=5000,
    prediction_date=None,
):
    """Persist one immutable, prize-filtered forecast snapshot for each lottery."""
    snapshot_date = prediction_date or today_in_india()
    forecasts = predictions_from_history(history, top=top)
    inserted = 0
    with conn, conn.cursor() as cur:
        for lottery, forecast in forecasts.items():
            target_date = forecast["next_draw"]
            if target_date is None or target_date <= snapshot_date:
                continue
            for digits, values in ((4, forecast["last4"]), (3, forecast["last3"])):
                for rank, value in enumerate(values, start=1):
                    cur.execute(
                        """INSERT INTO predictions
                               (prediction_date, lottery, target_draw_date,
                                min_prize_amount, top_n, digit_length, rank, predicted_value)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                           ON CONFLICT (prediction_date, lottery, target_draw_date,
                                        min_prize_amount, top_n, digit_length, rank)
                           DO NOTHING
                           RETURNING id""",
                        (
                            snapshot_date,
                            lottery,
                            target_date,
                            min_prize_amount,
                            top,
                            digits,
                            rank,
                            value,
                        ),
                    )
                    inserted += cur.fetchone() is not None
    return inserted


def evaluate_saved_predictions(conn, through_date=None):
    """Resolve snapshots when matching target-draw results have been imported."""
    cutoff = through_date or today_in_india()
    with conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE predictions AS p
               SET is_hit = EXISTS (
                       SELECT 1
                       FROM draws AS d
                       JOIN results AS r ON r.draw_id = d.id
                       WHERE d.lottery = p.lottery
                         AND d.draw_date = p.target_draw_date
                         AND d.imported_at IS NOT NULL
                         AND NULLIF(regexp_replace(COALESCE(r.prize_amount, ''), '[^0-9]', '', 'g'), '')::numeric
                             >= p.min_prize_amount
                         AND CASE p.digit_length
                               WHEN 4 THEN r.last4
                               ELSE r.last3
                             END = p.predicted_value
                   ),
                   evaluated_draw_no = (
                       SELECT d.draw_no
                       FROM draws AS d
                       WHERE d.lottery = p.lottery
                         AND d.draw_date = p.target_draw_date
                         AND d.imported_at IS NOT NULL
                       ORDER BY d.id
                       LIMIT 1
                   ),
                   evaluated_at = now()
               WHERE p.is_hit IS NULL
                 AND p.target_draw_date <= %s
                 AND EXISTS (
                       SELECT 1 FROM draws AS d
                       WHERE d.lottery = p.lottery
                         AND d.draw_date = p.target_draw_date
                         AND d.imported_at IS NOT NULL
                   )""",
            (cutoff,),
        )
        return cur.rowcount


def get_prediction_log(conn, limit=250):
    """Return recent prediction picks and evaluation state, newest snapshot first."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT prediction_date, target_draw_date, lottery,
                      min_prize_amount, top_n, digit_length, rank,
                      predicted_value, is_hit, evaluated_draw_no
               FROM predictions
               ORDER BY prediction_date DESC, target_draw_date, lottery,
                        digit_length DESC, rank
               LIMIT %s""",
            (limit,),
        )
        columns = [description[0] for description in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]


def backtest(draws, min_history=10, top=5, idx=1):
    """Predict each draw from earlier ones; compare to random guessing."""
    space = 10000 if idx == 1 else 1000
    hits = rand_hits = trials = 0
    for i in range(min_history, len(draws)):
        guess = score(draws[:i], idx, top)
        actual = set(draws[i][idx])
        hits += sum(g in actual for g in guess)
        rand = [f"{random.randrange(space):0{4 if idx == 1 else 3}d}" for _ in range(top)]
        rand_hits += sum(g in actual for g in rand)
        trials += top
    return {"trials": trials, "model_hits": hits, "random_hits": rand_hits}


def _random_any_hit_rate(actual_count, space, picks):
    """Expected chance that random distinct picks overlap one draw's results."""
    misses = 1.0
    for index in range(min(picks, space)):
        misses *= (space - actual_count - index) / (space - index)
    return 1.0 - misses


def walk_forward_validation(draws, min_history=3, top=5):
    """Score each draw using rankings built only from draws before it."""
    records = []
    targets = (("last4", 1, 10000), ("last3", 2, 1000))

    for index in range(min_history, len(draws)):
        draw_date = draws[index][0]
        record = {"draw_date": draw_date, "history_draws": index}

        for name, value_index, space in targets:
            picks = score(draws[:index], value_index, top)
            actual = set(draws[index][value_index])
            matches = sorted(set(picks) & actual)
            record.update(
                {
                    f"{name}_picks": picks,
                    f"{name}_matches": matches,
                    f"{name}_match_count": len(matches),
                    f"{name}_pick_count": len(picks),
                    f"{name}_actual_count": len(actual),
                    f"{name}_random_pick_rate": len(actual) / space,
                    f"{name}_random_any_hit_rate": _random_any_hit_rate(
                        len(actual), space, len(picks)
                    ),
                }
            )
        records.append(record)

    return records


if __name__ == "__main__":
    for lot, p in predict().items():
        print(lot, p)
