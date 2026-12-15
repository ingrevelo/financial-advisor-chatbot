"""
Fase 3 (ING-3) — limpieza + chunking del texto extraído.

Toma los JSON por página de `data/extracted/` (ver scripts/extract_text.py), limpia
el boilerplate y parte cada documento en chunks con metadatos, escribiendo
`data/chunks/{ticker}_{year}.jsonl` con el contrato congelado en scripts/chunk_schema.py.

Decisiones a respetar (docs/FACT-Ingestion-Proposal.md §2-§3, Meeting-Agenda §2-§3):
  - Limpieza con Haystack `DocumentCleaner`: cabeceras/pies repetidos (usando las
    bandas bbox de la extracción), de-hyphenation, normalizar saltos de línea.
  - Tablas: linealizar cada fila como `etiqueta: valor (año)` conservando la página;
    las tablas-estado van como chunk propio (is_table=True), no se parten.
  - Chunking: baseline fijo 500/50 vía `DocumentSplitter`; la vía estructural por
    Item (1A/7/8) queda detrás de un flag hasta que la reunión la apruebe.
  - El tamaño/estrategia final se elige MIDIENDO (ING-4), no acá.

Owner: rol 3 (chunking), con rol 5 para la evaluación. Portar desde el PoC.

Haystack se importa de forma *lazy* dentro de las funciones (ver nota en extract_text.py).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
EXTRACTED_DIR = REPO_ROOT / "data" / "extracted"
CHUNKS_DIR = REPO_ROOT / "data" / "chunks"

# Baseline de chunking (provisional; se confirma en ING-4).
DEFAULT_CHUNK_TOKENS = 500
DEFAULT_CHUNK_OVERLAP = 50


def clean_document(doc: dict[str, Any]) -> dict[str, Any]:
    """Limpia un documento extraído (dict a nivel de página) in-place-equivalente.

    Quita cabeceras/pies repetidos, números de página y puntos de índice; arregla
    de-hyphenation y normaliza saltos. Devuelve el documento limpio.

    TODO (ING-3): implementar con Haystack DocumentCleaner + las bandas bbox.
    """
    raise NotImplementedError(
        "ING-3: implementar limpieza (DocumentCleaner + cabeceras/pies vía bbox + de-hyphenation)."
    )


def chunk_document(
    doc: dict[str, Any],
    size_tokens: int = DEFAULT_CHUNK_TOKENS,
    overlap: int = DEFAULT_CHUNK_OVERLAP,
    structural: bool = False,
) -> list[dict[str, Any]]:
    """Parte un documento limpio en chunks que cumplen scripts/chunk_schema.py.

    Baseline fijo `size_tokens`/`overlap`; `structural=True` activa el chunking por
    Items del 10-K. Las tablas-estado salen como chunk propio (is_table=True).
    Cada chunk debe pasar `chunk_schema.validate_chunk`.

    TODO (ING-3): implementar con DocumentSplitter + linealización de tablas.
    """
    raise NotImplementedError(
        "ING-3: implementar chunking (DocumentSplitter, tablas linealizadas como chunk propio)."
    )


def chunk_corpus(
    extracted_dir: Path = EXTRACTED_DIR,
    out_dir: Path = CHUNKS_DIR,
    size_tokens: int = DEFAULT_CHUNK_TOKENS,
    overlap: int = DEFAULT_CHUNK_OVERLAP,
    structural: bool = False,
) -> None:
    """Limpia + chunkea todos los documentos de `extracted_dir` a `out_dir/*.jsonl`.

    TODO (ING-3): orquestar clean_document -> chunk_document -> escribir JSONL validado.
    """
    raise NotImplementedError("ING-3: implementar el runner limpieza + chunking a JSONL.")


def main() -> None:
    ap = argparse.ArgumentParser(
        description="ING-3 — limpieza + chunking a JSONL (esqueleto)."
    )
    ap.add_argument("--extracted", type=Path, default=EXTRACTED_DIR, help="Carpeta con los JSON extraídos")
    ap.add_argument("--out", type=Path, default=CHUNKS_DIR, help="Destino de los .jsonl de chunks")
    ap.add_argument("--size", type=int, default=DEFAULT_CHUNK_TOKENS, help="Tamaño de chunk en tokens")
    ap.add_argument("--overlap", type=int, default=DEFAULT_CHUNK_OVERLAP, help="Solape en tokens")
    ap.add_argument("--structural", action="store_true", help="Chunking estructural por Item del 10-K")
    args = ap.parse_args()
    try:
        chunk_corpus(args.extracted, args.out, args.size, args.overlap, args.structural)
    except NotImplementedError as exc:
        sys.exit(f"[esqueleto] {exc}")


if __name__ == "__main__":
    main()
