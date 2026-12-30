# Kerala Lottery Results Analyzer

A Streamlit app that stores Kerala lottery draw metadata and imported result numbers in PostgreSQL. It displays historical frequencies for the last three and four ticket digits; these are descriptive statistics, not predictions.

## Setup on Windows

From PowerShell in the project directory, create the virtual environment if needed and install the declared dependencies:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Create a PostgreSQL database once, replacing the example password with your PostgreSQL password:

```powershell
psql "postgresql://postgres:YOUR_PASSWORD@localhost:5432/postgres" -c "CREATE DATABASE lottery;"
```

Set the connection URL in each PowerShell session before running the app or scraper:

```powershell
$env:DATABASE_URL = "postgresql://postgres:YOUR_PASSWORD@localhost:5432/lottery"
```

The database must exist first. The scraper and app create or upgrade the tables automatically when they connect. Use the virtual-environment Python command shown below so PowerShell script execution policy does not need to be changed or the environment activated.

## Sync and Download

Run the scraper to read the public listing, sync draw metadata, download missing PDFs into `pdfs`, and import every available PDF not already processed:

```powershell
.\.venv\Scripts\python.exe .\scraper.py
```

It is safe to rerun: existing draw metadata is updated only when it changes, valid PDFs already in `pdfs` are skipped for downloading, and draws already imported are skipped. Existing PDFs that have not yet been imported are processed on the next run. Each PDF is checked against its draw number before its ticket rows are saved. Individual download or import failures are reported so they can be retried on a later run.

The **Sync, download, and import results** button in the app runs the same flow. The official site exposes a limited recent history, so sync regularly to archive draws before they leave the listing.

## Import Results

The normal sync flow imports downloaded PDFs automatically into PostgreSQL. The **Import a result PDF** uploader remains available for PDFs that are not in the public listing. Imported results are retained even after a draw disappears from the source page.

## Run the App and Predictor

Start the Streamlit app:

```powershell
.\.venv\Scripts\python.exe -m streamlit run .\app.py
```

Open the local URL printed by Streamlit. The app can show the draw archive before results are imported, but frequency rankings and the backtest need imported result rows.

The **First-prize picks** page shows ten ranked last-three-digit candidates for each lottery expected to draw tomorrow, based only on that lottery's imported first-prize history. Each day's picks are saved as an immutable snapshot in PostgreSQL when the page is viewed or the scraper syncs. After the target draw's first-prize results are imported, the next page view or scraper sync records matches and displays pick-level and forecast-level success rates. Its draw-day estimate uses the most common weekday in the archived first-prize draws. These are experimental frequency rankings, not reliable predictions or improved odds.

## Deploy the first-prize app privately

`first_prize_app.py` is a separate, phone-friendly Streamlit entry point. It reuses the same prediction logic and PostgreSQL schema as the analyzer, so only one copy of the archive and forecast history is needed. The existing analyzer remains available locally as before.

The included GitHub Actions workflow syncs the official listing, imports new PDFs, evaluates completed forecasts, and saves the next forecast six times per day, at approximately **05:45, 09:45, 13:45, 17:45, 21:45, and 01:45 India time**. GitHub can delay scheduled runs during busy periods, so an occasional manual run is still useful after official results are published. A run can also be started manually from the repository's Actions tab. Each runner only downloads PDFs for draws that are not already imported, and repeated runs are safe.

### One-time setup

1. Create a **private GitHub repository** and push this project to it. Keep `.streamlit/secrets.toml`, `.env`, database dumps, and credentials out of Git.
2. Create a Supabase project and copy its PostgreSQL **Session pooler** connection string (suitable for hosted runners and IPv4 networks). Keep the password private.
3. If you want to retain your existing local archive and prediction history, copy it to the new Supabase database before enabling the workflow. With PostgreSQL command-line tools installed, export from the existing database and import into a new, empty Supabase database:

   ```powershell
   pg_dump --no-owner --no-acl "LOCAL_DATABASE_URL" -f .\lottery-backup.sql
   psql "SUPABASE_DATABASE_URL" -v ON_ERROR_STOP=1 -f .\lottery-backup.sql
   ```

   Replace both quoted values locally; do not paste them into source files or commit the dump. If you start with a blank database instead, the first sync creates the schema and builds history from the results currently listed by the official site. Older draws no longer present in that listing will only be available if you migrate your existing database.
