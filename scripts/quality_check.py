"""
Milestone 2 (EDA) - quality scan of the in-scope technology PDFs.

For every PDF listed in data/tech_manifest.csv it streams the file from S3,
opens it with PyMuPDF and measures three things:
  * page count            -> to apply the "drop very short documents" rule,
  * extractable-text density (chars per page) -> to flag scanned / image-only
    reports that have no selectable text and would need OCR,
  * number of detected tables -> 10-K reports are table-heavy (financial
    statements, segment notes), so this tells us how much of the corpus needs
    table-aware extraction.

Writes data/tech_quality.csv (one row per PDF, appended as each finishes) and
prints the result of the proposed quality filter: how many documents it would
KEEP vs DROP.

Resumable: results are flushed to the CSV as soon as each PDF is analysed, and
on start-up any PDF already present in the CSV is skipped. So if the run is
interrupted (e.g. the session closes), just launch it again and it continues
where it left off.

Table detection is CPU-heavy (layout analysis), so the work is spread across a
process pool. Reads AWS credentials from the local .env (never hard-coded).
Owner: Ingestion role.
"""

import csv
import io
import os
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import pymupdf  # PyMuPDF

# Ensure this script's folder is importable (download_sample) in spawned workers.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from download_sample import BUCKET, get_client

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "data" / "tech_manifest.csv"
OUT = ROOT / "data" / "tech_quality.csv"

# Proposed quality filter thresholds (tune here).
MIN_PAGES = 30            # drop documents shorter than this
MIN_CHARS_PER_PAGE = 100  # below this the file is treated as scanned / image-only
WORKERS = 16              # the machine has plenty of cores; table detection is CPU-bound

FIELDNAMES = ["ticker", "year", "group", "size_mb", "s3_key", "pages",
              "chars_per_page", "text_pages", "tables", "table_pages",
              "verdict", "reason"]
_INT_FIELDS = ("pages", "chars_per_page", "text_pages", "tables", "table_pages")

# One S3 client per worker process (created in the pool initializer).
_CLIENT = None


def _init_worker():
    global _CLIENT
    _CLIENT = get_client()


def _analyse(doc_bytes):
    """Return (pages, total_chars, text_pages, table_count, table_pages)."""
    pages = total_chars = text_pages = table_count = table_pages = 0
    with pymupdf.open(stream=doc_bytes, filetype="pdf") as doc:
        pages = doc.page_count
        for page in doc:
            txt = page.get_text("text")
            total_chars += len(txt)
            if len(txt.strip()) >= 50:
                text_pages += 1
            try:
                n = len(page.find_tables().tables)
            except Exception:
                n = 0
            if n:
                table_count += n
                table_pages += 1
    return pages, total_chars, text_pages, table_count, table_pages


def process_row(r):
    """Worker: download one PDF and return its quality metrics."""
    buf = io.BytesIO()
    _CLIENT.download_fileobj(BUCKET, r["s3_key"], buf)
    pages, chars, text_pages, tables, tpages = _analyse(buf.getvalue())
    cpp = round(chars / pages) if pages else 0
    reasons = [name for name, hit in
               (("short", pages < MIN_PAGES), ("scanned", cpp < MIN_CHARS_PER_PAGE)) if hit]
    return {
        "ticker": r["ticker"], "year": r["year"], "group": r["group"],
        "size_mb": r["size_mb"], "s3_key": r["s3_key"], "pages": pages,
        "chars_per_page": cpp, "text_pages": text_pages, "tables": tables,
        "table_pages": tpages,
        "verdict": "drop" if reasons else "keep", "reason": ",".join(reasons) or "ok",
    }


def _load_done(path):
    """Read an existing (partial) CSV so a resumed run skips finished PDFs."""
    done = {}
    if path.exists():
        with open(path, encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                if not row.get("s3_key"):
                    continue
                for k in _INT_FIELDS:
                    try:
                        row[k] = int(row[k])
                    except (KeyError, ValueError, TypeError):
                        row[k] = 0
                done[row["s3_key"]] = row
    return done


def main():
    with open(MANIFEST, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))

    done = _load_done(OUT)
    todo = [r for r in rows if r["s3_key"] not in done]
    print(f"Manifest {len(rows)} PDFs | already done {len(done)} | to scan {len(todo)} "
          f"| {WORKERS} workers ({os.cpu_count()} cores)", flush=True)

    results = list(done.values())

    # Append incrementally so progress survives an interruption.
    new_file = not OUT.exists()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fout = open(OUT, "a", encoding="utf-8", newline="")
    writer = csv.DictWriter(fout, fieldnames=FIELDNAMES)
    if new_file:
        writer.writeheader()
        fout.flush()

    try:
        if todo:
            with ProcessPoolExecutor(max_workers=WORKERS, initializer=_init_worker) as ex:
                futures = {ex.submit(process_row, r): r for r in todo}
                for i, fut in enumerate(as_completed(futures), 1):
                    r = futures[fut]
                    try:
                        res = fut.result()
                    except Exception as e:
                        print(f"  [{i}/{len(todo)}] ERROR {r['ticker']}_{r['year']}: {e}", flush=True)
                        continue
                    writer.writerow(res)
                    fout.flush()
                    results.append(res)
                    print(f"  [{len(results)}/{len(rows)}] {res['ticker']}_{res['year']}: "
                          f"{res['pages']}p, {res['chars_per_page']} c/p, {res['tables']} tables "
                          f"-> {res['verdict']}", flush=True)
    finally:
        fout.close()

    if not results:
        print("No documents analysed.", flush=True)
        return

    results.sort(key=lambda r: (r["ticker"], r["year"]))
    keep = [r for r in results if r["verdict"] == "keep"]
    drop = [r for r in results if r["verdict"] == "drop"]
    pagelist = sorted(r["pages"] for r in results)
    with_tables = sum(1 for r in results if r["tables"] > 0)
    avg_tables = sum(r["tables"] for r in results) / len(results)
    avg_tpages = sum(r["table_pages"] for r in results) / len(results)

    print("\n==== QUALITY FILTER SCENARIO ====", flush=True)
    print(f"Thresholds: MIN_PAGES={MIN_PAGES}, MIN_CHARS_PER_PAGE={MIN_CHARS_PER_PAGE}", flush=True)
    print(f"Total analysed: {len(results)}", flush=True)
    print(f"KEEP: {len(keep)} | DROP: {len(drop)}", flush=True)
    print(f"  too short (<{MIN_PAGES}p): {sum('short' in r['reason'] for r in drop)}", flush=True)
    print(f"  scanned / no text:       {sum('scanned' in r['reason'] for r in drop)}", flush=True)
    print(f"Pages: min={pagelist[0]} median={pagelist[len(pagelist) // 2]} max={pagelist[-1]}", flush=True)
    print("\n---- TABLES ----", flush=True)
    print(f"Docs with >=1 detected table: {with_tables}/{len(results)}", flush=True)
    print(f"Avg tables/doc: {avg_tables:.1f} | avg pages-with-tables/doc: {avg_tpages:.1f}", flush=True)
    print("\n---- DROPPED DOCUMENTS ----", flush=True)
    for r in drop:
        print(f"  {r['ticker']}_{r['year']}: {r['pages']}p, {r['chars_per_page']} c/p ({r['reason']})", flush=True)
    print(f"\nWrote {OUT}", flush=True)


if __name__ == "__main__":
    main()
