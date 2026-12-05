"""
Hourly forecasts of post volume per language, corrected as actual counts arrive.

The model is a simple online seasonal model. For each language it keeps a
daily profile (the usual number of posts in each UTC hour) and a busyness
ratio (how much busier or quieter today is than usual). The forecast for the
next hour is the usual count for that hour times the current ratio.

After every completed hour the model compares the actual count with the usual
count, corrects the ratio, and updates the profile for that hour. On the first
day the profile is empty, so the model can only repeat the latest hour. Once
each hour of the day has been seen it anticipates the daily rise and fall of
activity, and the error drops. A naive baseline (next hour equals this hour)
is tracked alongside so the improvement can be judged fairly.
"""

import json
import logging
import time

import db

log = logging.getLogger("forecast")

HOUR = 3600
PROFILE_RATE = 0.3   # how fast the usual count for an hour of day follows new data
RATIO_RATE = 0.5     # how fast the busyness ratio follows new data
SPIKE_CAP = 1.3      # largest change one hour can make to the usual pattern
MIN_TRACK = 10       # a language starts being forecast after an hour with this many posts
ALL = "all"


class SeasonalModel:
    def __init__(self, state=None):
        state = state or {}
        self.profile = state.get("profile", [0.0] * 24)
        self.seen = state.get("seen", [0] * 24)
        self.ratio = state.get("ratio", 1.0)
        self.last_actual = state.get("last_actual")

    def to_json(self):
        return json.dumps({
            "profile": self.profile,
            "seen": self.seen,
            "ratio": self.ratio,
            "last_actual": self.last_actual,
        })

    @property
    def ready(self):
        return self.last_actual is not None

    def predict(self, hour_ts):
        """Typical volume for that hour of day, scaled by how busy things are right now."""
        h = (hour_ts // HOUR) % 24
        if self.seen[h] and self.profile[h] > 0:
            return max(0.0, self.profile[h] * self.ratio)
        # until this hour of day has been seen, fall back to the latest actual value
        return self.last_actual

    def update(self, hour_ts, actual):
        h = (hour_ts // HOUR) % 24
        y = float(actual)

        # correct the busyness ratio by comparing the actual count with the usual count
        if self.seen[h] and self.profile[h] > 0:
            observed = y / self.profile[h]
            self.ratio = RATIO_RATE * observed + (1 - RATIO_RATE) * self.ratio
            self.ratio = min(max(self.ratio, 0.2), 5.0)

        # update the usual count for this hour of day, a plain average at first
        # a one-off spike or drop is capped so it does not distort the usual pattern
        typical = y
        if self.seen[h] >= 2 and self.profile[h] > 0:
            typical = min(max(y, self.profile[h] / SPIKE_CAP), self.profile[h] * SPIKE_CAP)
        rate = max(PROFILE_RATE, 1 / (self.seen[h] + 1))
        self.profile[h] = rate * typical + (1 - rate) * self.profile[h]
        self.seen[h] += 1
        self.last_actual = y


def load_models():
    df = db.query("SELECT lang, state_json FROM model_state")
    return {row.lang: SeasonalModel(json.loads(row.state_json)) for row in df.itertuples()}


def save_models(models):
    now = int(time.time())
    db.executemany(
        "INSERT INTO model_state VALUES (?, ?, ?) "
        "ON CONFLICT (lang) DO UPDATE SET state_json = excluded.state_json, updated_at = excluded.updated_at",
        [(lang, m.to_json(), now) for lang, m in models.items()],
    )


def hour_counts(hour_ts):
    """Actual posts per detected language in one hour, plus how many 10 minute buckets had data."""
    df = db.query(
        """
        SELECT detected_lang AS lang, SUM(n) AS n, COUNT(DISTINCT bucket_start) AS buckets
        FROM post_counts
        WHERE bucket_start >= ? AND bucket_start < ? AND detected_lang != 'short'
        GROUP BY detected_lang
        """,
        (hour_ts, hour_ts + HOUR),
    )
    coverage = db.query(
        "SELECT COUNT(DISTINCT bucket_start) AS b FROM post_counts WHERE bucket_start >= ? AND bucket_start < ?",
        (hour_ts, hour_ts + HOUR),
    )["b"].iloc[0]
    counts = dict(zip(df["lang"], df["n"].astype(float)))
    counts[ALL] = float(df["n"].sum())
    return counts, int(coverage)


def process_hour(hour_ts, models):
    counts, coverage = hour_counts(hour_ts)
    complete = coverage >= HOUR // db.BUCKET_SECONDS

    if not complete:
        # a gap in collection, so the count is not a real measurement
        log.info("Hour %s has gaps (%s of 6 buckets), skipping updates", hour_ts, coverage)
        db.execute("DELETE FROM forecasts WHERE target_hour = ?", (hour_ts,))
        for m in models.values():
            m.last_actual = None
        return

    for lang, n in counts.items():
        if lang not in models and n >= MIN_TRACK:
            models[lang] = SeasonalModel()

    # record actual values against the forecasts made for this hour
    db.executemany(
        "UPDATE forecasts SET actual = ? WHERE target_hour = ? AND lang = ?",
        [(counts.get(lang, 0.0), hour_ts, lang) for lang in models],
    )

    for lang, m in models.items():
        m.update(hour_ts, counts.get(lang, 0.0))

    # forecast the next hour with the corrected model and with the naive baseline
    next_hour = hour_ts + HOUR
    now = int(time.time())
    rows = []
    for lang, m in models.items():
        pred = m.predict(next_hour)
        if pred is not None:
            rows.append((next_hour, lang, "model", pred, now))
        if m.last_actual is not None:
            rows.append((next_hour, lang, "baseline", m.last_actual, now))
    db.executemany(
        "INSERT OR REPLACE INTO forecasts (target_hour, lang, model, predicted, made_at) VALUES (?, ?, ?, ?, ?)",
        rows,
    )


def process_completed_hours(latest_event_s):
    """Runs every completed hour that has not been processed yet."""
    first = db.query("SELECT MIN(bucket_start) AS t FROM post_counts")["t"].iloc[0]
    if first is None or latest_event_s <= 0:
        return 0

    last_done = db.get_meta("last_processed_hour")
    start = int(last_done) + HOUR if last_done else (int(first) // HOUR + 1) * HOUR
    # an hour is finished once the stream has moved past its end
    limit = min(time.time() - 60, latest_event_s)
    end = int(limit // HOUR) * HOUR

    models = load_models()
    processed = 0
    for hour_ts in range(start, end, HOUR):
        process_hour(hour_ts, models)
        db.set_meta("last_processed_hour", hour_ts)
        processed += 1
    if processed:
        save_models(models)
    return processed


def forecast_ahead(hours=12):
    """Forecasts for the next few hours from the current model state."""
    last_done = db.get_meta("last_processed_hour")
    if not last_done:
        return {}
    base = int(last_done)
    models = load_models()
    return {
        lang: [(base + k * HOUR, m.predict(base + k * HOUR)) for k in range(1, hours + 1)]
        for lang, m in models.items()
        if m.ready
    }
