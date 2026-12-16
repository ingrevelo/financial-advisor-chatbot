"""
Fase 3 (ING-3) — limpieza + chunking del texto extraído.

Toma los JSON por página de `data/extracted/` (ver scripts/extract_text.py), limpia
el boilerplate y parte cada documento en chunks con metadatos, escribiendo
`data/chunks/{ticker}_{year}.jsonl` con el contrato congelado en scripts/chunk_schema.py.

Qué hace (cada regla cuenta lo que quita, en `doc["cleaning"]`, para poder medir su efecto):
  1. Encabezados / pies: se borran solo si se REPITEN en varias páginas (normalizando los
     dígitos) o si son un número de página. Un pie que no se repite (p. ej. una nota al pie
     con cifras) se conserva y se añade al cuerpo: ahí vive información real.
  2. De-hyphenation (`manage-\\nment` -> `management`), puntos guía de índice (`.....`),
     NBSP / ligaduras / espacios múltiples y saltos de línea excesivos.
  3. Páginas-tabla (>= 40 % de sus líneas terminan en cifra; también estados financieros leídos por OCR): se linealizan como
     `etiqueta: valor (año)` y salen enteras como un chunk (`is_table=True`). Partirlas cada
     500 palabras separaría etiquetas de sus cifras. Si la página abre con el título de un
     estado financiero, el chunk lleva `statement_type` (ver `detect_statement_type`).
  4. Texto corrido: ventanas de `size_tokens` palabras con `overlap` (equivalente a
     `DocumentSplitter(split_by="word")` de Haystack), SIEMPRE dentro de una página: así
     cada chunk tiene un `page` exacto para citar y para `evidence_pages` del eval.
  5. `--structural`: añade `section` ("Item 7 - Management's Discussion and Analysis")
     detectando los encabezados `Item N.` del 10-K; los informes anuales "glossy" sin
     Items quedan sin `section`.

El tamaño/estrategia final se elige MIDIENDO (ING-4), no acá. Solo stdlib: se importa en
CI sin instalar el stack de ingesta.

    python scripts/preprocess.py --extracted data/extracted --out data/chunks [--size 500 --overlap 50]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from chunk_schema import validate_chunk
from extract_text import VALUE_RE, _NUM_LINE_RE

REPO_ROOT = Path(__file__).resolve().parents[1]
EXTRACTED_DIR = REPO_ROOT / "data" / "extracted"
CHUNKS_DIR = REPO_ROOT / "data" / "chunks"

# Baseline de chunking (provisional; se confirma en ING-4).
DEFAULT_CHUNK_TOKENS = 500
DEFAULT_CHUNK_OVERLAP = 50

MIN_REPEAT_PAGES = 3        # una banda debe repetirse en >= 3 páginas para considerarse boilerplate
MIN_REPEAT_FRACTION = 0.15  # ... y en >= 15 % de las páginas del documento
MAX_TABLE_WORDS = 1500      # una tabla más larga se parte por filas (caso límite)
TABLE_PAGE_RATIO = 0.4      # una página es "de tabla" si >= 40 % de sus líneas terminan en cifra
MIN_TABLE_LINES = 8
TITLE_LINES = 6             # el título de un estado financiero está entre las primeras líneas de su página

_PAGE_NUM_RE = re.compile(r"^\s*(?:page\s+)?\d{1,3}(?:\s*(?:of|/)\s*\d{1,3})?\s*$", re.I)
_DOT_LEADER_RE = re.compile(r"(?:\s*\.){4,}")
_HYPHEN_RE = re.compile(r"([A-Za-z]{2,})-\n\s*([a-z]{2,})")
_YEAR_RE = re.compile(r"^(?:FY\s*)?((?:19|20)\d{2})$", re.I)
_ITEM_RE = re.compile(r"^\s*item\s+(\d{1,2}[a-c]?)\s*[.:\-–—]?\s*(.*)$", re.I)
_TRANS = str.maketrans({" ": " ", " ": " ", "​": "", "ﬁ": "fi", "ﬂ": "fl",
                        "ﬀ": "ff", "’": "'", "‘": "'", "“": '"', "”": '"'})
# Títulos de los estados financieros. Se comparan con la línea ENTERA, así una mención en
# una frase ("... in our consolidated balance sheets") o una línea del índice no cuentan.
_QUALIFIER = r"(?:(?:condensed|consolidated|combined) )"
_OF = r"statements? of "
_STATEMENT_TITLES = {
    statement_type: re.compile(pattern)
    for statement_type, pattern in {
        # sin calificativo, "Balance Sheet" suele ser el encabezado de una columna de una nota
        "balance_sheet": rf"{_QUALIFIER}+balance sheets?|{_QUALIFIER}*{_OF}financial (?:position|condition)",
        "income_statement": rf"{_QUALIFIER}+income statements?|{_QUALIFIER}*{_OF}(?:operations|income|earnings|loss)"
                            r"(?: and comprehensive (?:income|loss|earnings))?",
        "cash_flow": rf"{_QUALIFIER}*{_OF}cash flows?",
        "equity": rf"{_QUALIFIER}*{_OF}(?:changes in )?(?:[a-z ]+ and )?(?:(?:stockholders|shareholders|shareowners)'? )?"
                  r"(?:equity|deficit)(?: and comprehensive (?:income|loss))?",
        "other": rf"{_QUALIFIER}*{_OF}comprehensive (?:income|loss|earnings)",
    }.items()
}

ITEM_TITLES = {
    "1": "Business", "1A": "Risk Factors", "1B": "Unresolved Staff Comments", "1C": "Cybersecurity",
    "2": "Properties", "3": "Legal Proceedings", "4": "Mine Safety Disclosures",
    "5": "Market for Registrant's Common Equity", "6": "Selected Financial Data",
    "7": "Management's Discussion and Analysis", "7A": "Quantitative and Qualitative Disclosures About Market Risk",
    "8": "Financial Statements and Supplementary Data", "9": "Changes in and Disagreements With Accountants",
    "9A": "Controls and Procedures", "9B": "Other Information", "10": "Directors and Executive Officers",
    "11": "Executive Compensation", "12": "Security Ownership", "13": "Certain Relationships",
    "14": "Principal Accountant Fees and Services", "15": "Exhibits and Financial Statement Schedules",
}


# ----------------------------------------------------------------------------
# Limpieza
# ----------------------------------------------------------------------------
def _norm_band(line: str) -> str:
    """Clave de comparación de una línea de encabezado/pie: sin dígitos ni mayúsculas."""
    return re.sub(r"\s+", " ", re.sub(r"\d+", "#", line.lower())).strip()


def _clean_text(text: str, stats: Counter) -> str:
    """Reglas de texto (de-hyphenation, puntos guía, espacios). Cuenta cada regla en `stats`."""
    text = text.translate(_TRANS)
    text, n = _HYPHEN_RE.subn(r"\1\2", text)
    stats["hyphens_joined"] += n
    text, n = _DOT_LEADER_RE.subn(" ", text)
    stats["dot_leaders_removed"] += n
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def clean_document(doc: dict[str, Any]) -> dict[str, Any]:
    """Limpia un documento extraído (dict a nivel de página) y devuelve una copia limpia.

    Quita encabezados/pies repetidos y números de página, arregla de-hyphenation y puntos
    guía, y normaliza espacios. Un encabezado/pie que NO se repite se conserva dentro del
    texto (puede traer una nota al pie con cifras). El
    resultado trae `doc["cleaning"]` con el conteo por regla y los caracteres antes/después.
    """
    pages_in = doc.get("pages", [])
    n_pages = len(pages_in)
    threshold = max(MIN_REPEAT_PAGES, int(MIN_REPEAT_FRACTION * n_pages))

    # Líneas de banda que se repiten en suficientes páginas distintas.
    seen: Counter = Counter()
    for p in pages_in:
        keys = {_norm_band(ln) for band in ("header", "footer") for ln in (p.get(band) or "").splitlines() if ln.strip()}
        seen.update(keys)
    boilerplate = {k for k, c in seen.items() if c >= threshold}

    stats: Counter = Counter()
    pages_out: list[dict[str, Any]] = []
    for p in pages_in:
        stats["chars_before"] += len(p.get("text", "")) + len(p.get("header", "")) + len(p.get("footer", ""))
        head_keep: list[str] = []
        foot_keep: list[str] = []
        for band, keep in (("header", head_keep), ("footer", foot_keep)):
            for ln in (p.get(band) or "").splitlines():
                if not ln.strip():
                    continue
                if _PAGE_NUM_RE.match(ln):
                    stats["page_numbers_removed"] += 1
                elif _norm_band(ln) in boilerplate:
                    stats["header_footer_lines_removed"] += 1
                else:
                    keep.append(ln.strip())
                    stats["band_lines_kept"] += 1
        merged = "\n".join(part for part in ("\n".join(head_keep), p.get("text", ""), "\n".join(foot_keep)) if part)
        text = _clean_text(merged, stats)
        out = {k: v for k, v in p.items() if k not in ("header", "footer")}
        out["text"] = text
        stats["chars_after"] += len(text)
        pages_out.append(out)

    cleaned = {k: v for k, v in doc.items() if k != "pages"}
    cleaned["pages"] = pages_out
    cleaned["cleaning"] = dict(stats)
    return cleaned


# ----------------------------------------------------------------------------
# Tablas
# ----------------------------------------------------------------------------
def numeric_line_ratio(text: str) -> float:
    """Fracción de líneas no vacías que terminan en cifra (0 si hay menos de MIN_TABLE_LINES líneas)."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < MIN_TABLE_LINES:
        return 0.0
    return sum(1 for ln in lines if _NUM_LINE_RE.search(ln)) / len(lines)


