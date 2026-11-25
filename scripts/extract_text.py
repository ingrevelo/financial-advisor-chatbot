"""
Milestone 3 — bulk PDF -> text extraction.

Downloads all PDFs from S3 and extracts their text (PyMuPDF / pdfplumber),
saving one .json per document with the raw text plus metadata
(company, ticker, year, source_file). Runs for hours -> use batching +
checkpoints so it can resume.

Owner: Ingestion role.
"""

# TODO (Milestone 3): implement extraction with checkpointing.
