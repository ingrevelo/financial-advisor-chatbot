"""
Milestone 2 (EDA) - restrict the S3 corpus to the technology companies in scope.

The companies are listed in `scripts/tech_companies.csv` (edit that file to change
the scope). The script writes a manifest of the matching PDFs to
data/tech_manifest.csv and prints coverage statistics. It can also download the
documents of one company.

Usage:
    python scripts/filter_tech_docs.py                          # manifest + summary
    python scripts/filter_tech_docs.py --download NTAP --year 2022

Reads AWS credentials from the local .env or the environment (never hard-coded).
Owner: Ingestion role.
"""

import argparse
import csv
import re
from collections import Counter
from pathlib import Path

from download_sample import BUCKET, PREFIX, get_client, list_all

ROOT = Path(__file__).resolve().parents[1]
COMPANIES_CSV = Path(__file__).with_name("tech_companies.csv")
MANIFEST = ROOT / "data" / "tech_manifest.csv"
DOWNLOAD_DIR = ROOT / "data" / "tech"

# File names are not uniform: ".PDF" in upper case, extra suffixes after the year
# (..._2019_<hash>.pdf) and old tickers inside the same company folder (BRCM/AVGO).
FILE_NAME = re.compile(r"_(?P<file_ticker>[A-Z.\-]+)_(?P<year>20\d\d)(?:_\w+)?\.pdf$", re.I)


def load_companies():
    with open(COMPANIES_CSV, encoding="utf-8", newline="") as f:
        return {row["folder"]: row for row in csv.DictReader(f)}


def build_manifest(objects, companies):
    """Keep the PDFs whose company folder is in scope. Returns a list of dicts."""
    rows = []
    for key, size in objects:
        folder, _, name = key[len(PREFIX):].partition("/")
        match = FILE_NAME.search(name)
        if folder not in companies or not match:
            continue
        company = companies[folder]
        rows.append(
            {
                "ticker": company["ticker"],
                "file_ticker": match["file_ticker"].upper(),
                "year": int(match["year"]),
                "group": company["group"],
                "folder": folder,
                "size_mb": round(size / 1024 / 1024, 2),
                "s3_key": key,
            }
        )
    return sorted(rows, key=lambda r: (r["ticker"], r["year"], r["s3_key"]))


def print_summary(rows, companies):
    years = Counter(r["year"] for r in rows)
    per_company = {}
    for r in rows:
        per_company.setdefault(r["ticker"], []).append(r["year"])
    complete = [t for t, y in per_company.items() if {2019, 2020, 2021} <= set(y)]
    duplicated = [t for t, y in per_company.items() if len(y) != len(set(y))]
    missing = sorted(c["ticker"] for c in companies.values() if c["ticker"] not in per_company)

    print(f"Companies in scope: {len(companies)} | with documents: {len(per_company)}")
    print(f"PDFs: {len(rows)} | total size: {sum(r['size_mb'] for r in rows):.0f} MB")
    print("PDFs per year: " + ", ".join(f"{y}={n}" for y, n in sorted(years.items())))
    print(f"Companies with 2019, 2020 and 2021: {len(complete)}")
    print(f"Companies with a duplicated year: {', '.join(duplicated) or 'none'}")
    print(f"Companies without documents: {', '.join(missing) or 'none'}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--download", metavar="TICKER", help="download this company's PDFs")
    parser.add_argument("--year", type=int, help="limit --download to one year")
    args = parser.parse_args()

    client = get_client()
    companies = load_companies()
    rows = build_manifest(list_all(client), companies)

    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    with open(MANIFEST, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    print_summary(rows, companies)
    print(f"Manifest written to {MANIFEST}")

    if args.download:
        wanted = [
            r for r in rows
            if r["ticker"] == args.download.upper() and args.year in (None, r["year"])
        ]
        DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
        for r in wanted:
            destination = DOWNLOAD_DIR / Path(r["s3_key"]).name
            client.download_file(BUCKET, r["s3_key"], str(destination))
            print(f"Downloaded {destination} ({r['size_mb']} MB)")
        if not wanted:
            print("No document matches that ticker/year.")


if __name__ == "__main__":
    main()
