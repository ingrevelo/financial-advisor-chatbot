"""
Fase 2 (ING-1) — extracción masiva de PDF a JSON por página.

Extrae el texto de cada PDF del corpus a un JSON por documento a nivel de página,
preservando el número de página (base para citar y para `evidence_pages` del eval).

Contrato de salida — `data/extracted/{ticker}_{year}.json`:
    {
      "ticker": "NTAP", "company": "NetApp, Inc.", "year": 2022,
      "source_file": "NASDAQ_NTAP_2022.pdf",
      "toc": [[1, "Item 1. Business", 5], ...],            # solo si el PDF trae marcadores
      "pages": [
        { "page": 1, "text": "...", "is_ocr": false,
          "header": "...", "footer": "...",                # bandas aparte (ver abajo)
          "table_like": true }                             # página de cifras: una fila por línea
      ],
      "extraction": {"engine": "pymupdf", "n_pages": 79, "ocr_pages": [50, 51], "table_pages": [48, 50]}
    }

Decisiones (docs/FACT-Ingestion-Meeting-Agenda.md §2 y §6.2; medidas con
scripts/compare_extractors.py sobre 6 documentos):
  - Cuerpo con PyMuPDF por bloques en orden de lectura (0.7 s/doc; igual de preciso que
    pypdf/pdfplumber en cifras clave, pero ~20-60x más rápido).
  - Encabezado y pie (7 % superior / inferior de la página) se guardan en `header` /
    `footer`, NO dentro de `text`: así la limpieza borra solo lo que se repite entre
    páginas (o un número de página) y no una cifra real que cayó en esa banda.
  - Páginas-tabla (muchas líneas que terminan en cifra; estados financieros y notas): el
    texto se reconstruye fila por fila según la posición de las palabras
    (`Net revenues $ 2,122,245 $ 1,489,637`) y la página se marca `table_like`. Se probó
    `find_tables()` y se descartó: en las notas de FLWS fusiona varias filas en una celda y
    separa las etiquetas de sus cifras (y es lo más lento).
  - OCR *gated*: solo en páginas vacías (<50 caracteres) o dominadas por imagen
    (<1500 caracteres con >=40 % de cobertura de imagen), y solo se acepta si el OCR
    agrega al menos 200 caracteres; la página queda marcada `is_ocr: true`.
  - Robustez: cada PDF en try/except, errores a `_errors.jsonl`, escritura atómica y
    reanudable (un PDF roto no aborta una corrida de horas).

Las dependencias pesadas (pymupdf, tesseract) se importan de forma *lazy* dentro de las
funciones: así este módulo se importa solo con stdlib y la suite de tests lo carga en CI.

    python scripts/extract_text.py --input data/sample --out data/extracted --ocr --tables
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = REPO_ROOT / "data" / "sample"
EXTRACTED_DIR = REPO_ROOT / "data" / "extracted"
# Companies in scope: the one place where a ticker gets its name.
COMPANIES_CSV = Path(__file__).with_name("tech_companies.csv")

HEADER_BAND = 0.07        # fracción superior de la página que se trata como encabezado
FOOTER_BAND = 0.07        # fracción inferior que se trata como pie
MIN_PAGE_CHARS = 50       # menos que esto => página vacía (candidata a OCR)
IMAGE_PAGE_MAX_CHARS = 1500   # poco texto + mucha imagen => página-imagen (candidata a OCR)
IMAGE_COVERAGE = 0.4      # fracción mínima del área cubierta por imágenes (la p.51 de FLWS cubre justo 0.50)
OCR_MIN_GAIN = 200        # el OCR se acepta solo si agrega >= N caracteres
TABLE_MIN_NUMERIC_LINES = 12   # umbral para `looks_table_heavy`

# Con o sin prefijo NASDAQ_ (y tolerando un prefijo de hash de la descarga: `ab12cd34-NASDAQ_FLWS_2021`).
_FILE_RE = re.compile(r"(?:NASDAQ_)?(?P<ticker>[A-Za-z][A-Za-z0-9.\-]*?)_(?P<year>(?:19|20)\d{2})(?!\d)", re.I)
_NUM_LINE_RE = re.compile(r"\d[\d,.]*\)?\s*$")
# Token que es una cifra de estado financiero: 1,025.0 | (84) | 12% | $ | guiones de "sin valor".
# Exige grupos de miles bien formados, para que "30," (de "June 30,") no cuente como cifra.
VALUE_RE = re.compile(r"^(?:\$?\(?\$?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\)?%?|[–—-]{1,3}|\$)$")
COLUMN_GAP = 12.0   # pt; hueco horizontal a partir del cual un texto no numérico abre otra columna (en FLWS p.63 la nota queda a 23 pt de la tabla)


# ----------------------------------------------------------------------------
# Utilidades puras (sin dependencias; se prueban en CI)
# ----------------------------------------------------------------------------
def parse_filename(name: str) -> tuple[str, int] | None:
    """`NASDAQ_NTAP_2022.pdf` -> ("NTAP", 2022). Devuelve None si no calza.

    Tolera prefijos de la descarga (p. ej. `abcd1234-NASDAQ_FLWS_2021.pdf`).
    """
    stem = Path(name).stem
    m = _FILE_RE.search(stem)
    if not m:
        return None
    return m.group("ticker").upper(), int(m.group("year"))


def pretty_company(ticker: str, manifest: dict[str, str] | None = None) -> str:
    """Razón social si el manifiesto la trae; si no, el ticker (siempre un str no vacío)."""
    if manifest and manifest.get(ticker):
        return manifest[ticker]
    return ticker


def load_manifest(path: Path | None) -> dict[str, str]:
    """Lee un CSV con columnas `ticker` y (`company` | `name` | `company_name`) -> {ticker: company}.

    Si el archivo no existe o no trae esas columnas devuelve {} (el ticker hace de nombre).
    """
    if not path or not Path(path).exists():
        return {}
    out: dict[str, str] = {}
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            tk = (row.get("ticker") or row.get("Ticker") or "").strip().upper()
            nm = next((row[k].strip() for k in ("company", "name", "company_name", "Company", "Name")
                       if row.get(k) and row[k].strip()), "")
            if tk and nm:
                out.setdefault(tk, nm)
    return out


def load_aliases(path: Path) -> dict[str, str]:
    """{ticker antiguo: ticker actual} según la columna `aliases` (BRCM -> AVGO).

    Así los informes de una misma empresa quedan bajo un solo ticker.
    """
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return {
            alias.upper(): row["ticker"].strip().upper()
            for row in csv.DictReader(fh)
            for alias in (row.get("aliases") or "").split()
        }


def clean_text(text: str) -> str:
    """El texto sin caracteres NUL.

    PyMuPDF devuelve NUL para los glifos sin mapeo a Unicode (viñetas de algunas fuentes,
    como en NTAP 2022), y Postgres no acepta NUL en una columna TEXT.
    """
    return text.replace("\x00", "")


def looks_table_heavy(text: str) -> bool:
    """Heurística barata: muchas líneas que terminan en número (estados financieros)."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return sum(1 for ln in lines if _NUM_LINE_RE.search(ln)) >= TABLE_MIN_NUMERIC_LINES