def is_table_page(text: str) -> bool:
    """Página dominada por filas con cifras (estado financiero, tabla de notas, OCR de estados)."""
    return numeric_line_ratio(text) >= TABLE_PAGE_RATIO


def detect_statement_type(text: str) -> str | None:
    """Qué estado financiero abre la página (`chunk_schema.STATEMENT_TYPES`), o None.

    Ante la duda devuelve None: el campo es opcional y una etiqueta equivocada desviaría el
    boost de tablas del retriever. Una página que nombra varios estados (el índice) no tiene tipo.
    """
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    found = set()
    for line in lines[:TITLE_LINES]:
        title = re.sub(r"\([^)]*\)?|\b(?:continued|unaudited)\b", " ", line.lower())
        title = " ".join(title.split()).strip(" -–—:,.")
        found.update(t for t, pattern in _STATEMENT_TITLES.items() if pattern.fullmatch(title))
    return found.pop() if len(found) == 1 else None


def linearize_lines(text: str) -> str:
    """Página-tabla (una fila por línea) -> filas `etiqueta: valor (año)`.

    Una línea formada solo por años (`2021 2020 2019`) define las columnas; en cada fila, las
    cifras finales se emparejan con esos años por orden (robusto a las celdas `$` sueltas).
    Si no coinciden, queda `etiqueta: v1; v2`. Las líneas sin cifras (títulos, unidades) pasan tal cual.
    """
    years: list[str] = []
    out: list[str] = []
    for raw in text.splitlines():
        toks = raw.split()
        if not toks:
            continue
        if len(toks) >= 2 and all(_YEAR_RE.match(t) for t in toks):
            years = [_YEAR_RE.match(t).group(1) for t in toks]  # type: ignore[union-attr]
            out.append(raw.strip())
            continue
        i = len(toks)
        while i > 0 and VALUE_RE.match(toks[i - 1]):
            i -= 1
        label, values = " ".join(toks[:i]).strip(), [t for t in toks[i:] if t != "$"]
        if years and len(values) > len(years) and label:
            # "Level 1 100 200": sobran cifras al principio -> forman parte de la etiqueta.
            extra = len(values) - len(years)
            kept = [t for t in toks[i:] if t != "$"]
            label, values = f"{label} {' '.join(kept[:extra])}", kept[extra:]
        if not label or not values:
            out.append(raw.strip())
        elif years and len(values) == len(years):
            out.append(f"{label}: " + "; ".join(f"{v} ({y})" for v, y in zip(values, years)))
        else:
            out.append(f"{label}: " + "; ".join(values))
    return "\n".join(out)


