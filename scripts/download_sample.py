"""
Milestone 2 (EDA) - download a small sample of PDFs from S3 to explore.

Goal: inspect a handful of real documents BEFORE committing to an extraction
library or a chunking strategy. It also lists the whole bucket prefix so we can
measure the real corpus size and infer the folder/naming structure.

Usage:  python scripts/download_sample.py --limit 15

Reads credentials and bucket info from the local .env (never hard-coded).
Owner: Ingestion role.
"""

import argparse
import os
import random
import sys
from collections import Counter
from pathlib import Path

import boto3
from botocore.config import Config
from dotenv import load_dotenv

# Load AWS_* and bucket settings from the local .env into the environment.
load_dotenv()

BUCKET = os.getenv("AWS_S3_BUCKET", "anyoneai-datasets")
PREFIX = os.getenv("AWS_S3_PREFIX", "nasdaq_annual_reports/")
# data/sample/ lives at the repo root; it is git-ignored.
OUT_DIR = Path(__file__).resolve().parents[1] / "data" / "sample"


def get_client():
    """Build an S3 client, failing early with a clear message if creds are missing."""
    key = (os.getenv("AWS_ACCESS_KEY_ID") or "").strip()
    secret = (os.getenv("AWS_SECRET_ACCESS_KEY") or "").strip()
    if not key or not secret or key.startswith("<"):
        sys.exit(
            "ERROR: AWS credentials not set. Edit the .env file and fill\n"
            "  AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY with the AnyoneAI values."
        )
    return boto3.client(
        "s3",
        aws_access_key_id=key,
        aws_secret_access_key=secret,
        config=Config(retries={"max_attempts": 3}),
    )


def list_all(client):
    """List every object under PREFIX (paginated). Returns a list of (key, size)."""
    objs = []
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=BUCKET, Prefix=PREFIX):
        for o in page.get("Contents", []):
            objs.append((o["Key"], o["Size"]))
    return objs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=15, help="How many PDFs to download")
    ap.add_argument("--random", action="store_true", help="Sample randomly across the whole corpus (not alphabetically)")
    ap.add_argument("--seed", type=int, default=42, help="Random seed for reproducibility")
    args = ap.parse_args()

    client = get_client()
    print(f"Listing s3://{BUCKET}/{PREFIX} ...")
    objs = list_all(client)
    pdfs = [(k, s) for k, s in objs if k.lower().endswith(".pdf")]
    print(f"Total objects under prefix: {len(objs)} | PDFs: {len(pdfs)}")

    if not pdfs:
        sys.exit("No PDFs found under the prefix. Check AWS_S3_PREFIX in .env.")

    # Corpus-level stats (useful for the vector-store / cost decisions).
    sizes = sorted(s for _, s in pdfs)
    mb = lambda b: b / (1024 * 1024)
    print(
        f"PDF size (MB): min={mb(sizes[0]):.2f} "
        f"median={mb(sizes[len(sizes) // 2]):.2f} "
        f"max={mb(sizes[-1]):.2f} total={mb(sum(sizes)):.1f}"
    )
    # How deep are the keys? Reveals if files are organized by company/year folders.
    depths = Counter(k[len(PREFIX):].count("/") for k, _ in pdfs)
    print(f"Path depth under prefix (number of '/'): {dict(sorted(depths.items()))}")
    print("Example keys:")
    for k, _ in pdfs[:5]:
        print("   ", k)

    # Pick which PDFs to download: random across the whole corpus, or the first N.
    if args.random:
        random.seed(args.seed)
        random.shuffle(pdfs)
        print(f"\nRandom sample across the corpus (seed={args.seed}).")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    to_get = pdfs[: args.limit]
    print(f"\nDownloading {len(to_get)} PDFs to {OUT_DIR} ...")
    for i, (key, size) in enumerate(to_get, 1):
        dest = OUT_DIR / f"{i:03d}_{Path(key).name}"
        client.download_file(BUCKET, key, str(dest))
        print(f"  [{i}/{len(to_get)}] {Path(key).name} ({mb(size):.2f} MB)")
    print("Done.")


if __name__ == "__main__":
    main()
