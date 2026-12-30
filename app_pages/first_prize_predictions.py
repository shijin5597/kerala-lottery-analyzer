"""First-prize last-three-digit picks for lotteries expected to draw tomorrow."""

from datetime import timedelta

import psycopg2
import streamlit as st

from predictor import (
    evaluate_first_prize_predictions,
    first_prize_predictions,
    get_first_prize_prediction_log,
    get_first_prize_prediction_stats,
    load_first_prize_history,
    save_first_prize_predictions,
    today_in_india,
)
from scraper import database_connection, ensure_schema

st.title("First-prize picks for tomorrow")
target_date = today_in_india() + timedelta(days=1)
st.subheader(f"{target_date:%A, %B} {target_date.day}, {target_date.year}")
st.caption(
    "Ten unique last-three-digit candidates per lottery, ranked from that lottery's "
    "historical first-prize results. Draw weekdays are inferred from the archive."
)
st.warning(
    "Lottery draws are random. Historical first-prize endings do not make these candidates "
    "more likely to win; this is a frequency-based experiment, not reliable odds."
)

try:
    with database_connection() as conn:
        ensure_schema(conn)
        evaluate_first_prize_predictions(conn)
        history = load_first_prize_history(conn)
        forecasts = first_prize_predictions(history, target_date, top=10)
        saved_count = save_first_prize_predictions(conn, forecasts, target_date)
        prediction_log = get_first_prize_prediction_log(conn)
        prediction_stats = get_first_prize_prediction_stats(conn)
except psycopg2.OperationalError as exc:
    st.error("Could not connect to PostgreSQL. Check DATABASE_URL and run the scraper to sync results.")
    st.code(str(exc))
else:
    if saved_count:
        st.caption(f"Saved {saved_count} picks as today's immutable forecast snapshot.")
    if not forecasts:
        st.info(
            "No lottery is inferred to draw tomorrow from the imported first-prize history. "
            "Sync the draw archive if recent results are missing."
        )
    else:
        for lottery, forecast in sorted(forecasts.items()):
            with st.container(border=True):
                st.subheader(lottery.title())
                st.caption(
                    f"Expected draw date: {target_date} · "
                    f"{forecast['draws']} first-prize draws in history · "
                    f"latest: {forecast['last_draw']}"
                )
                st.write("**Candidate last 3 digits:** " + ", ".join(forecast["last3"]))
                st.caption("Leading zeroes are retained; candidates are ranked, not guaranteed.")

    st.subheader("Measured success rate")
    evaluated_picks = prediction_stats["evaluated_picks"]
    hit_picks = prediction_stats["hit_picks"]
    evaluated_forecasts = prediction_stats["evaluated_forecasts"]
    forecasts_with_hits = prediction_stats["forecasts_with_hits"]
    metric_columns = st.columns(2)
    metric_columns[0].metric(
        "Matching picks",
        f"{hit_picks}/{evaluated_picks}",
        f"{hit_picks / evaluated_picks:.1%}" if evaluated_picks else "No completed draws yet",
    )
    metric_columns[1].metric(
        "Forecasts with a match",
        f"{forecasts_with_hits}/{evaluated_forecasts}",
        (
            f"{forecasts_with_hits / evaluated_forecasts:.1%}"
            if evaluated_forecasts
            else "No completed draws yet"
        ),
    )
    baseline_columns = st.columns(2)
    baseline_columns[0].metric("Random pick baseline", "0.1%", "1 of 1,000")
    baseline_columns[1].metric("Random forecast baseline", "1.0%", "at least 1 of 10")
    st.caption(
        "Pending forecasts are excluded. A pick matches when its last three digits appear "
        "among the target draw's imported first-prize ticket(s)."
    )

    if prediction_log:
        grouped_log = {}
        for row in prediction_log:
            key = (row["prediction_date"], row["target_draw_date"], row["lottery"])
            group = grouped_log.setdefault(
                key,
                {"picks": [], "hits": [], "evaluated": 0, "draw_no": row["evaluated_draw_no"]},
            )
            value = row["predicted_value"].strip()
            group["picks"].append((row["rank"], value))
            if row["is_hit"] is not None:
                group["evaluated"] += 1
                if row["is_hit"]:
                    group["hits"].append(value)

        history_rows = []
        for (saved_on, target_draw, lottery), group in grouped_log.items():
            history_rows.append(
                {
                    "Saved on": saved_on,
                    "Target draw": target_draw,
                    "Lottery": lottery.title(),
                    "Draw no.": group["draw_no"] or "Pending",
                    "Picks": ", ".join(value for _, value in sorted(group["picks"])),
                    "Matches": ", ".join(group["hits"]) or ("None" if group["evaluated"] else "Pending"),
                    "Result": (
                        f"{len(group['hits'])}/{group['evaluated']} picks matched"
                        if group["evaluated"]
                        else "Waiting for imported result"
                    ),
                }
            )
        st.subheader("Saved predictions and validation")
        st.dataframe(history_rows, hide_index=True, width="stretch")