def needs_ocr(n_chars: int, image_coverage: float) -> bool:
    """Página vacía, o con poco texto y mayormente imagen."""
    return n_chars < MIN_PAGE_CHARS or (n_chars < IMAGE_PAGE_MAX_CHARS and image_coverage >= IMAGE_COVERAGE)


def accept_ocr(n_before: int, n_ocr: int) -> bool:
    """El OCR solo se acepta si realmente agrega texto."""
    return (n_ocr - n_before) >= OCR_MIN_GAIN


def _split_blocks(
    blocks: list[tuple[float, float, float, float, str]],
    page_height: float,
) -> tuple[str, str, str]:
    """Separa bloques (x0,y0,x1,y1,texto) en (cuerpo, encabezado, pie).
    """
    head: list[str] = []
    body: list[str] = []
    foot: list[str] = []
    for x0, y0, x1, y1, txt in blocks:
        txt = txt.strip()
        if not txt:
            continue
        if y1 <= page_height * HEADER_BAND:
            head.append(txt)
        elif y0 >= page_height * (1 - FOOTER_BAND):
            foot.append(txt)
        else:
            body.append(txt)
    return "\n".join(body), "\n".join(head), "\n".join(foot)


# ----------------------------------------------------------------------------
# Extracción (PyMuPDF; import lazy)
# ----------------------------------------------------------------------------
def _image_coverage(page: Any) -> float:
    """Fracción del área de la página cubierta por imágenes."""
    area = max(page.rect.width * page.rect.height, 1e-9)
    covered = 0.0
    try:
        for img in page.get_image_info():
            x0, y0, x1, y1 = img["bbox"]
            covered += max(0.0, x1 - x0) * max(0.0, y1 - y0)
    except Exception:
        return 0.0
    return min(covered / area, 1.0)