# ----------------------------------------------------------------------------
# Chunking
# ----------------------------------------------------------------------------
def split_words(text: str, size: int, overlap: int) -> list[str]:
    """Ventanas de `size` palabras con `overlap` de solape; la última llega hasta el final."""
    if size <= 0 or not 0 <= overlap < size:
        raise ValueError("size debe ser > 0 y 0 <= overlap < size")
    words = text.split()
    if not words:
        return []
    step, out, start = size - overlap, [], 0
    while True:
        out.append(" ".join(words[start:start + size]))
        if start + size >= len(words):
            return out
        start += step


def detect_section(text: str) -> str | None:
    """Último encabezado `Item N.` de la página, como `Item 7 - Management's ...`.

    Una página con muchos Items (el índice del 10-K) no define sección.
    """
    hits = [(m.group(1).upper(), m.group(2).strip()) for ln in text.splitlines() if (m := _ITEM_RE.match(ln))]
    if not hits or len(hits) >= 5:
        return None
    num, tail = hits[-1]
    title = ITEM_TITLES.get(num)
    if title is None:
        return None
    return f"Item {num} - {title}"


def chunk_document(
    doc: dict[str, Any],
    size_tokens: int = DEFAULT_CHUNK_TOKENS,
    overlap: int = DEFAULT_CHUNK_OVERLAP,
    structural: bool = False,
) -> list[dict[str, Any]]:
    """Parte un documento limpio en chunks que cumplen scripts/chunk_schema.py.

    Texto corrido: ventanas de `size_tokens` palabras con `overlap`, dentro de cada página.
    Páginas-tabla: un chunk propio `is_table=True`, linealizado y sin
    partir. `structural=True` añade `section` según los Items del 10-K.
    """
    ticker, year = doc["ticker"], int(doc["year"])
    base = {"company": doc.get("company") or ticker, "ticker": ticker, "year": year,
            "source_file": doc.get("source_file") or f"{ticker}_{year}.pdf"}
    chunks: list[dict[str, Any]] = []
    section: str | None = None

    for p in doc["pages"]:
        page, is_ocr = int(p["page"]), bool(p.get("is_ocr"))
        text = (p.get("text") or "").strip()
        if structural:
            section = detect_section(text) or section
        n = 0

        def emit(body: str, is_table: bool, statement_type: str | None = None) -> None:
            nonlocal n
            if not body.strip():
                return
            n += 1
            ch: dict[str, Any] = {"chunk_id": f"{ticker.lower()}_{year}_p{page}_c{n:02d}", "text": body.strip(),
                                  **base, "page": page, "is_table": is_table, "is_ocr": is_ocr}
            if structural and section:
                ch["section"] = section
            if statement_type:
                ch["statement_type"] = statement_type
            chunks.append(ch)

        if text and is_table_page(text):
            # Página de cifras (estado financiero, nota): una fila por línea, un solo chunk de tabla.
            rows = linearize_lines(text).splitlines()
            kind = detect_statement_type(text)
            group: list[str] = []
            words = 0
            for ln in rows:
                w = len(ln.split())
                if group and words + w > MAX_TABLE_WORDS:  # caso límite: tabla enorme, se parte por filas
                    emit("\n".join(group), True, kind)
                    group, words = [], 0
                group.append(ln)
                words += w
            emit("\n".join(group), True, kind)
            continue
        for piece in split_words(text, size_tokens, overlap):
            emit(piece, False)
    return chunks


