"""
Builds speakers.csv, the second data source for the dashboard.

Source is the Unicode CLDR supplemental data (territoryInfo.json), which lists
each country's population and the percentage of that population that uses each
language. Multiplying the two and summing across countries gives an estimate of
the number of people who use each language worldwide.

Run once with  python build_speakers.py  and commit the resulting speakers.csv.
"""

import csv
import json
import urllib.request
from collections import defaultdict

TERRITORY_URL = (
    "https://raw.githubusercontent.com/unicode-org/cldr-json/main/"
    "cldr-json/cldr-core/supplemental/territoryInfo.json"
)
NAMES_URL = (
    "https://raw.githubusercontent.com/unicode-org/cldr-json/main/"
    "cldr-json/cldr-localenames-full/main/en/languages.json"
)

# codes that CLDR and the language detector spell differently
CODE_FIXES = {"nb": "no", "nn": "no", "fil": "tl", "iw": "he", "in": "id", "ji": "yi"}


def fetch_json(url):
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.load(response)


def main():
    territories = fetch_json(TERRITORY_URL)["supplemental"]["territoryInfo"]
    names = fetch_json(NAMES_URL)["main"]["en"]["localeDisplayNames"]["languages"]

    speakers = defaultdict(float)
    top_territory = {}

    for territory, info in territories.items():
        population = float(info.get("_population", 0))
        for code, details in info.get("languagePopulation", {}).items():
            base = code.split("_")[0].lower()
            base = CODE_FIXES.get(base, base)
            users = population * float(details.get("_populationPercent", 0)) / 100
            speakers[base] += users
            # remember the country with the most users of this language
            if users > top_territory.get(base, ("", 0))[1]:
                top_territory[base] = (territory, users)

    rows = []
    for code, total in speakers.items():
        if total < 1000:
            continue
        name = names.get(code) or names.get({"no": "nb", "tl": "fil"}.get(code, code)) or code
        rows.append({
            "lang": code,
            "language_name": name,
            "speakers": int(round(total)),
            "main_country": top_territory[code][0],
        })

    rows.sort(key=lambda r: r["speakers"], reverse=True)

    with open("speakers.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["lang", "language_name", "speakers", "main_country"])
        writer.writeheader()
        writer.writerows(rows)

    print(f"Wrote {len(rows)} languages to speakers.csv")
    for row in rows[:10]:
        print(f"{row['language_name']}: {row['speakers']:,}")


if __name__ == "__main__":
    main()
