"""
Fills a separate database with simulated data so the dashboard can be tested
without a live connection.

    python simulate.py            creates demo.db with 7 days of data
    DB_PATH=demo.db COLLECT=0 python app.py

The simulated numbers are invented. They follow a daily cycle per language
and include a sudden surge of Portuguese posts on day 5. The dashboard shows
a banner whenever it is running on simulated data.
"""

import math
import os
import sys
import time

import numpy as np

os.environ.setdefault("DB_PATH", "demo.db")
import db  # noqa: E402
import forecast  # noqa: E402

# language, posts per 10 minutes at average, peak hour in UTC,
# share tagged as English by mistake, share with no tag
LANGUAGES = [
    ("en", 900, 2, 0.00, 0.03),
    ("ja", 260, 13, 0.06, 0.02),
    ("pt", 180, 0, 0.12, 0.04),
    ("de", 90, 19, 0.15, 0.03),
    ("es", 80, 1, 0.14, 0.04),
    ("fr", 60, 19, 0.16, 0.03),
    ("ko", 30, 13, 0.10, 0.02),
    ("nl", 20, 19, 0.25, 0.05),
    ("it", 18, 19, 0.20, 0.04),
    ("zh", 15, 13, 0.12, 0.06),
    ("tl", 6, 13, 0.45, 0.08),
    ("uk", 6, 18, 0.30, 0.05),
]


def main(days=7, seed=4830):
    if os.path.exists(db.DB_PATH):
        os.remove(db.DB_PATH)
    db.init_db()
    rng = np.random.default_rng(seed)

    now = int(time.time())
    end = now // db.BUCKET_SECONDS * db.BUCKET_SECONDS
    start = end - days * 86400
    rows = []

    day_noise = {}
    for t in range(start, end + 1, db.BUCKET_SECONDS):
        hour = (t // 3600) % 24
        day = (t - start) // 86400
        for lang, rate, peak, wrong_en, untagged in LANGUAGES:
            if (lang, day) not in day_noise:
                day_noise[(lang, day)] = rng.lognormal(0, 0.08)
            cycle = 1 + 0.65 * math.cos(2 * math.pi * (hour - peak) / 24)
            surge = 2.5 if lang == "pt" and day == 4 and 18 <= hour <= 23 else 1.0
            total = rng.poisson(rate * cycle * day_noise[(lang, day)] * surge)

            short = rng.binomial(total, 0.15)
            n_untagged = rng.binomial(total - short, untagged)
            n_wrong = rng.binomial(total - short - n_untagged, wrong_en)
            n_right = total - short - n_untagged - n_wrong

            for declared, detected, n, mismatch in [
                (lang, "short", short, 0),
                ("none", lang, n_untagged, 0),
                ("en", lang, n_wrong, 1),
                (lang, lang, n_right, 0),
            ]:
                if n == 0:
                    continue
                if detected == "short":
                    rows.append((t, declared, "short", "na", 0, int(n)))
                    continue
                bands = rng.multinomial(n, [0.8, 0.15, 0.05])
                for band, k in zip(["high", "medium", "low"], bands):
                    if k:
                        rows.append((t, declared, detected, band, mismatch, int(k)))

    db.add_counts(rows)
    db.set_meta("simulated", 1)
    db.set_meta("latest_event_s", now)
    hours = forecast.process_completed_hours(now)
    print(f"Wrote {len(rows):,} rows to {db.DB_PATH} and processed {hours} hours of forecasts")


if __name__ == "__main__":
    main(days=int(sys.argv[1]) if len(sys.argv) > 1 else 7)
