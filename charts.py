"""
Queries and charts for the dashboard. Each function returns a pandas table or a plotly figure.
"""

import math
import time

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

import db
import forecast

BLUE = "#2a78d6"
ORANGE = "#eb6834"
AQUA = "#1baf7a"
GREY = "#8f8e88"
TEXT = "#0b0b0b"
TEXT_2 = "#52514e"
GRID = "#e8e7e2"
SURFACE = "#fcfcfb"

RANGES = {
    "Last 6 hours": 6,
    "Last 24 hours": 24,
    "Last 3 days": 72,
    "Last 7 days": 168,
    "All data": None,
}
CONFIDENCE = {
    "All detections": ("high", "medium", "low"),
    "Medium or high confidence (score 0.5 and up)": ("high", "medium"),
    "High confidence only (score 0.8 and up)": ("high",),
}


def latest_time():
    saved = db.get_meta("latest_event_s")
    return float(saved) if saved else time.time()


def window_start(range_label):
    hours = RANGES.get(range_label)
    if hours is None:
        return 0
    return int(latest_time() - hours * 3600)


def language_names():
    df = db.query("SELECT lang, language_name FROM speakers")
    names = dict(zip(df["lang"], df["language_name"]))
    names[forecast.ALL] = "All languages"
    names["none"] = "No tag"
    return names


def label(code, names):
    return f"{names.get(code, code)} ({code})" if code not in (forecast.ALL, "none") else names[code]


def style(fig, height=360, title=None):
    fig.update_layout(
        template="plotly_white",
        height=height,
        title=dict(text=title, x=0, xref="paper", y=0.98, yref="container", yanchor="top",
                   font=dict(size=15, color=TEXT)) if title else None,
        font=dict(family="Inter, system-ui, sans-serif", size=12, color=TEXT_2),
        paper_bgcolor=SURFACE,
        plot_bgcolor=SURFACE,
        margin=dict(l=10, r=20, t=90 if title else 40, b=10),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, title=None),
        hoverlabel=dict(bgcolor="white", font_size=12),
    )
    fig.update_xaxes(gridcolor=GRID, linecolor=GRID, zeroline=False)
    fig.update_yaxes(gridcolor=GRID, linecolor=GRID, zeroline=False)
    return fig


def empty_figure(message, height=300):
    fig = go.Figure()
    fig.add_annotation(text=message, showarrow=False, font=dict(size=14, color=TEXT_2))
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    return style(fig, height)


def counts(range_label, confidence_label):
    """All bucket counts in the window, with low confidence detections dropped if asked."""
    bands = CONFIDENCE[confidence_label] + ("na",)
    marks = ",".join("?" * len(bands))
    return db.query(
        f"SELECT * FROM post_counts WHERE bucket_start >= ? AND confidence_band IN ({marks})",
        (window_start(range_label), *bands),
    )


def top_languages(n=20):
    df = db.query(
        """
        SELECT detected_lang AS lang, SUM(n) AS n FROM post_counts
        WHERE detected_lang != 'short' AND bucket_start >= ?
        GROUP BY detected_lang ORDER BY n DESC LIMIT ?
        """,
        (int(latest_time() - 72 * 3600), n),
    )
    return list(df["lang"])


# live activity

def kpis(range_label, confidence_label):
    df = counts(range_label, confidence_label)
    last_hour = df[df["bucket_start"] >= latest_time() - 3600]
    classified = df[df["detected_lang"] != "short"]
    tagged = classified[classified["declared_lang"] != "none"]

    lang_counts = last_hour[last_hour["detected_lang"] != "short"].groupby("detected_lang")["n"].sum()
    return {
        "posts_last_hour": int(last_hour["n"].sum()),
        "languages_last_hour": int((lang_counts >= 5).sum()),
        "wrong_tag_pct": 100 * tagged.loc[tagged["mismatch"] == 1, "n"].sum() / max(tagged["n"].sum(), 1),
        "untagged_pct": 100 * classified.loc[classified["declared_lang"] == "none", "n"].sum()
        / max(classified["n"].sum(), 1),
    }


