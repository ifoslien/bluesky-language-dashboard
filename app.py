"""
Social Media Language Monitor

A live Gradio dashboard for trust and safety teams. It tracks which languages
people post in, how often the language tags on posts are wrong, and forecasts
hourly post volume per language so moderators who speak each language can be
scheduled ahead of demand.

Run locally with  python app.py
"""

import logging

import gradio as gr
import pandas as pd

import charts
import forecast
import pipeline

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

pipeline.start()

CSS = """
.kpi-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; }
.kpi { background: #fcfcfb; border: 1px solid #e8e7e2; border-radius: 10px; padding: 14px 16px; }
.kpi .value { font-size: 28px; font-weight: 650; color: #0b0b0b; line-height: 1.2; }
.kpi .name { font-size: 13px; color: #52514e; margin-top: 4px; }
.status { font-size: 13px; color: #52514e; }
.demo-banner { background: #fff4e5; border: 1px solid #f0c27a; border-radius: 8px; padding: 8px 12px; color: #6b4300; }
"""

# the charts are designed for a light background, so the page always opens in light mode
FORCE_LIGHT = """
() => {
    const url = new URL(window.location);
    if (url.searchParams.get("__theme") !== "light") {
        url.searchParams.set("__theme", "light");
        window.location.href = url.href;
    }
}
"""

INTRO = """
# Social Media Language Monitor

**For trust and safety teams at social media platforms.** Moderators can only review
posts in languages they read, and many posts carry the wrong language tag, which hides them
from language filters and sends reports to the wrong review queue. This dashboard shows which
languages people are posting in right now, how reliable the language tags are, and how many
posts to expect in each language over the next hours so moderation coverage can be planned.
"""

ABOUT = """
## Who this is for

Trust and safety and community operations teams at social media platforms. They need to decide

- how many moderators who read each language to schedule, and at which hours
- whether language tags can be trusted for routing reports and filtering feeds
- which language communities are growing faster than their moderation coverage

## Data sources

All data is stored in one SQLite database.

1. **Live public posts.** Posts come from Bluesky, used here as a representative sample of
public social media activity. Bluesky was chosen because it provides a free, open stream of all
public posts (the Jetstream service), and each post carries a language tag chosen by the user.
Most other large platforms restrict or charge for this kind of access. Post text is never stored.
Each post is reduced to its declared tag, the language detected from its text, a confidence level,
and a mismatch flag, then counted in 10 minute intervals.
2. **Speaker populations.** Estimated speakers of each language worldwide, built from the
Unicode CLDR territory data (country population times the share of people who use each language).

## Methods

- **Language detection.** The fastText language identification model (176 languages). Posts
with fewer than 20 letters (6 for Chinese, Japanese and Korean) are counted as too short to classify.
- **Forecasting.** For each language, an online seasonal model learns the usual number of posts
in each hour of the day and a ratio for how busy the current day is. After each hour it compares
its forecast with the actual count, corrects itself, and forecasts the next hour. A naive guess
(next hour equals this hour) is tracked as a baseline.

## Limitations

- Users of one platform are not representative of all social media users.
- Automatic language detection makes mistakes on short, mixed-language and informal posts.
- Speaker counts include second-language users and are rough estimates.
- The model learns a daily cycle only, and weekday versus weekend patterns are not yet modelled.
"""


def kpi_html(items):
    cards = "".join(
        f'<div class="kpi"><div class="value">{value}</div><div class="name">{name}</div></div>'
        for value, name in items
    )
    return f'<div class="kpi-row">{cards}</div>'


def status_html():
    s = pipeline.status()
    latest = pd.to_datetime(s["latest_event_s"], unit="s").strftime("%b %d %H:%M UTC") if s["latest_event_s"] else "none yet"
    if s["simulated"]:
        return '<div class="demo-banner">Running on simulated demo data, not live posts.</div>'
    state = "Connected to live stream" if s["connected"] else ("Reconnecting" if s["collecting"] else "Collection paused")
    return (
        f'<div class="status">{state} · latest post {latest} · '
        f'{s["posts_seen"]:,} posts processed since restart · refreshes every minute</div>'
    )


