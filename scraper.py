"""Sync public draw metadata and download the result PDFs.

Run ``python scraper.py`` to sync draw listings and download missing PDFs into
the local ``pdfs`` directory.
"""

from __future__ import annotations

import argparse
import io
import logging
import os
import re
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

import pdfplumber
import psycopg2
import requests
from bs4 import BeautifulSoup
from predictor import (
    evaluate_first_prize_predictions,
    evaluate_saved_predictions,
    first_prize_predictions,
    load_first_prize_history,
    load_from_connection,
    resolve_database_url,
    save_daily_predictions,
    save_first_prize_predictions,
    today_in_india,
)

BASE_URL = "https://www.lotteryagent.kerala.gov.in"
RESULTS_PAGE_URL = f"{BASE_URL}/result/public/"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36"
    )
}
LOG = logging.getLogger("kerala_lottery.scraper")

DRAW_LABEL_RE = re.compile(
    r"^(?P<lottery>.+?)-\d{1,2}/\d{1,2}/\d{4}\s*"
    r"\((?P<draw_no>[A-Z]{1,3}\s*-\s*\d+)\)\s*$",
    re.IGNORECASE,
)
DATE_RE = re.compile(r"^\s*(\d{1,2})-(\d{1,2})-(\d{4})\s*$")
PDF_DATE_RE = re.compile(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{4}\b")
DRAW_NO_RE = re.compile(
    r"\b([A-Z]{1,3})\s*-\s*(\d+)(?:st|nd|rd|th)?\b",
    re.IGNORECASE,
)
TIER_RE = re.compile(
    r"(?:(\d{1,2})(?:st|nd|rd|th)\s+Prize|(Cons(?:olation)?)\s+Prize)",
    re.IGNORECASE,
)
TICKET_RE = re.compile(r"(?<![A-Z])([A-Z]{1,3})\s*(\d{6})(?!\d)", re.IGNORECASE)
FOUR_DIGIT_RE = re.compile(r"\b\d{4}\b")
AMOUNT_RE = re.compile(r"Rs\.?\s*:?\s*[\d,]+(?:\s*(?:crore|lakh|lakhs))?\s*/?-?", re.IGNORECASE)
FOOTER_RE = re.compile(
    r"(?im)^\s*(?:the prize winners\b|directorate\b|next\s+.+?\s+draw\b|"
    r"this is a digitally signed\b|page\s+\d+\b|it support\b|authenticity\b|"
    r"\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2}:\d{2}\b).*?$"
)


@contextmanager
def database_connection(dsn: str | None = None):
    """Open and reliably close one Postgres connection."""
    conn = psycopg2.connect(resolve_database_url(dsn))
    try:
        yield conn
    finally:
        conn.close()


def list_result_rows(session: requests.Session | None = None) -> list[dict]:
    """Read the draw table and its download IDs, without downloading results."""
    client = session or requests.Session()
    response = client.get(RESULTS_PAGE_URL, headers=HEADERS, timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    rows = []

    table_rows = soup.select("#example tbody tr")
    row_cells = [tr.find_all("td") for tr in table_rows]
    if not row_cells:
        table_body = soup.select_one("#example tbody")
        flat_cells = table_body.find_all("td", recursive=False) if table_body else []
        if flat_cells:
            row_cells = [flat_cells[index : index + 4] for index in range(0, len(flat_cells), 4)]
        else:
            # Keep working if the site changes its table ID or wrapper markup.
            table_rows = [tr for tr in soup.find_all("tr") if tr.find_all("td")]
            row_cells = [tr.find_all("td") for tr in table_rows]

    for cells in row_cells:
        if len(cells) < 4:
            continue
        label = " ".join(cells[1].stripped_strings)
        match = DRAW_LABEL_RE.match(label)
        draw_date_match = DATE_RE.match(" ".join(cells[2].stripped_strings))
        download_link = next(
            (cell.select_one("a.download-link[data-item-id]") for cell in cells if cell.select_one("a.download-link[data-item-id]")),
            None,
        )
        if not download_link:
            download_link = next((cell.select_one("[data-item-id]") for cell in cells if cell.select_one("[data-item-id]")), None)
        item_id = download_link.get("data-item-id", "").strip() if download_link else ""
        if not item_id:
            # Some page revisions place the ID only in the click handler.
            handler = " ".join(str(cell) for cell in cells)
            id_match = re.search(
                r"\b([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b",
                handler,
                re.IGNORECASE,
            )
            item_id = id_match.group(1) if id_match else ""
        if not (match and draw_date_match and item_id):
            LOG.warning("Skipped an unrecognized draw-list row: %s", label)
            continue

        day, month, year = map(int, draw_date_match.groups())
        lottery = re.sub(r"\s+", " ", match.group("lottery")).strip(" -").upper()
        draw_no = re.sub(r"\s+", "", match.group("draw_no")).upper()
        rows.append(
            {
                "lottery": lottery,
                "draw_no": draw_no,
                "draw_date": date(year, month, day),
                "source_item_id": item_id,
                "source_url": f"{BASE_URL}/results/{item_id}",
            }
        )

    if not rows:
        title = soup.title.get_text(" ", strip=True) if soup.title else "(no page title)"
        row_count = len(soup.find_all("tr"))
        raise RuntimeError(
            "Could not parse any draw rows from the official page "
            f"(HTTP {response.status_code}, {row_count} table rows, title: {title!r}). "
            "The site may be returning a bot-check page or may have changed its markup."
        )
    return rows


def _result_pdf_path(row: dict, output_dir: Path | None = None) -> Path:
    destination = output_dir or Path(__file__).with_name("pdfs")
    filename = f"{row['draw_date'].isoformat()}_{row['lottery']}_{row['draw_no']}.pdf"
    filename = re.sub(r"[^A-Za-z0-9_.-]+", "_", filename)
    return destination / filename


def download_result_pdfs(
    rows: list[dict],
    output_dir: Path | None = None,
    session: requests.Session | None = None,
) -> tuple[int, int, list[str]]:
    """Download missing PDFs, keeping per-draw failures from stopping the batch."""
    client = session or requests.Session()
    destination = output_dir or Path(__file__).with_name("pdfs")
    destination.mkdir(parents=True, exist_ok=True)
    downloaded = skipped = 0
    failures = []

    for row in rows:
        path = _result_pdf_path(row, destination)
        if path.is_file() and path.read_bytes().startswith(b"%PDF-"):
            skipped += 1
            continue

        try:
            response = client.get(row["source_url"], headers=HEADERS, timeout=60)
            response.raise_for_status()
            if not response.content.startswith(b"%PDF-"):
                raise ValueError(
                    f"Endpoint returned content type {response.headers.get('Content-Type')!r}, not a PDF"
                )
            path.write_bytes(response.content)
        except Exception as exc:
            failures.append(f"{row['draw_no']}: download failed: {exc}")
            continue
        downloaded += 1

    return downloaded, skipped, failures


def extract_pdf_text(pdf_bytes: bytes) -> str:
    """Extract searchable text from a result PDF downloaded by the user."""
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    if not text.strip():
        raise ValueError("The PDF has no extractable text. It may be scanned or empty.")
    return text


def parse_result_text(text: str) -> list[dict]:
    """Extract prize tiers, ticket numbers and trailing 3/4 digits from PDF text."""
    markers = list(TIER_RE.finditer(text))
    if not markers:
        raise ValueError("No prize headings were found in the PDF text.")

    results = []
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(text)
        section = text[marker.end() : end]
        amount_match = AMOUNT_RE.search(section)
        amount = amount_match.group(0).strip() if amount_match else None
        body = AMOUNT_RE.sub(" ", section)
        body = FOOTER_RE.sub(" ", body)
        body = PDF_DATE_RE.sub(" ", body)
        tier = "CONS" if marker.group(2) else marker.group(1)
        tickets = ["".join(parts) for parts in TICKET_RE.findall(body)]
        if not tickets:
            tickets = FOUR_DIGIT_RE.findall(body)

        for ticket in dict.fromkeys(tickets):
            digits = re.sub(r"\D", "", ticket)
            if len(digits) < 3:
                continue
            results.append(
                {
                    "tier": tier,
                    "ticket": ticket.upper(),
                    "last4": digits[-4:].zfill(4),
                    "last3": digits[-3:].zfill(3),
                    "prize_amount": amount,
                }
            )

    if not results:
        raise ValueError("Prize headings were found, but no ticket numbers were extracted.")
    return results


def ensure_schema(conn) -> None:
    """Apply the checked-in schema, including additive upgrades for old installs."""
    schema_path = Path(__file__).with_name("schema.sql")
    with conn, conn.cursor() as cur:
        cur.execute(schema_path.read_text(encoding="utf-8"))


def sync_listing(conn, rows: list[dict]) -> tuple[int, int]:
    """Upsert draw metadata; results already in the database are left untouched."""
    inserted = updated = 0
    with conn, conn.cursor() as cur:
        for row in rows:
            cur.execute(
                """INSERT INTO draws (lottery, draw_no, draw_date, source_url, source_item_id)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (lottery, draw_no) DO UPDATE SET
                       draw_date = EXCLUDED.draw_date,
                       source_url = EXCLUDED.source_url,
                       source_item_id = EXCLUDED.source_item_id
                   WHERE draws.draw_date IS DISTINCT FROM EXCLUDED.draw_date
                      OR draws.source_url IS DISTINCT FROM EXCLUDED.source_url
                      OR draws.source_item_id IS DISTINCT FROM EXCLUDED.source_item_id
                   RETURNING (xmax = 0) AS was_inserted""",
                (row["lottery"], row["draw_no"], row["draw_date"], row["source_url"], row["source_item_id"]),
            )
            changed = cur.fetchone()
            if changed:
                if changed[0]:
                    inserted += 1
                else:
                    updated += 1
    return inserted, updated


def import_result_pdf(
    conn,
    draw_id: int,
    pdf_bytes: bytes,
    replace_existing: bool = False,
) -> int:
    """Import a locally downloaded PDF into one selected draw, idempotently."""
    text = extract_pdf_text(pdf_bytes)
    parsed = parse_result_text(text)
    with conn, conn.cursor() as cur:
        cur.execute("SELECT id, draw_no FROM draws WHERE id = %s", (draw_id,))
        draw = cur.fetchone()
        if draw is None:
            raise ValueError(f"Draw id {draw_id} does not exist.")
        expected = re.sub(r"[^A-Z0-9]", "", draw[1].upper())
        found = {
            re.sub(r"[^A-Z0-9]", "", f"{series}{number}".upper())
            for series, number in DRAW_NO_RE.findall(text)
        }
        if found and expected not in found:
            raise ValueError(
                f"This PDF references draw number(s) {', '.join(sorted(found))}, "
                f"not the selected {draw[1]}."
            )
        if replace_existing:
            cur.execute("DELETE FROM results WHERE draw_id = %s", (draw_id,))
        cur.executemany(
            """INSERT INTO results (draw_id, tier, ticket, last4, last3, prize_amount)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (draw_id, tier, ticket) DO UPDATE SET
                   last4 = EXCLUDED.last4,
                   last3 = EXCLUDED.last3,
                   prize_amount = EXCLUDED.prize_amount""",
            [
                (draw_id, item["tier"], item["ticket"], item["last4"], item["last3"], item["prize_amount"])
                for item in parsed
            ],
        )
        cur.execute("UPDATE draws SET imported_at = now() WHERE id = %s", (draw_id,))
    return len(parsed)


def import_downloaded_pdfs(
    conn,
    rows: list[dict],
    output_dir: Path | None = None,
    force: bool = False,
) -> tuple[int, int, int, list[str]]:
    """Import available PDFs, optionally replacing previously imported rows."""
    imported = skipped = ticket_rows = 0
    failures = []

    for row in rows:
        path = _result_pdf_path(row, output_dir)
        if not path.is_file():
            continue
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, imported_at FROM draws WHERE lottery = %s AND draw_no = %s",
                (row["lottery"], row["draw_no"]),
            )
            draw = cur.fetchone()
        if draw is None:
            failures.append(f"{row['draw_no']}: draw is missing from the database")
            continue
        if draw[1] is not None and not force:
            skipped += 1
            continue

        try:
            count = import_result_pdf(
                conn,
                draw[0],
                path.read_bytes(),
                replace_existing=force,
            )
        except Exception as exc:
            failures.append(f"{row['draw_no']}: import failed: {exc}")
            continue
        imported += 1
        ticket_rows += count

    return imported, skipped, ticket_rows, failures


def sync_download_import_results(
    conn,
    rebuild_results: bool = False,
    min_prize_amount: int = 5000,
    top: int = 5,
) -> dict:
    """Sync the listing, fetch missing PDFs, and import every available new result."""
    with requests.Session() as session:
        rows = list_result_rows(session)
        added, updated = sync_listing(conn, rows)
        if rebuild_results:
            rows_to_download = rows
        else:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT lottery, draw_no FROM draws WHERE imported_at IS NOT NULL"
                )
                imported_draws = set(cur.fetchall())
            rows_to_download = [
                row
                for row in rows
                if (row["lottery"], row["draw_no"]) not in imported_draws
            ]
        downloaded, pdfs_skipped, download_failures = download_result_pdfs(
            rows_to_download,
            session=session,
        )
        imported, imports_skipped, ticket_rows, import_failures = import_downloaded_pdfs(
            conn,
            rows,
            force=rebuild_results,
        )
        evaluated = evaluate_saved_predictions(conn)
        first_prize_evaluated = evaluate_first_prize_predictions(conn)
        history = load_from_connection(conn, min_prize_amount)
        predictions_saved = save_daily_predictions(
            conn,
            history,
            top=top,
            min_prize_amount=min_prize_amount,
        )
        first_prize_history = load_first_prize_history(conn)
        first_prize_target = today_in_india() + timedelta(days=1)
        first_prize_forecasts = first_prize_predictions(
            first_prize_history,
            first_prize_target,
            top=10,
        )
        first_prize_saved = save_first_prize_predictions(
            conn,
            first_prize_forecasts,
            first_prize_target,
        )

    return {
        "draws": len(rows),
        "added": added,
        "updated": updated,
        "downloaded": downloaded,
        "pdfs_skipped": pdfs_skipped,
        "imported": imported,
        "imports_skipped": imports_skipped,
        "ticket_rows": ticket_rows,
        "predictions_saved": predictions_saved,
        "predictions_evaluated": evaluated,
        "first_prize_predictions_saved": first_prize_saved,
        "first_prize_predictions_evaluated": first_prize_evaluated,
        "failures": download_failures + import_failures,
    }


