"""
Collects public posts from the Bluesky Jetstream service and counts them by
declared language tag and detected language.

Post text is never stored. Each post is reduced to its declared tag, the
detected language, a confidence band and a mismatch flag, then added to a
10 minute bucket count in the database.
"""

import asyncio
import json
import logging
import os
import re
import threading
import time
from collections import Counter

import websockets
from fast_langdetect import LangDetectConfig, LangDetector

import db

log = logging.getLogger("collector")
logging.getLogger("fast_langdetect").setLevel(logging.WARNING)

# posts are capped at 300 characters, so the whole post is used for detection
detector = LangDetector(LangDetectConfig(max_input_length=None, model="lite"))

JETSTREAM_HOSTS = [
    "jetstream2.us-east.bsky.network",
    "jetstream1.us-east.bsky.network",
    "jetstream1.us-west.bsky.network",
    "jetstream2.us-west.bsky.network",
]
FLUSH_SECONDS = 30
MAX_REPLAY_HOURS = float(os.environ.get("MAX_REPLAY_HOURS", 2))

# a post needs this many letters before detection is trusted
MIN_LETTERS = 20
# scripts like Chinese and Japanese pack more meaning into each character
MIN_LETTERS_CJK = 6

# codes that the platform and the detector spell differently
CODE_FIXES = {"nb": "no", "nn": "no", "fil": "tl", "iw": "he", "in": "id", "ji": "yi"}

URL_RE = re.compile(r"https?://\S+|www\.\S+|\b\S+\.(com|org|net|io|app|social)\S*", re.I)
MENTION_RE = re.compile(r"@[\w.\-]+")
HASHTAG_RE = re.compile(r"#\S+")
CJK_RE = re.compile(r"[぀-ヿ㐀-鿿가-힯]")


def normalize_code(code):
    base = code.strip().lower().replace("_", "-").split("-")[0]
    return CODE_FIXES.get(base, base)


def clean_text(text):
    text = URL_RE.sub(" ", text)
    text = MENTION_RE.sub(" ", text)
    text = HASHTAG_RE.sub(" ", text)
    return " ".join(text.split())


def confidence_band(score):
    if score >= 0.8:
        return "high"
    if score >= 0.5:
        return "medium"
    return "low"


def classify_post(text, langs):
    """Returns (declared, detected, band, mismatch) for one post."""
    declared_set = [normalize_code(c) for c in (langs or []) if c and c.lower() != "und"]
    declared = declared_set[0] if declared_set else "none"

    cleaned = clean_text(text or "")
    letters = sum(ch.isalpha() for ch in cleaned)
    min_letters = MIN_LETTERS_CJK if CJK_RE.search(cleaned) else MIN_LETTERS

    if letters < min_letters:
        return declared, "short", "na", 0

    result = detector.detect(cleaned, model="lite", k=1)
    if not result:
        return declared, "short", "na", 0

    detected = normalize_code(result[0]["lang"])
    band = confidence_band(result[0]["score"])
    mismatch = int(bool(declared_set) and detected not in declared_set)
    return declared, detected, band, mismatch


class Collector:
    def __init__(self):
        self.counts = Counter()
        self.counts_lock = threading.Lock()
        self.cursor = None
        self.latest_event_s = 0.0
        self.posts_seen = 0
        self.connected = False
        self.started_at = time.time()
        self._stop = threading.Event()

    def handle_message(self, raw):
        msg = json.loads(raw)
        if msg.get("kind") != "commit":
            return
        commit = msg.get("commit", {})
        if commit.get("operation") != "create" or commit.get("collection") != "app.bsky.feed.post":
            return
        record = commit.get("record", {})
        time_us = msg["time_us"]
        bucket = int(time_us // 1_000_000 // db.BUCKET_SECONDS * db.BUCKET_SECONDS)

        key = (bucket, *classify_post(record.get("text", ""), record.get("langs")))
        with self.counts_lock:
            self.counts[key] += 1
        self.cursor = time_us
        self.latest_event_s = time_us / 1_000_000
        self.posts_seen += 1

    def flush(self):
        with self.counts_lock:
            pending, self.counts = self.counts, Counter()
        db.add_counts([(*key, n) for key, n in pending.items()])
        if self.cursor:
            db.set_meta("cursor", self.cursor)
            db.set_meta("latest_event_s", self.latest_event_s)

    def starting_cursor(self):
        saved = db.get_meta("cursor")
        if not saved:
            return None
        saved = int(saved)
        age_hours = (time.time() - saved / 1_000_000) / 3600
        if age_hours > MAX_REPLAY_HOURS:
            log.info("Saved cursor is %.1f hours old, starting from live", age_hours)
            return None
        return saved

    async def stream(self):
        attempt = 0
        self.cursor = self.starting_cursor()
        while not self._stop.is_set():
            host = JETSTREAM_HOSTS[attempt % len(JETSTREAM_HOSTS)]
            url = f"wss://{host}/subscribe?wantedCollections=app.bsky.feed.post"
            if self.cursor:
                url += f"&cursor={self.cursor}"
            try:
                async with websockets.connect(url, max_size=2**22, ping_interval=30) as ws:
                    log.info("Connected to %s", host)
                    self.connected = True
                    attempt = 0
                    async for raw in ws:
                        try:
                            self.handle_message(raw)
                        except Exception:
                            log.exception("Skipped a message that could not be parsed")
                        if self._stop.is_set():
                            break
            except Exception as exc:
                self.connected = False
                attempt += 1
                wait = min(60, 2 ** min(attempt, 6))
                log.warning("Stream error on %s (%s), retrying in %ss", host, exc, wait)
                await asyncio.sleep(wait)

    def _flush_loop(self):
        while not self._stop.wait(FLUSH_SECONDS):
            try:
                self.flush()
            except Exception:
                log.exception("Flush failed")

    def start(self):
        threading.Thread(target=lambda: asyncio.run(self.stream()), daemon=True).start()
        threading.Thread(target=self._flush_loop, daemon=True).start()

    def stop(self):
        self._stop.set()
        self.flush()