def language_choices():
    names = charts.language_names()
    return [(charts.label(code, names), code) for code in charts.top_languages(20)]


def forecast_choices():
    names = charts.language_names()
    tracked = set(forecast.load_models())
    ordered = [forecast.ALL] + [c for c in charts.top_languages(30) if c in tracked]
    return [(charts.label(code, names), code) for code in ordered]


def recommendations(range_label, confidence_label):
    names = charts.language_names()
    lines = ["## Suggested actions\n"]

    table = charts.tag_quality(range_label, confidence_label, min_posts=100)
    if not table.empty:
        worst = table.sort_values("wrong_pct", ascending=False).head(3)
        worst_text = ", ".join(f"{row.language} {row.wrong_pct:.0f}%" for row in worst.itertuples())
        lines.append(
            "**1. Suggest a language tag when the text does not match.** "
            f"The languages with the most wrongly tagged posts are {worst_text}. "
            "These posts are hidden from people who filter their feeds by language, and reports about "
            "them may reach moderators who cannot read them. Prompting users at posting time, or routing "
            "reports by detected language rather than the declared tag, would fix most of these cases.\n"
        )
        untagged = table.sort_values("untagged_pct", ascending=False).head(3)
        untagged_text = ", ".join(f"{row.language} {row.untagged_pct:.0f}%" for row in untagged.itertuples())
        lines.append(
            "**2. Fill in missing tags automatically.** "
            f"Untagged posts are most common in {untagged_text}. "
            "A detected language could be added as a default tag when confidence is high.\n"
        )

    top = [c for c in charts.top_languages(8)]
    upcoming = charts.upcoming(top)
    if not upcoming.empty:
        lines.append(
            "**3. Schedule moderators by forecast demand.** The table below shows expected posts per "
            "language for the next 12 hours. Coverage for each language should peak at its busiest hour, "
            "which differs by several hours between languages.\n"
        )

    surge = charts.surges()
    if not surge.empty:
        surge_text = ", ".join(
            f"{charts.label(r.lang, names)} ({r.actual:,.0f} posts vs {r.predicted:,.0f} expected)"
            for r in surge.itertuples()
        )
        lines.append(
            f"**4. Unusual activity in the last hour.** {surge_text}. A sudden rise in one language often "
            "means a news event or a wave of new users, and moderation demand in that language will rise too.\n"
        )
    else:
        lines.append(
            "**4. Watch for surges.** No language is currently more than 50% above its forecast. "
            "When one is, it will be flagged here.\n"
        )

    rep = charts.representation(range_label, confidence_label)
    if not rep.empty:
        low = rep.sort_values("per_million").head(3)
        low_text = ", ".join(low["label"])
        lines.append(
            f"**5. Prepare for growth in under-represented languages.** {low_text} have large speaker "
            "populations but few posts relative to their size. A sudden influx of these users would need "
            "moderators and tag support that may not exist yet.\n"
        )
    return "\n".join(lines), upcoming


def refresh(range_label, confidence_label, langs, fc_lang):
    langs = langs or charts.top_languages(4)
    k = charts.kpis(range_label, confidence_label)
    kpis = kpi_html([
        (f"{k['posts_last_hour']:,}", "posts in the last hour"),
        (f"{k['languages_last_hour']}", "languages active in the last hour"),
        (f"{k['wrong_tag_pct']:.1f}%", "of tagged posts carry the wrong language tag"),
        (f"{k['untagged_pct']:.1f}%", "of posts have no language tag"),
    ])

    summary = charts.error_summary(fc_lang)
    if summary and summary["recent_model"] is not None:
        items = [
            (f"{summary['early_model']:.1f}%", "forecast error in the first 24 hours"),
            (f"{summary['recent_model']:.1f}%", "forecast error in the last 24 hours"),
            (f"{summary['recent_baseline']:.1f}%", "naive guess error in the last 24 hours"),
            (f"{summary['hours']}", "hours forecast and checked so far"),
        ]
        fc_kpis = kpi_html(items)
    else:
        fc_kpis = kpi_html([("waiting", "forecasts are checked once each hour is complete")])

    rec_text, upcoming = recommendations(range_label, confidence_label)

    return (
        status_html(),
        kpis,
        charts.activity_chart(range_label, confidence_label, langs),
        charts.share_chart(range_label, confidence_label),
        charts.tag_quality_chart(range_label, confidence_label),
        charts.mismatch_pairs(range_label, confidence_label),
        charts.representation_chart(range_label, confidence_label),
        charts.representation_table(range_label, confidence_label),
        fc_kpis,
        charts.forecast_chart(fc_lang, range_label),
        charts.error_chart(fc_lang),
        charts.profile_chart(fc_lang),
        rec_text,
        upcoming,
    )


