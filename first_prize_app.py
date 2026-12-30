"""Standalone Streamlit app for first-prize picks and measured results."""

import os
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

st.set_page_config(
    page_title="First-prize picks",
    page_icon=":material/looks_3:",
    layout="centered",
)

target_date = today_in_india() + timedelta(days=1)
st.title("First-prize picks")
st.subheader(f"For {target_date:%A, %B} {target_date.day}, {target_date.year}")
st.caption(
    "Ten ranked last-three-digit candidates for lotteries expected to draw tomorrow."
)
st.warning(
    "Lottery draws are random. These experimental frequency rankings do not improve "
    "the odds of any number winning."
)

database_url = os.getenv("DATABASE_URL")
if not database_url:
    try:
        database_url = st.secrets.get("DATABASE_URL")
    except FileNotFoundError:
        database_url = None

if not database_url:
    st.error(
        "The database is not configured. Set DATABASE_URL in Streamlit Cloud app "
        "secrets or in the local environment."
    )
    st.stop()

try:
    with database_connection(database_url) as conn:
        ensure_schema(conn)
        evaluate_first_prize_predictions(conn)
        history = load_first_prize_history(conn)
        forecasts = first_prize_predictions(history, target_date, top=10)
        saved_count = save_first_prize_predictions(conn, forecasts, target_date)
        prediction_log = get_first_prize_prediction_log(conn)
        prediction_stats = get_first_prize_prediction_stats(conn)
except psycopg2.OperationalError:
    st.error(
        "Could not connect to PostgreSQL. Check the DATABASE_URL secret and database "
        "availability."
    )
    st.stop()

if saved_count:
    st.caption(f"Saved {saved_count} picks in today's immutable forecast snapshot.")

if not forecasts:
    st.info(
        "No lottery is inferred to draw tomorrow from the imported first-prize history. "
        "The scheduled result sync may need to import more results."
    )
else:
    for lottery, forecast in sorted(forecasts.items()):
        with st.container(border=True):
            st.subheader(lottery.title())
            st.caption(
                f"{forecast['draws']} first-prize draws in history · "
                f"latest: {forecast['last_draw']}"
            )
            st.write("**Candidate last 3 digits:** " + ", ".join(forecast["last3"]))
            st.caption("Ranked candidates; leading zeroes are retained.")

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
                "Matches": ", ".join(group["hits"])
                or ("None" if group["evaluated"] else "Pending"),
                "Result": (
                    f"{len(group['hits'])}/{group['evaluated']} picks matched"
                    if group["evaluated"]
                    else "Waiting for imported result"
                ),
            }
        )
    st.subheader("Saved picks and results")
    st.dataframe(history_rows, hide_index=True, width="stretch")