def _ocr_page(page: Any, dpi: int = 200, lang: str = "eng") -> str:
    """OCR de una página con el Tesseract que PyMuPDF invoca (requiere `tesseract` instalado).

    Reconstruye las líneas a partir de las palabras (agrupadas por altura) para que la
    etiqueta de una fila de estado financiero quede junto a sus cifras:
    `Net income $ 118,652 $ 58,998`, no una palabra por línea.
    """
    tp = page.get_textpage_ocr(language=lang, dpi=dpi, full=True)
    words = page.get_text("words", textpage=tp)  # (x0, y0, x1, y1, palabra, bloque, línea, n)
    return _words_to_lines([(w[0], w[1], w[2], w[3], w[4]) for w in words])


def _words_to_lines(
    words: list[tuple[float, float, float, float, str]],
    split_gap: float | None = None,
    mid_x: float = 0.0,
) -> str:
    """Agrupa palabras (x0,y0,x1,y1,texto) en líneas por solapamiento vertical, de izquierda a derecha.

    Con `split_gap`, una línea se corta donde hay un hueco horizontal > `split_gap` Y la palabra
    siguiente no es una cifra (empieza otra columna de texto, p. ej. una nota al lado de una tabla).
    Las cifras tras un hueco siguen unidas a su etiqueta (`Net revenues .... 2,122,245`). Los
    segmentos se emiten columna izquierda primero (x0 < `mid_x`) y luego la derecha.
    """
    rows: list[list[tuple[float, float, float, float, str]]] = []
    for w in sorted(words, key=lambda w: (w[1] + w[3]) / 2):
        yc, h = (w[1] + w[3]) / 2, max(w[3] - w[1], 1e-9)
        if rows:
            last = rows[-1]
            lyc = sum((x[1] + x[3]) / 2 for x in last) / len(last)
            if abs(yc - lyc) <= 0.5 * h:
                last.append(w)
                continue
        rows.append([w])
    if split_gap is None:
        return "\n".join(" ".join(x[4] for x in sorted(r, key=lambda x: x[0])) for r in rows).strip()

    segs: list[tuple[int, int, str]] = []  # (columna, nº de fila, texto)
    for ri, r in enumerate(rows):
        r = sorted(r, key=lambda x: x[0])
        cur = [r[0]]
        parts = []
        for w in r[1:]:
            if w[0] - cur[-1][2] > split_gap and not VALUE_RE.match(w[4]):
                parts.append(cur)
                cur = [w]
            else:
                cur.append(w)
        parts.append(cur)
        for part in parts:
            segs.append((0 if part[0][0] < mid_x else 1, ri, " ".join(x[4] for x in part)))
    segs.sort(key=lambda s: (s[0], s[1]))
    return "\n".join(s[2] for s in segs).strip()