def update_choices(langs):
    choices = language_choices()
    values = langs or [c for _, c in choices[:4]]
    return gr.update(choices=choices, value=values), gr.update(choices=forecast_choices())


with gr.Blocks(title="Social Media Language Monitor") as demo:
    gr.Markdown(INTRO)
    status = gr.HTML()

    with gr.Row():
        range_dd = gr.Dropdown(list(charts.RANGES), value="Last 24 hours", label="Time range")
        conf_dd = gr.Dropdown(list(charts.CONFIDENCE), value="All detections", label="Language detection confidence")
        lang_dd = gr.Dropdown([], multiselect=True, max_choices=6, label="Languages to compare (up to 6)")

    with gr.Tab("Live activity"):
        kpi_box = gr.HTML()
        activity_plot = gr.Plot(show_label=False)
        share_plot = gr.Plot(show_label=False)

    with gr.Tab("Language tags"):
        gr.Markdown(
            "Each post is tagged with a language by its author, and many apps fill this in from the "
            "app's display language. Comparing the tag with the language detected from the text shows "
            "how often the tag is wrong."
        )
        tags_plot = gr.Plot(show_label=False)
        gr.Markdown("### Most common wrong tags")
        pairs_table = gr.Dataframe(interactive=False)

    with gr.Tab("Posts vs speakers"):
        gr.Markdown(
            "Combines the live posts with worldwide speaker estimates. Languages far below the median "
            "have many speakers but little activity on the platform, which is where sudden growth "
            "and moderation gaps are most likely."
        )
        rep_plot = gr.Plot(show_label=False)
        rep_table = gr.Dataframe(interactive=False)

    with gr.Tab("Forecast and correction"):
        gr.Markdown(
            "Every hour the model forecasts the next hour's posts for each language. When the hour ends "
            "it compares the forecast with the actual count and corrects itself. The error falls as it "
            "learns each language's daily pattern."
        )
        fc_dd = gr.Dropdown([("All languages", forecast.ALL)], value=forecast.ALL, label="Language")
        fc_kpi_box = gr.HTML()
        fc_plot = gr.Plot(show_label=False)
        err_plot = gr.Plot(show_label=False)
        profile_plot = gr.Plot(show_label=False)

    with gr.Tab("Recommendations"):
        rec_md = gr.Markdown()
        upcoming_table = gr.Dataframe(interactive=False)

    with gr.Tab("About"):
        gr.Markdown(ABOUT)

    inputs = [range_dd, conf_dd, lang_dd, fc_dd]
    outputs = [
        status, kpi_box, activity_plot, share_plot, tags_plot, pairs_table, rep_plot, rep_table,
        fc_kpi_box, fc_plot, err_plot, profile_plot, rec_md, upcoming_table,
    ]

    demo.load(update_choices, [lang_dd], [lang_dd, fc_dd]).then(refresh, inputs, outputs)
    for control in inputs:
        control.change(refresh, inputs, outputs)
    timer = gr.Timer(60)
    timer.tick(refresh, inputs, outputs)


if __name__ == "__main__":
    demo.launch(css=CSS, theme=gr.themes.Soft(), js=FORCE_LIGHT)
