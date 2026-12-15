"""
Fase 2 (ING-1) — extracción masiva de PDF a JSON por página.

Extrae el texto de cada PDF del corpus a un JSON por documento a nivel de página,
preservando el número de página (base para citar y para `evidence_pages` del eval).

Contrato de salida (propuesta §1) — `data/extracted/{ticker}_{year}.json`:
    {
      "ticker": "NTAP", "company": "NetApp, Inc.", "year": 2022,
      "source_file": "NASDAQ_NTAP_2022.pdf",
      "pages": [ { "page": 1, "text": "...", "is_ocr": false }, ... ]
    }

Decisiones a respetar (ver docs/FACT-Ingestion-Meeting-Agenda.md §2 y §6.2):
  - Cuerpo con PyMuPDF; tablas con pdfplumber / find_tables() solo en páginas
    marcadas table-heavy por el EDA (data/tech_quality.csv).
  - Extraer bbox / banda-y de encabezado y pie (para que la limpieza no borre
    cifras confundidas con números de página).
  - OCR *gated*: solo en páginas escaneadas y verificando que agrega texto; marcar is_ocr.
  - Robustez: cada archivo en try/except, registrar el error y hacer checkpoint
    resumible (un PDF roto no debe abortar una corrida de horas).

Owner: rol 2 (extracción). Portar desde el PoC (fact-poc-resultados, bloques de extracción/OCR).

Las dependencias pesadas (fitz/PyMuPDF, pdfplumber, pytesseract) se importan de forma
*lazy* dentro de las funciones: así este módulo se importa solo con stdlib y la suite
de tests puede cargarlo en CI sin instalar el stack de ingesta.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = REPO_ROOT / "data" / "sample"
EXTRACTED_DIR = REPO_ROOT / "data" / "extracted"


def extract_document(pdf_path: Path) -> dict[str, Any]:
    """Extrae un PDF al dict a nivel de página del contrato de arriba.

    Cuerpo con PyMuPDF; tablas con pdfplumber en páginas table-heavy; OCR gated en
    páginas escaneadas. Devuelve el dict del documento (no escribe a disco).

    TODO (ING-1): implementar. Portar la lógica del PoC.
    """
    raise NotImplementedError(
        "ING-1: implementar extracción PDF -> JSON por página (PyMuPDF + pdfplumber + OCR gated + bbox)."
    )


def extract_corpus(
    input_dir: Path = SAMPLE_DIR,
    out_dir: Path = EXTRACTED_DIR,
    resume: bool = True,
) -> None:
    """Extrae todos los PDF de `input_dir` a `out_dir/{ticker}_{year}.json`.

    Envuelve cada archivo en try/except, registra el error y hace checkpoint para
    poder reanudar. Con `resume=True` salta los documentos ya extraídos.

    TODO (ING-1): implementar el runner por lotes resumible.
    """
    raise NotImplementedError(
        "ING-1: implementar el runner por lotes (try/except + checkpoint por archivo)."
    )


def main() -> None:
    ap = argparse.ArgumentParser(
        description="ING-1 — extracción masiva de PDF a JSON por página (esqueleto)."
    )
    ap.add_argument("--input", type=Path, default=SAMPLE_DIR, help="Carpeta con los PDF a extraer")
    ap.add_argument("--out", type=Path, default=EXTRACTED_DIR, help="Destino de {ticker}_{year}.json")
    ap.add_argument("--no-resume", action="store_true", help="Ignorar checkpoints y re-extraer todo")
    args = ap.parse_args()
    try:
        extract_corpus(args.input, args.out, resume=not args.no_resume)
    except NotImplementedError as exc:
        sys.exit(f"[esqueleto] {exc}")


if __name__ == "__main__":
    main()