def get_draws(conn) -> list[dict]:
    """Return every known draw with the number of imported result rows."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT d.id, d.lottery, d.draw_no, d.draw_date,
                      COUNT(r.id) AS result_count, d.imported_at
               FROM draws d
               LEFT JOIN results r ON r.draw_id = d.id
               GROUP BY d.id
               ORDER BY d.draw_date DESC, d.lottery"""
        )
        return [
            {
                "id": row[0],
                "lottery": row[1],
                "draw_no": row[2],
                "draw_date": row[3],
                "result_count": row[4],
                "imported_at": row[5],
            }
            for row in cur.fetchall()
        ]


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync the official Kerala lottery draw list.")
    parser.add_argument("--database-url", help="Postgres DSN; defaults to DATABASE_URL")
    parser.add_argument(
        "--rebuild-results",
        action="store_true",
        help="Reparse local PDFs and replace already imported result rows.",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with database_connection(args.database_url) as conn:
        ensure_schema(conn)
        stats = sync_download_import_results(conn, rebuild_results=args.rebuild_results)
    LOG.info(
        "Read %d draws; added %d, updated %d, unchanged %d.",
        stats["draws"],
        stats["added"],
        stats["updated"],
        stats["draws"] - stats["added"] - stats["updated"],
    )
    LOG.info(
        "Downloaded %d PDFs; skipped %d existing PDFs; imported %d draws "
        "(%d ticket rows); skipped %d already imported.",
        stats["downloaded"],
        stats["pdfs_skipped"],
        stats["imported"],
        stats["ticket_rows"],
        stats["imports_skipped"],
    )
    LOG.info(
        "Saved %d daily prediction picks; evaluated %d previous picks.",
        stats["predictions_saved"],
        stats["predictions_evaluated"],
    )
    LOG.info(
        "Saved %d first-prize picks; evaluated %d previous picks.",
        stats["first_prize_predictions_saved"],
        stats["first_prize_predictions_evaluated"],
    )
    for failure in stats["failures"]:
        LOG.warning("%s", failure)


if __name__ == "__main__":
    main()
