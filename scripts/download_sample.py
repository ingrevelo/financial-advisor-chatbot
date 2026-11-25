"""
Milestone 2 (EDA) — download a small sample of PDFs from S3 to explore.

Goal: inspect 50-100 real documents BEFORE committing to an extraction
library or a chunking strategy. Measures file sizes, page counts, and how
many PDFs are scanned images (which would need OCR).

Usage:  python download_sample.py --limit 100

Owner: Ingestion role (see README "Role split").
"""

# import argparse
# import boto3

# TODO (Milestone 2):
#   - Connect to S3 with boto3 using credentials from .env
#   - List objects under AWS_S3_PREFIX
#   - Download the first N PDFs into data/sample/