4. In GitHub repository **Settings → Secrets and variables → Actions**, add a repository secret named `DATABASE_URL` with the Supabase connection string.
5. Deploy `first_prize_app.py` from that private repository at [Streamlit Community Cloud](https://share.streamlit.io). Select private access in app settings and invite your own email as a viewer. Set the app secret to:

   ```toml
   DATABASE_URL = "your Supabase PostgreSQL connection string"
   ```

   The secret belongs in Streamlit Cloud's app settings, not in the repository. The private-app sharing controls and private-app availability are managed by Streamlit Community Cloud; follow its current plan limits.
6. Run **Actions → Daily lottery results and picks → Run workflow** once and check that the sync finishes successfully. The workflow requires the GitHub `DATABASE_URL` secret and the app requires the matching Streamlit Cloud secret.

The app evaluates and displays only snapshots saved before their target draws; pending picks are excluded from the measured success rate. The database is persistent across app restarts. A free hosting plan may have resource, sleep, or usage limits, so check the current Supabase and Streamlit Community Cloud terms and status.

To print frequency rankings in the terminal instead:

```powershell
.\.venv\Scripts\python.exe .\predictor.py
```

The predictor reads imported results from PostgreSQL. If no PDFs have been imported, it has no rankings to print.

## Check historical performance

The sidebar's **Minimum prize amount** defaults to ₹5,000. Rankings and comparisons use only imported prize results at or above that amount. Change the threshold to explore another prize floor.

Each app visit and scraper sync stores the day's ranked picks in PostgreSQL once per prediction date, lottery, target draw, threshold, and pick count. The **Daily predictions and results** table keeps those picks unchanged. After the target draw's PDF is imported, the next app visit or scraper sync marks each pick hit or miss and shows its measured hit rate. This lets you compare daily snapshots without using future results to create the earlier picks. The walk-forward section also shows historical hit rates beside a random baseline. These are measurements, not improved odds; lottery results remain random.

For local use, schedule the scraper command in Windows Task Scheduler. Keep `DATABASE_URL` configured for that scheduled process. The scraper syncs results, evaluates due predictions, and saves that day's snapshot. Forecast dates use India time so snapshots and target dates stay aligned on cloud runners.

### Compare first-prize ranking settings locally

Run the lower-variance pooled-digit model by default:

```powershell
$env:DATABASE_URL = "your PostgreSQL connection URI"
.\.venv\Scripts\python.exe .\first_prize_backtest.py --model v2
```

To validate against the smaller archive currently available locally:

```powershell
$env:DATABASE_URL = "your PostgreSQL connection URI"
.\.venv\Scripts\python.exe .\first_prize_backtest.py --model v2 --min-pooled-history 100
```

For the older exact-ending comparison, run:

```powershell
.\.venv\Scripts\python.exe .\first_prize_backtest.py --model v1
```

The v2 report uses future-only log loss against the uniform 1,000-ending baseline. The v1 report compares history windows, recency decay, weekday filtering, and candidate counts:

```powershell
$env:DATABASE_URL = "your PostgreSQL connection URI"
.\.venv\Scripts\python.exe .\first_prize_backtest.py
```

The report ranks each setting by model forecast hit rate minus the expected random forecast hit rate. It uses only earlier draws to generate every tested forecast, so it does not use the target draw as model input. Results are descriptive evidence only; a short sample can still vary substantially by chance.

If PDF parsing rules change, rebuild the stored result rows from the PDFs already in `pdfs` with:

```powershell
.\.venv\Scripts\python.exe .\scraper.py --rebuild-results
```

## How the Rankings Work

For each lottery, the app ranks last-three and last-four digit strings using recency-weighted counts from imported draws. Leading zeroes are retained (`0042`, `042`). Lottery draws are random, so historical frequency does not make a number more likely in a future draw. The optional walk-forward panel compares these rankings with random picks on past draws.