def _table_page_text(page: Any) -> str:
    """Texto de una página-tabla reconstruido fila por fila a partir de la posición de las palabras.

    Medido sobre FLWS: `find_tables()` fusiona las filas de varias notas en una sola celda
    (etiquetas en una, cifras en otra) y pierde qué cifra va con qué fila; agrupar las
    palabras por altura conserva `Net revenues $ 2,122,245 $ 1,489,637` en una línea.
    Excluye las bandas de encabezado y pie (van aparte).
    """
    h = page.rect.height
    words = [(w[0], w[1], w[2], w[3], w[4]) for w in page.get_text("words")
             if w[3] > h * HEADER_BAND and w[1] < h * (1 - FOOTER_BAND)]
    return _words_to_lines(words, COLUMN_GAP, page.rect.width / 2)


def extract_document(
    pdf_path: Path,
    company: str | None = None,
    ocr: bool = False,
    tables: bool = False,
    ticker: str | None = None,
) -> dict[str, Any]:
    """Extrae un PDF al dict a nivel de página del contrato de arriba (no escribe a disco).

    `ocr=True` activa el OCR gated; `tables=True` reconstruye por filas las páginas que
    parecen tabla. Lanza ValueError si el nombre no permite deducir ticker y año.
    """
    import pymupdf  # lazy: el stack de ingesta no está en CI

    pdf_path = Path(pdf_path)
    parsed = parse_filename(pdf_path.name)
    if not parsed:
        raise ValueError(f"no se pudo deducir ticker/año del nombre: {pdf_path.name}")
    ticker, year = ticker or parsed[0], parsed[1]

    pages: list[dict[str, Any]] = []
    ocr_pages: list[int] = []
    table_pages: list[int] = []
    with pymupdf.open(pdf_path) as pdf:
        try:
            toc = [[lvl, title, pg] for lvl, title, pg in pdf.get_toc()]
        except Exception:
            toc = []
        for i, page in enumerate(pdf, start=1):
            raw_blocks = [b for b in page.get_text("blocks", sort=True) if b[6] == 0]
            blocks = [(b[0], b[1], b[2], b[3], b[4]) for b in raw_blocks]
            height = page.rect.height

            plain, head, foot = _split_blocks(blocks, height)
            body, table_like = plain, False
            if tables and looks_table_heavy(plain):
                rebuilt = _table_page_text(page)
                if rebuilt:
                    body, table_like = rebuilt, True

            is_ocr = False
            if ocr and needs_ocr(len(plain.strip()), _image_coverage(page)):
                try:
                    text_ocr = _ocr_page(page)
                except Exception:  # Tesseract ausente o fallo puntual: la página queda sin OCR
                    text_ocr = ""
                if accept_ocr(len(plain.strip()), len(text_ocr)):
                    body, head, foot, is_ocr = text_ocr, "", "", True
                    table_like = looks_table_heavy(text_ocr)
                    ocr_pages.append(i)

            rec: dict[str, Any] = {
                "page": i,
                "text": clean_text(body),
                "is_ocr": is_ocr,
                "header": clean_text(head),
                "footer": clean_text(foot),
            }
            if table_like:
                rec["table_like"] = True
                table_pages.append(i)
            pages.append(rec)

    doc: dict[str, Any] = {
        "ticker": ticker,
        "company": company or ticker,
        "year": year,
        "source_file": pdf_path.name,
        "pages": pages,
        "extraction": {"engine": "pymupdf", "n_pages": len(pages), "ocr_pages": ocr_pages, "table_pages": table_pages},
    }
    if toc:
        doc["toc"] = toc
    return doc