def activity_chart(range_label, confidence_label, langs):
    df = counts(range_label, confidence_label)
    df = df[df["detected_lang"].isin(langs)]
    if df.empty or not langs:
        return empty_figure("No posts yet for these languages and dates")

    names = language_names()
    hours = RANGES.get(range_label)
    step = db.BUCKET_SECONDS if hours and hours <= 24 else 3600
    df["t"] = df["bucket_start"] // step * step
    series = df.groupby(["detected_lang", "t"])["n"].sum().reset_index()
    series["time"] = pd.to_datetime(series["t"], unit="s")
    # the bucket still being filled would look like a sudden drop
    series = series[series["t"] + step <= latest_time()]
    if series.empty:
        return empty_figure("The first full 10 minutes of posts will appear here shortly")

    cols = 2 if len(langs) > 1 else 1
    rows = math.ceil(len(langs) / cols)
    fig = make_subplots(
        rows=rows, cols=cols, shared_xaxes=True,
        subplot_titles=[label(code, names) for code in langs],
        vertical_spacing=0.12 if rows > 1 else 0.05, horizontal_spacing=0.08,
    )
    unit = "10 minutes" if step == db.BUCKET_SECONDS else "hour"
    for i, code in enumerate(langs):
        s = series[series["detected_lang"] == code]
        fig.add_trace(
            go.Scatter(
                x=s["time"], y=s["n"], mode="lines", line=dict(color=BLUE, width=2),
                name=names.get(code, code), showlegend=False,
                hovertemplate="%{x|%b %d %H:%M} UTC<br>%{y:,} posts<extra>" + names.get(code, code) + "</extra>",
            ),
            row=i // cols + 1, col=i % cols + 1,
        )
    fig.update_annotations(font=dict(size=13, color=TEXT))
    style(fig, height=max(260, 220 * rows), title=f"Posts per {unit} by language written (UTC)")
    fig.update_yaxes(rangemode="tozero")
    return fig


def share_chart(range_label, confidence_label):
    df = counts(range_label, confidence_label)
    df = df[df["detected_lang"] != "short"]
    if df.empty:
        return empty_figure("No posts yet")
    names = language_names()
    totals = df.groupby("detected_lang")["n"].sum().sort_values(ascending=False)
    top = totals.head(12)
    other = totals.iloc[12:].sum()
    if other:
        top = pd.concat([top, pd.Series({"Other": other})])
    share = 100 * top / totals.sum()
    labels = [label(c, names) if c != "Other" else "Other languages" for c in share.index]

    fig = go.Figure(go.Bar(
        x=share.values[::-1], y=labels[::-1], orientation="h", marker_color=BLUE,
        text=[f"{v:.1f}%" for v in share.values[::-1]], textposition="outside",
        hovertemplate="%{y}<br>%{x:.1f}% of posts<extra></extra>",
    ))
    style(fig, height=420, title="Share of posts by language written")
    fig.update_xaxes(title="% of posts", range=[0, share.max() * 1.15])
    return fig


# language tags

def tag_quality(range_label, confidence_label, min_posts=50):
    df = counts(range_label, confidence_label)
    df = df[df["detected_lang"] != "short"]
    if df.empty:
        return pd.DataFrame()
    names = language_names()
    g = df.groupby("detected_lang")
    table = pd.DataFrame({
        "posts": g["n"].sum(),
        "wrong": df[df["mismatch"] == 1].groupby("detected_lang")["n"].sum(),
        "untagged": df[df["declared_lang"] == "none"].groupby("detected_lang")["n"].sum(),
    }).fillna(0)
    table = table[table["posts"] >= min_posts]
    table["correct"] = table["posts"] - table["wrong"] - table["untagged"]
    for col in ["correct", "wrong", "untagged"]:
        table[col + "_pct"] = 100 * table[col] / table["posts"]
    table["language"] = [label(c, names) for c in table.index]
    return table.sort_values("posts", ascending=False)


def tag_quality_chart(range_label, confidence_label):
    table = tag_quality(range_label, confidence_label)
    if table.empty:
        return empty_figure("Not enough posts yet")
    table = table.head(15).sort_values("wrong_pct")
    fig = go.Figure()
    for col, name, color in [
        ("correct_pct", "Tagged correctly", BLUE),
        ("wrong_pct", "Tagged as another language", ORANGE),
        ("untagged_pct", "No tag", GREY),
    ]:
        fig.add_trace(go.Bar(
            x=table[col], y=table["language"], orientation="h", name=name, marker_color=color,
            marker_line=dict(color=SURFACE, width=2),
            hovertemplate="%{y}<br>" + name + " %{x:.1f}%<extra></extra>",
        ))
    style(fig, height=520, title="How posts are tagged, by the language they are actually written in")
    fig.update_layout(barmode="stack", legend_traceorder="normal")
    fig.update_xaxes(title="% of posts", range=[0, 100])
    return fig


