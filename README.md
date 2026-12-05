---
title: Social Media Language Monitor
emoji: 🌐
colorFrom: blue
colorTo: gray
sdk: gradio
sdk_version: 6.31.0
python_version: "3.12"
app_file: app.py
pinned: false
---

# Social Media Language Monitor

A live dashboard for trust and safety teams at social media platforms. It tracks which
languages people are posting in, how often the language tags on posts are wrong, and how
many posts to expect in each language over the next hours. Hourly forecasts are checked
against the actual counts as they arrive, and the model corrects itself after every hour.

Posts come from Bluesky, used as a representative sample of public social media activity
since it offers a free, open stream of all public posts with user-selected language tags.
Post text is never stored.

Live dashboard at https://huggingface.co/spaces/iafoslien/social-language-monitor

## What the dashboard shows

| Tab | Purpose |
| --- | --- |
| Live activity | Posts per 10 minutes for selected languages, share of posts by language, headline numbers |
| Language tags | How often each language is tagged correctly, tagged as another language, or untagged |
| Posts vs speakers | Posts per day for every million speakers worldwide, from the second data source |
| Forecast and correction | Predicted vs actual posts per hour, forecast error over time, the daily pattern the model has learned |
| Recommendations | Suggested actions based on the current data and a 12 hour forecast table for scheduling moderators |
| About | Audience, data sources, methods and limitations |

Filters for time range, detection confidence and languages apply across the tabs.

## Data sources

1. **Live posts** from the Bluesky Jetstream service (`wss://jetstream2.us-east.bsky.network`).
   No account or key is needed.
2. **Speaker populations** from the Unicode CLDR territory data, built into `speakers.csv`
   by `build_speakers.py`.

Both are stored in one SQLite database (`monitor.db`).

## Database design

| Table | One row per | Main columns |
| --- | --- | --- |
| post_counts | 10 minute bucket, declared tag, detected language, confidence band and mismatch flag | bucket_start, declared_lang, detected_lang, confidence_band, mismatch, n |
| speakers | language | lang, language_name, speakers, main_country |
| forecasts | target hour, language and model | target_hour, lang, model, predicted, actual |
| model_state | language | lang, state_json |
| meta | setting | key, value (stream cursor, last processed hour) |

Buckets older than 48 hours are merged into hourly buckets to keep the file small.

## Files

| File | Role |
| --- | --- |
| app.py | Gradio dashboard |
| pipeline.py | Starts collection and the hourly background jobs |
| collector.py | Reads the live stream, detects languages, counts posts |
| forecast.py | Hourly forecasting model and correction loop |
| charts.py | Queries and plotly charts |
| db.py | SQLite schema and helpers |
| backup.py | Saves the database to a Hugging Face dataset so history survives restarts |
| build_speakers.py | Builds speakers.csv from CLDR |
| simulate.py | Creates a demo database with simulated data for testing |
| speakers.csv | Speaker population data |

## Required libraries

Python 3.10 or newer (tested with Python 3.12), plus the packages in `requirements.txt`.

- gradio for the dashboard
- pandas and numpy for data handling
- plotly for charts
- websockets for the live stream
- fast-langdetect for language detection (fastText model, included in the package)
- huggingface_hub for the database backup

## Run it locally

```bash
git clone https://huggingface.co/spaces/iafoslien/social-language-monitor
cd social-language-monitor
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

With conda, replace the two environment lines with

```bash
conda create -n langmonitor python=3.12 -y
conda activate langmonitor
```

Open http://127.0.0.1:7860. Data collection starts straight away. The first forecasts appear
after the first full hour, and the error measure after about six hours.

To rebuild the speaker data (optional, `speakers.csv` is already included)

```bash
python build_speakers.py
```

### Try it with simulated data

To see every chart filled in without waiting for live data

```bash
python simulate.py
DB_PATH=demo.db COLLECT=0 python app.py
```

A banner shows when the dashboard is running on simulated data.

## Deploy to Hugging Face Spaces

Hugging Face now requires a PRO subscription to host a Gradio Space on CPU Basic hardware.
Free accounts can only create Static Spaces.

1. Subscribe to PRO at huggingface.co/pro.
2. Create an access token with write permission (Settings, Access Tokens).
3. Create a new Space with the Gradio SDK, the Blank template and CPU Basic hardware.
4. In the Space settings, under Variables and secrets, add a secret named `HF_TOKEN` with your
   token, and a variable named `BACKUP_REPO` with a dataset name such as
   `yourname/social-language-monitor-data`.
5. Upload the project files in the Files tab, or push them with git. Do not upload any `.db` files.
6. The Space builds and starts collecting. The public link is
   `https://huggingface.co/spaces/yourname/your-space-name`.

The backup dataset is created automatically as a private repository on the first hourly backup.

### Moving data collected locally

To start the Space with data already collected on your own computer, stop the local app,
create the dataset named in `BACKUP_REPO` as a private dataset, and upload your `monitor.db`
to it before the Space starts. The Space restores it on startup. If the Space starts within
two hours of the local app stopping, it also replays the posts missed in between.

### Keeping the history

Spaces on CPU Basic hardware can go to sleep after a period with no visitors, and they lose
local files when they restart. With `HF_TOKEN` and `BACKUP_REPO` set, the database is backed
up every hour and restored on startup. Hours missed while the Space was asleep are skipped by
the forecasting model rather than treated as zero. Visiting the dashboard at least once a day
keeps collection continuous.

## Reproducing the report results

The figures in the report come from the `forecasts` and `post_counts` tables. Forecast error is
the total absolute error divided by the total actual posts over the same hours, for example

```sql
SELECT model, SUM(ABS(predicted - actual)) / SUM(actual) AS error
FROM forecasts
WHERE lang = 'all' AND actual IS NOT NULL
GROUP BY model;
```

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| DB_PATH | monitor.db | Database file |
| COLLECT | 1 | Set to 0 to run the dashboard without collecting |
| MAX_REPLAY_HOURS | 2 | After a restart, replay missed posts from the stream if the gap is shorter than this |
| HF_TOKEN | none | Token for database backups |
| BACKUP_REPO | none | Dataset repository for database backups |
