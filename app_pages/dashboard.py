"""Run with ``streamlit run app.py``."""

from __future__ import annotations

from datetime import date

import psycopg2
import streamlit as st

from predictor import (
    evaluate_first_prize_predictions,
    evaluate_saved_predictions,
    get_prediction_log,
    load_from_connection,
    predictions_from_history,
    save_daily_predictions,
    walk_forward_validation,
)
from scraper import (
    RESULTS_PAGE_URL,
    database_connection,
    ensure_schema,
    get_draws,
    import_result_pdf,
    sync_download_import_results,
)

st.title("Kerala Lottery Results Analyzer")
st.caption("Build a local history of Kerala State Lottery draws and explore historical last-digit frequencies.")
st.warning(
    "Lottery draws are random. These frequency rankings are descriptive statistics, not reliable predictions; "
    "past results do not improve the odds of a future number."
)
top = st.sidebar.slider("Numbers to rank per digit length", 3, 10, 5)
prize_options = [100, 200, 500, 1000, 2000, 5000]
min_prize_amount = st.sidebar.selectbox(
    "Minimum prize amount (₹)",
    options=prize_options,
    index=prize_options.index(5000),
    format_func=lambda value: f"₹{value:,.0f}",
)

try:
    with database_connection() as conn:
        ensure_schema(conn)
        if st.button(
            "Sync, download, and import results",
            help="Syncs the public listing, downloads missing PDFs, and imports unprocessed results.",
        ):
            try:
                with st.spinner("Syncing draws, downloading PDFs, and importing results..."):
                    stats = sync_download_import_results(
                        conn,
                        min_prize_amount=min_prize_amount,
                        top=top,
                    )
            except Exception as exc:
                st.error(f"Could not complete the results sync: {exc}")
            else:
                st.success(
                    f"Read {stats['draws']} draws; downloaded {stats['downloaded']} PDFs; "
                    f"imported {stats['imported']} draws ({stats['ticket_rows']:,} ticket rows); "
                    f"already imported {stats['imports_skipped']}; "
                    f"saved {stats['predictions_saved']} daily picks and "
                    f"evaluated {stats['predictions_evaluated']} older picks; "
                    f"saved {stats['first_prize_predictions_saved']} first-prize picks and "
                    f"evaluated {stats['first_prize_predictions_evaluated']} older picks."
                )
                if stats["failures"]:
                    st.warning(f"{len(stats['failures'])} draw(s) could not be downloaded or imported:")
                    for failure in stats["failures"][:8]:
                        st.caption(failure)

        draws = get_draws(conn)
        completed = [d for d in draws if d["result_count"]]
        pending = [d for d in draws if not d["result_count"]]

        total_lotteries = len({d["lottery"] for d in draws})
        metric_cols = st.columns(3)
        metric_cols[0].metric("Lottery types", total_lotteries)
        metric_cols[1].metric("Draws archived", len(draws))
        metric_cols[2].metric("Draws with results", len(completed))
        if pending:
            st.caption(f"{len(pending)} archived draws still need their results imported.")

        st.subheader("Prize-filtered rankings")
        st.caption(
            f"Rankings use historical results with prizes of at least ₹{min_prize_amount:,.0f}. "
            "A daily snapshot is saved once for each lottery and target draw."
        )
        history = load_from_connection(conn, min_prize_amount)
        evaluate_saved_predictions(conn)
        predictions_saved = save_daily_predictions(
            conn,
            history,
            top=top,
            min_prize_amount=min_prize_amount,
        )
        predictions = predictions_from_history(history, top=top)
        if not predictions:
            st.info("No result PDFs have been imported yet. Use the sync button above to download and import the available results.")
        else:
            st.caption("Order is by estimated next draw date, inferred from each lottery's observed draw weekdays.")
            cards = st.columns(3)
            upcoming = sorted(
                predictions.items(),
                key=lambda item: (item[1]["next_draw"] or date.max, item[0]),
            )
            for index, (lottery, item) in enumerate(upcoming):
                with cards[index % len(cards)].container(border=True):
                    st.subheader(lottery.title())
                    st.caption(
                        f"{item['draws']} draws with results · latest {item['last_draw']}"
                        + (f" · next scheduled day ≈ {item['next_draw']}" if item["next_draw"] else "")
                    )
                    st.write("**Most frequent last 4 digits:** " + ", ".join(item["last4"]))
                    st.write("**Most frequent last 3 digits:** " + ", ".join(item["last3"]))
                if predictions_saved:
                    st.caption(f"Stored {predictions_saved} new prediction picks for today's snapshot.")

        st.subheader("Draw archive")
        if draws:
            st.dataframe(
                [
                    {
                        "Lottery": d["lottery"].title(),
                        "Draw no.": d["draw_no"],
                        "Draw date": d["draw_date"],
                        "Imported results": d["result_count"],
                        "Status": "Imported" if d["result_count"] else "PDF needed",
                    }
                    for d in draws
                ],
                hide_index=True,
                width="stretch",
            )
        else:
            st.info("No draw metadata yet. Use **Sync latest draw list** to get started.")

        with st.expander("Import a result PDF"):
            st.markdown(
                "The sync button downloads and imports PDFs for listed draws automatically. "
                "Use this uploader for a PDF that is not available from the listing."
            )
            st.link_button("Open official results page", RESULTS_PAGE_URL)
            if not draws:
                st.info("Sync the draw list first so the PDF can be assigned to a draw.")
            else:
                draw_by_label = {
                    f"{d['draw_date']} · {d['lottery'].title()} · {d['draw_no']} ({d['result_count']} result rows)": d
                    for d in draws
                }
                labels = list(draw_by_label)
                chosen_label = st.selectbox("Draw represented by this PDF", labels)
                uploaded = st.file_uploader("Result PDF", type=["pdf"], accept_multiple_files=False)
                if st.button("Import PDF", type="primary", disabled=uploaded is None):
                    try:
                        parsed_count = import_result_pdf(
                            conn,
                            draw_by_label[chosen_label]["id"],
                            uploaded.getvalue(),
                        )
                        evaluate_first_prize_predictions(conn)
                    except Exception as exc:
                        st.error(f"Could not import this PDF: {exc}")
                    else:
                        st.success(f"Imported {parsed_count} ticket entries for {chosen_label}.")
                        st.rerun()

        st.subheader("Walk-forward prediction validation")
        st.caption(
            "Each historical draw is tested using rankings built only from earlier draws. "
            "The report refreshes as new results are imported; early samples are small, and "
            "lottery outcomes remain random."
        )
        validation_summary = []
        validation_details = []
        for lottery, lottery_draws in history.items():
            records = walk_forward_validation(lottery_draws, min_history=3, top=top)
            if not records:
                continue

            summary = {"Lottery": lottery.title(), "Next estimated draw": predictions[lottery]["next_draw"]}
            for label, name in (("Last 4", "last4"), ("Last 3", "last3")):
                picks = sum(record[f"{name}_pick_count"] for record in records)
                matches = sum(record[f"{name}_match_count"] for record in records)
                expected_matches = sum(
                    record[f"{name}_random_pick_rate"] * record[f"{name}_pick_count"]
                    for record in records
                )
                successful_draws = sum(record[f"{name}_match_count"] > 0 for record in records)
                expected_successful_draws = sum(
                    record[f"{name}_random_any_hit_rate"] for record in records
                )
                summary[f"{label} hit rate"] = f"{matches}/{picks} ({matches / picks:.1%})"
                summary[f"{label} random baseline"] = f"{expected_matches / picks:.2%} per pick"
                summary[f"{label} draws with a hit"] = (
                    f"{successful_draws}/{len(records)} ({successful_draws / len(records):.1%})"
                )
                summary[f"{label} random draw baseline"] = (
                    f"{expected_successful_draws / len(records):.1%} of draws"
                )

            validation_summary.append(summary)
            for record in records:
                detail = {
                    "Date": record["draw_date"],
                    "Lottery": lottery.title(),
                }
                for label, name in (("Last 4", "last4"), ("Last 3", "last3")):
                    pick_count = record[f"{name}_pick_count"]
                    match_count = record[f"{name}_match_count"]
                    detail[f"{label} ranked"] = ", ".join(record[f"{name}_picks"])
                    detail[f"{label} matched"] = ", ".join(record[f"{name}_matches"]) or "None"
                    detail[f"{label} hit rate"] = f"{match_count}/{pick_count} ({match_count / pick_count:.1%})"
                validation_details.append(detail)

        if validation_summary:
            validation_summary.sort(
                key=lambda row: (row["Next estimated draw"] or date.max, row["Lottery"])
            )
            validation_details.sort(key=lambda row: (row["Date"], row["Lottery"]), reverse=True)
            st.dataframe(validation_summary, hide_index=True, width="stretch")
            st.dataframe(
                validation_details,
                hide_index=True,
                width="stretch",
                height=420,
            )
        else:
            st.info("Import at least four draws for a walk-forward validation sample.")

        st.subheader("Daily predictions and results")
        st.caption(
            "Saved picks remain unchanged. A snapshot is evaluated after its target draw's "
            "qualifying result PDF is imported."
        )
        grouped_predictions = {}
        for row in get_prediction_log(conn):
            key = (
                row["prediction_date"],
                row["target_draw_date"],
                row["lottery"],
                row["min_prize_amount"],
                row["top_n"],
                row["digit_length"],
            )
            group = grouped_predictions.setdefault(
                key,
                {"picks": [], "hits": 0, "evaluated": 0},
            )
            group["picks"].append((row["rank"], row["predicted_value"].strip()))
            if row["is_hit"] is not None:
                group["evaluated"] += 1
                group["hits"] += bool(row["is_hit"])

        prediction_log = []
        for key, group in grouped_predictions.items():
            snapshot_date, target_date, lottery, prize_floor, _, digits = key
            matches = group["hits"]
            evaluated = group["evaluated"]
            prediction_log.append(
                {
                    "Saved on": snapshot_date,
                    "Target draw": target_date,
                    "Lottery": lottery.title(),
                    "Prize floor": f"₹{prize_floor:,}",
                    "Digits": digits,
                    "Ranked picks": ", ".join(
                        value for _, value in sorted(group["picks"])
                    ),
                    "Observed hits": (
                        f"{matches}/{evaluated} ({matches / evaluated:.1%})"
                        if evaluated
                        else "Pending"
                    ),
                    "Evaluation": "Complete" if evaluated else "Waiting for draw results",
                }
            )
        prediction_log.sort(
            key=lambda row: (
                row["Saved on"],
                row["Target draw"],
                row["Lottery"],
                -row["Digits"],
            ),
            reverse=True,
        )
        if prediction_log:
            st.dataframe(
                prediction_log,
                hide_index=True,
                width="stretch",
                height=420,
            )
        else:
            st.info("No daily snapshots yet. Opening the app or running the scraper saves today's picks.")
except psycopg2.OperationalError as exc:
    st.error("Could not connect to PostgreSQL. Set DATABASE_URL and run `python scraper.py` to initialize and sync the database.")
    st.code(str(exc))