def mismatch_pairs(range_label, confidence_label, n=15):
    df = counts(range_label, confidence_label)
    df = df[df["detected_lang"] != "short"]
    if df.empty:
        return pd.DataFrame(columns=["Written in", "Tagged as", "Posts", "% of that language"])
    names = language_names()
    totals = df.groupby("detected_lang")["n"].sum()
    pairs = (
        df[df["mismatch"] == 1].groupby(["detected_lang", "declared_lang"])["n"].sum()
        .sort_values(ascending=False).head(n).reset_index()
    )
    return pd.DataFrame({
        "Written in": [label(c, names) for c in pairs["detected_lang"]],
        "Tagged as": [label(c, names) for c in pairs["declared_lang"]],
        "Posts": pairs["n"].astype(int),
        "% of that language": [
            round(100 * row.n / totals[row.detected_lang], 1) for row in pairs.itertuples()
        ],
    })


# posts vs speakers

def representation(range_label, confidence_label, n=20):
    df = counts(range_label, confidence_label)
    df = df[df["detected_lang"] != "short"]
    speakers = db.query("SELECT * FROM speakers")
    if df.empty or speakers.empty:
        return pd.DataFrame()
    hours = max((df["bucket_start"].max() - df["bucket_start"].min()) / 3600, 1)
    posts = df.groupby("detected_lang")["n"].sum().rename("posts").reset_index()
    merged = posts.merge(speakers, left_on="detected_lang", right_on="lang")
    merged = merged.sort_values("posts", ascending=False).head(n)
    merged["posts_per_day"] = merged["posts"] / hours * 24
    merged["per_million"] = merged["posts_per_day"] / (merged["speakers"] / 1e6)
    total_posts = merged["posts"].sum()
    total_speakers = merged["speakers"].sum()
    merged["post_share"] = 100 * merged["posts"] / total_posts
    merged["speaker_share"] = 100 * merged["speakers"] / total_speakers
    merged["label"] = merged["language_name"] + " (" + merged["lang"] + ")"
    return merged


def representation_chart(range_label, confidence_label):
    m = representation(range_label, confidence_label)
    if m.empty:
        return empty_figure("Not enough posts yet")
    m = m.sort_values("per_million")
    median = m["per_million"].median()
    fig = go.Figure(go.Bar(
        x=m["per_million"], y=m["label"], orientation="h", marker_color=BLUE,
        customdata=m[["speakers", "posts_per_day"]],
        hovertemplate=(
            "%{y}<br>%{x:,.1f} posts per day per million speakers"
            "<br>%{customdata[0]:,.0f} speakers worldwide<br>%{customdata[1]:,.0f} posts per day<extra></extra>"
        ),
    ))
    fig.add_vline(x=median, line=dict(color=TEXT_2, width=1, dash="dot"))
    fig.add_annotation(x=math.log10(median), y=1.02, yref="paper", text="median", showarrow=False,
                       font=dict(size=11, color=TEXT_2))
    style(fig, height=560, title="Posts per day for every million speakers worldwide")
    fig.update_xaxes(type="log", title="posts per day per million speakers (log scale)")
    return fig


def representation_table(range_label, confidence_label):
    m = representation(range_label, confidence_label)
    if m.empty:
        return pd.DataFrame()
    return pd.DataFrame({
        "Language": m["label"],
        "Speakers worldwide (millions)": (m["speakers"] / 1e6).round(1),
        "Posts per day": m["posts_per_day"].round(0).astype(int),
        "% of posts": m["post_share"].round(1),
        "% of speakers": m["speaker_share"].round(1),
    })


# forecast and correction

def forecast_table(lang):
    df = db.query(
        "SELECT target_hour, model, predicted, actual FROM forecasts WHERE lang = ? ORDER BY target_hour",
        (lang,),
    )
    return df


def rolling_error(df, window=24):
    """Rolling error over the last 24 forecasts, as a % of actual posts."""
    out = []
    for model, g in df.dropna(subset=["actual"]).groupby("model"):
        g = g.sort_values("target_hour").copy()
        g["abs_err"] = (g["predicted"] - g["actual"]).abs()
        err = g["abs_err"].rolling(window, min_periods=6).sum()
        act = g["actual"].rolling(window, min_periods=6).sum()
        g["error_pct"] = 100 * err / act.where(act > 0)
        out.append(g)
    return pd.concat(out) if out else pd.DataFrame()