def _atomic_write_json(path: Path, obj: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def extract_corpus(
    input_dir: Path = SAMPLE_DIR,
    out_dir: Path = EXTRACTED_DIR,
    resume: bool = True,
    ocr: bool = False,
    tables: bool = False,
    manifest: Path | None = None,
    limit: int | None = None,
) -> dict[str, int]:
    """Extrae todos los PDF de `input_dir` a `out_dir/{ticker}_{year}.json`.

    Cada archivo va en try/except; los fallos se anexan a `out_dir/_errors.jsonl` y la
    corrida sigue. Con `resume=True` salta los documentos ya extraídos (la escritura es
    atómica, así que un corte a mitad no deja JSON a medias). Devuelve un resumen
    `{"ok": n, "skipped": n, "failed": n}`.
    """
    input_dir, out_dir = Path(input_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    companies = {**load_manifest(COMPANIES_CSV), **load_manifest(manifest)}
    aliases = load_aliases(COMPANIES_CSV)
    pdfs = sorted(input_dir.rglob("*.pdf"))
    if limit:
        pdfs = pdfs[:limit]

    stats = {"ok": 0, "skipped": 0, "failed": 0}
    sources: dict[Path, str] = {}
    for n, pdf in enumerate(pdfs, start=1):
        parsed = parse_filename(pdf.name)
        if parsed:
            parsed = (aliases.get(parsed[0], parsed[0]), parsed[1])
            if parsed[0] not in companies:
                print(f"AVISO {pdf.name}: {parsed[0]} no está en {COMPANIES_CSV.name}; queda sin nombre "
                      "y el chat lo trata como fuera de alcance", file=sys.stderr)
        target = out_dir / (f"{parsed[0]}_{parsed[1]}.json" if parsed else f"{pdf.stem}.json")
        if target in sources:
            print(f"AVISO {pdf.name}: mismo informe que {sources[target]}; se omite", file=sys.stderr)
            stats["skipped"] += 1
            continue
        sources[target] = pdf.name
        if resume and target.exists():
            stats["skipped"] += 1
            continue
        t0 = time.time()
        try:
            doc = extract_document(
                pdf,
                pretty_company(parsed[0], companies) if parsed else None,
                ocr,
                tables,
                ticker=parsed[0] if parsed else None,
            )
            _atomic_write_json(target, doc)
            stats["ok"] += 1
            ex = doc["extraction"]
            print(f"[{n}/{len(pdfs)}] {target.name}: {ex['n_pages']} págs, OCR {len(ex['ocr_pages'])}, "
                  f"tablas {len(ex['table_pages'])} ({time.time() - t0:.1f}s)")
        except Exception as exc:  # un PDF roto no debe abortar la corrida
            stats["failed"] += 1
            with open(out_dir / "_errors.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"file": pdf.name, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False) + "\n")
            print(f"[{n}/{len(pdfs)}] ERROR {pdf.name}: {exc}", file=sys.stderr)
    print(f"Listo: {stats}")
    return stats


def main() -> None:
    ap = argparse.ArgumentParser(description="ING-1 — extracción masiva de PDF a JSON por página.")
    ap.add_argument("--input", type=Path, default=SAMPLE_DIR, help="Carpeta con los PDF a extraer")
    ap.add_argument("--out", type=Path, default=EXTRACTED_DIR, help="Destino de {ticker}_{year}.json")
    ap.add_argument("--no-resume", action="store_true", help="Ignorar checkpoints y re-extraer todo")
    ap.add_argument("--ocr", action="store_true", help="OCR gated en páginas vacías o dominadas por imagen")
    ap.add_argument("--tables", action="store_true", help="Reconstruir por filas las páginas-tabla (estados financieros)")
    ap.add_argument("--manifest", type=Path, default=None, help="CSV con ticker y nombre que se suma a tech_companies.csv")
    ap.add_argument("--limit", type=int, default=None, help="Procesar solo los N primeros PDF (pruebas)")
    args = ap.parse_args()
    stats = extract_corpus(args.input, args.out, not args.no_resume, args.ocr, args.tables, args.manifest, args.limit)
    sys.exit(1 if stats["failed"] and not stats["ok"] else 0)


if __name__ == "__main__":
    main()