def chunk_corpus(
    extracted_dir: Path = EXTRACTED_DIR,
    out_dir: Path = CHUNKS_DIR,
    size_tokens: int = DEFAULT_CHUNK_TOKENS,
    overlap: int = DEFAULT_CHUNK_OVERLAP,
    structural: bool = False,
) -> dict[str, int]:
    """Limpia + chunkea todos los documentos de `extracted_dir` a `out_dir/{ticker}_{year}.jsonl`.

    Cada chunk se valida con `chunk_schema.validate_chunk`; un chunk inválido aborta ese
    documento (se informa y se sigue con el siguiente). Devuelve
    `{"docs": n, "chunks": n, "table_chunks": n, "failed": n}`.
    """
    extracted_dir, out_dir = Path(extracted_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    totals = {"docs": 0, "chunks": 0, "table_chunks": 0, "failed": 0}
    for path in sorted(extracted_dir.glob("*.json")):
        if path.name.startswith("_"):
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            chunks = chunk_document(clean_document(doc), size_tokens, overlap, structural)
            for ch in chunks:
                errs = validate_chunk(ch)
                if errs:
                    raise ValueError(f"{ch.get('chunk_id')}: {errs}")
            tmp = out_dir / (path.stem + ".jsonl.tmp")
            tmp.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in chunks), encoding="utf-8")
            os.replace(tmp, out_dir / (path.stem + ".jsonl"))
        except Exception as exc:
            totals["failed"] += 1
            print(f"ERROR {path.name}: {exc}", file=sys.stderr)
            continue
        totals["docs"] += 1
        totals["chunks"] += len(chunks)
        totals["table_chunks"] += sum(c["is_table"] for c in chunks)
        print(f"{path.stem}: {len(chunks)} chunks ({sum(c['is_table'] for c in chunks)} de tabla)")
    print(f"Listo: {totals}")
    return totals


def main() -> None:
    ap = argparse.ArgumentParser(description="ING-3 — limpieza + chunking a JSONL.")
    ap.add_argument("--extracted", type=Path, default=EXTRACTED_DIR, help="Carpeta con los JSON extraídos")
    ap.add_argument("--out", type=Path, default=CHUNKS_DIR, help="Destino de los .jsonl de chunks")
    ap.add_argument("--size", type=int, default=DEFAULT_CHUNK_TOKENS, help="Tamaño de chunk en palabras")
    ap.add_argument("--overlap", type=int, default=DEFAULT_CHUNK_OVERLAP, help="Solape en palabras")
    ap.add_argument("--structural", action="store_true", help="Añadir `section` según los Items del 10-K")
    args = ap.parse_args()
    totals = chunk_corpus(args.extracted, args.out, args.size, args.overlap, args.structural)
    sys.exit(1 if totals["failed"] else 0)


if __name__ == "__main__":
    main()