def forecast_chart(lang, range_label):
    df = forecast_table(lang)
    if df.empty:
        return empty_figure("Forecasts start after the first full hour of data")
    df = df[df["target_hour"] >= window_start(range_label) - 3600]
    df["time"] = pd.to_datetime(df["target_hour"], unit="s")
    names = language_names()

    actual = df[df["model"] == "model"].dropna(subset=["actual"])
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=actual["time"], y=actual["actual"], name="Actual posts", mode="lines",
        line=dict(color=TEXT, width=2),
        hovertemplate="%{x|%b %d %H:00} UTC<br>Actual %{y:,.0f}<extra></extra>",
    ))
    for model, name, color, dash in [
        ("model", "Forecast (learning model)", BLUE, "solid"),
        ("baseline", "Naive guess (same as last hour)", ORANGE, "dot"),
    ]:
        s = df[df["model"] == model]
        fig.add_trace(go.Scatter(
            x=s["time"], y=s["predicted"], name=name, mode="lines",
            line=dict(color=color, width=2, dash=dash),
            hovertemplate="%{x|%b %d %H:00} UTC<br>" + name + " %{y:,.0f}<extra></extra>",
        ))
    style(fig, height=380, title=f"Predicted vs actual posts per hour, {names.get(lang, lang)}")
    fig.update_yaxes(title="posts per hour", rangemode="tozero")
    return fig


def error_chart(lang):
    """Always shows the full history so the fall in error since the start is visible."""
    df = rolling_error(forecast_table(lang))
    if df.empty or df["error_pct"].dropna().empty:
        return empty_figure("The error measure appears after 6 hours of forecasts")
    df["time"] = pd.to_datetime(df["target_hour"], unit="s")
    fig = go.Figure()
    for model, name, color, dash in [
        ("model", "Learning model", BLUE, "solid"),
        ("baseline", "Naive guess", ORANGE, "dot"),
    ]:
        s = df[df["model"] == model]
        fig.add_trace(go.Scatter(
            x=s["time"], y=s["error_pct"], name=name, mode="lines",
            line=dict(color=color, width=2, dash=dash),
            hovertemplate="%{x|%b %d %H:00} UTC<br>" + name + " error %{y:.1f}%<extra></extra>",
        ))
    style(fig, height=320, title="Forecast error since collection began, averaged over the previous 24 hours (lower is better)")
    fig.update_yaxes(title="% of actual posts", rangemode="tozero")
    return fig


def error_summary(lang):
    df = forecast_table(lang).dropna(subset=["actual"])
    if df.empty:
        return None
    df = df.copy()
    df["abs_err"] = (df["predicted"] - df["actual"]).abs()
    first = df["target_hour"].min()
    last = df["target_hour"].max()

    def pct(part, model):
        p = part[part["model"] == model]
        return 100 * p["abs_err"].sum() / max(p["actual"].sum(), 1) if len(p) else None

    early = df[df["target_hour"] < first + 24 * 3600]
    recent = df[df["target_hour"] > last - 24 * 3600]
    return {
        "early_model": pct(early, "model"),
        "recent_model": pct(recent, "model"),
        "recent_baseline": pct(recent, "baseline"),
        "hours": int(df["target_hour"].nunique()),
    }


def profile_chart(lang):
    models = forecast.load_models()
    m = models.get(lang)
    if m is None or not any(m.seen):
        return empty_figure("The daily pattern appears once each hour has been seen")
    names = language_names()
    hours = list(range(24))
    values = [m.profile[h] if m.seen[h] else None for h in hours]
    fig = go.Figure(go.Bar(
        x=hours, y=values, marker_color=BLUE,
        hovertemplate="%{x}:00 UTC<br>usually %{y:,.0f} posts<extra></extra>",
    ))
    style(fig, height=300, title=f"Daily pattern the model has learned, {names.get(lang, lang)}")
    fig.update_xaxes(title="hour of day (UTC)", tickmode="linear", dtick=3)
    fig.update_yaxes(title="usual posts per hour", rangemode="tozero")
    return fig


def upcoming(langs, hours=12):
    """Forecast posts for the next few hours, one row per language."""
    ahead = forecast.forecast_ahead(hours)
    names = language_names()
    rows = []
    for lang in langs:
        if lang not in ahead:
            continue
        values = [v for _, v in ahead[lang]]
        times = [t for t, _ in ahead[lang]]
        peak = max(range(len(values)), key=lambda i: values[i] or 0)
        rows.append({
            "Language": label(lang, names),
            "Posts expected next hour": int(round(values[0] or 0)),
            f"Posts expected next {hours} hours": int(round(sum(v or 0 for v in values))),
            f"Busiest of the next {hours} hours (UTC)": pd.to_datetime(times[peak], unit="s").strftime("%H:00"),
        })
    return pd.DataFrame(rows)


def surges(threshold=1.5, min_posts=30):
    """Languages whose last completed hour was well above the forecast."""
    last = db.get_meta("last_processed_hour")
    if not last:
        return pd.DataFrame()
    df = db.query(
        "SELECT lang, predicted, actual FROM forecasts WHERE target_hour = ? AND model = 'model' AND actual IS NOT NULL",
        (int(last),),
    )
    df = df[(df["actual"] >= min_posts) & (df["actual"] > threshold * df["predicted"]) & (df["lang"] != forecast.ALL)]
    return df
