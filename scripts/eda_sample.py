"""
Milestone 2 (EDA) - analyze the downloaded sample of PDFs.

For each document it measures: page count, extractable text length,
characters per page, number of embedded images, a "likely scanned" flag,
and rough token/chunk estimates. Then it prints a summary, extrapolates the
corpus size, and shows a text excerpt to eyeball extraction quality.

Usage:  python scripts/eda_sample.py
Owner: Ingestion role.
"""

import statistics as st
import sys
from pathlib import Path

import pymupdf  # PyMuPDF

# 10-K cover pages contain checkbox glyphs (U+2610/U+2612) that the default
# Windows console (cp1252) cannot encode; force UTF-8 so printing never crashes.
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

SAMPLE_DIR = Path(__file__).resolve().parents[1] / "data" / "sample"

CHARS_PER_TOKEN = 4          # rough heuristic: ~4 chars per token (English)
CHUNK_TOKENS = 500           # planned chunk size
SCANNED_CHARS_PER_PAGE = 100  # below this average -> likely a scanned/image page


def analyze(path):
    """Open one PDF and return a dict of EDA metrics."""
    doc = pymupdf.open(path)
    pages = doc.page_count
    text_len = 0
    img_count = 0
    for page in doc:
        text_len += len(page.get_text("text"))   # extractable text on the page
        img_count += len(page.get_images())       # embedded raster images
    doc.close()

    chars_per_page = text_len / pages if pages else 0
    likely_scanned = chars_per_page < SCANNED_CHARS_PER_PAGE
    est_tokens = text_len / CHARS_PER_TOKEN
    est_chunks = max(1, round(est_tokens / CHUNK_TOKENS))
    return dict(
        name=path.name, pages=pages, text_len=text_len,
        chars_per_page=chars_per_page, images=img_count,
        scanned=likely_scanned, est_tokens=est_tokens, est_chunks=est_chunks,
    )


def main():
    pdfs = sorted(SAMPLE_DIR.glob("*.pdf"))
    if not pdfs:
        print(f"No PDFs in {SAMPLE_DIR}. Run download_sample.py first.")
        return

    rows = [analyze(p) for p in pdfs]

    print(f"{'file':<40}{'pages':>6}{'chars/pg':>10}{'imgs':>6}{'scanned':>9}{'~chunks':>9}")
    print("-" * 80)
    for r in rows:
        print(
            f"{r['name'][:38]:<40}{r['pages']:>6}{r['chars_per_page']:>10.0f}"
            f"{r['images']:>6}{str(r['scanned']):>9}{r['est_chunks']:>9}"
        )

    n = len(rows)
    scanned = sum(1 for r in rows if r["scanned"])
    total_pages = sum(r["pages"] for r in rows)
    avg_chunks = sum(r["est_chunks"] for r in rows) / n

    print("\n=== SUMMARY ===")
    print(f"Documents analyzed:   {n}")
    print(f"Pages:                total={total_pages}  avg={total_pages / n:.0f}  "
          f"median={st.median([r['pages'] for r in rows]):.0f}")
    print(f"Likely scanned (OCR): {scanned}/{n} ({100 * scanned / n:.0f}%)")
    print(f"Avg chars/page:       {st.mean([r['chars_per_page'] for r in rows]):.0f}")
    print(f"Est. chunks/doc:      avg={avg_chunks:.0f} (@{CHUNK_TOKENS} tokens)")
    print(f"Extrapolation:        ~10,000 docs x {avg_chunks:.0f} chunks "
          f"-> ~{10000 * avg_chunks / 1000:.0f}k vectors")

    # Show an excerpt from the first non-scanned doc to eyeball extraction quality.
    for r, p in zip(rows, pdfs):
        if not r["scanned"]:
            doc = pymupdf.open(p)
            excerpt = " ".join(doc[0].get_text("text")[:600].split())
            doc.close()
            print(f"\n=== Extraction excerpt - {r['name']} (page 1) ===\n{excerpt}")
            break


if __name__ == "__main__":
    main()
