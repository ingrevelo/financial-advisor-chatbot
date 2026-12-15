"""
Fase 4 (ING-5) — embeddings de los chunks -> base vectorial pgvector.

Lee los chunks de `data/chunks/*.jsonl` (contrato en scripts/chunk_schema.py), genera
embeddings con OpenAI y hace upsert en Postgres + pgvector con sus metadatos, para que
el retriever (ING-6) pueda buscar por similitud y filtrar por empresa/año.

Decisiones a respetar (docs/FACT-Ingestion-Meeting-Agenda.md §4.3, §6.1):
  - Embeddings `text-embedding-3-small` (1536 dims, o 512 Matryoshka si la reunión lo
    confirma), con batching + backoff ante los rate limits (RPM/TPM) de OpenAI.
  - Vector store: Postgres + pgvector (ya decidido con el mentor). Upsert idempotente:
    re-correr no duplica.
  - Persistir los metadatos filtrables del chunk (ticker, year, page, section,
    is_table, is_ocr) para acotar la búsqueda antes del paso vectorial.
  - Conexión desde el entorno (DATABASE_URL / POSTGRES_*), nunca hardcodeada.

Owner: rol 4 (indexado). Portar desde el PoC (retrieval en memoria del PoC -> pgvector a escala).

openai y psycopg/pgvector se importan de forma *lazy* dentro de las funciones (ver extract_text.py).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
CHUNKS_DIR = REPO_ROOT / "data" / "chunks"

EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_BATCH_SIZE = 128


def load_chunks(chunks_dir: Path = CHUNKS_DIR) -> list[dict[str, Any]]:
    """Carga y valida los chunks de todos los .jsonl de `chunks_dir`.

    Valida cada chunk con scripts/chunk_schema.validate_chunk y aborta con un error
    claro si alguno no cumple el contrato (así un chunk mal formado no llega al índice).
    """
    from chunk_schema import validate_chunk  # local import: scripts/ no es paquete

    chunks: list[dict[str, Any]] = []
    for path in sorted(chunks_dir.glob("*.jsonl")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            chunk = json.loads(line)
            errors = validate_chunk(chunk)
            if errors:
                raise ValueError(f"{path.name}:{n} chunk inválido: {errors}")
            chunks.append(chunk)
    return chunks


def embed_chunks(
    chunks: list[dict[str, Any]],
    model: str = EMBEDDING_MODEL,
    dims: int | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> list[list[float]]:
    """Genera embeddings para el `text` de cada chunk, en lotes y con backoff.

    `dims=512` trunca (Matryoshka) si la reunión lo confirma; None usa el default del modelo.

    TODO (ING-5): implementar con el cliente de OpenAI (batching + retry/backoff RPM/TPM).
    """
    raise NotImplementedError(
        "ING-5: implementar embeddings en lotes con backoff (text-embedding-3-small)."
    )


def upsert_chunks(
    chunks: list[dict[str, Any]],
    embeddings: list[list[float]],
    conn_url: str | None = None,
) -> None:
    """Hace upsert idempotente de (chunk + embedding + metadatos) en pgvector.

    La clave de upsert es `chunk_id` (re-correr no duplica). `conn_url` por defecto se
    lee del entorno (DATABASE_URL). Crea la tabla/índice si no existen.

    TODO (ING-5): implementar con psycopg + pgvector (tabla, índice y upsert por chunk_id).
    """
    raise NotImplementedError(
        "ING-5: implementar upsert idempotente en pgvector (tabla + índice + ON CONFLICT chunk_id)."
    )


def index_corpus(chunks_dir: Path = CHUNKS_DIR, dims: int | None = None) -> None:
    """Orquesta load_chunks -> embed_chunks -> upsert_chunks sobre todo el corpus.

    TODO (ING-5): encadenar las tres etapas (load ya está implementado).
    """
    raise NotImplementedError("ING-5: encadenar load -> embed -> upsert.")


def main() -> None:
    ap = argparse.ArgumentParser(
        description="ING-5 — indexado de chunks en pgvector (esqueleto)."
    )
    ap.add_argument("--chunks", type=Path, default=CHUNKS_DIR, help="Carpeta con los .jsonl de chunks")
    ap.add_argument("--dims", type=int, default=None, help="Truncar embeddings a N dims (Matryoshka)")
    args = ap.parse_args()
    try:
        index_corpus(args.chunks, dims=args.dims)
    except NotImplementedError as exc:
        sys.exit(f"[esqueleto] {exc}")


if __name__ == "__main__":
    main()
