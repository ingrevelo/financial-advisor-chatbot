"""
Compara métodos de extracción de texto de PDFs para el proyecto del chatbot financiero.

Para cada PDF y cada método mide:
  - segundos totales y por página
  - páginas "vacías" (casi sin texto: posibles páginas-imagen que necesitarían OCR)
  - líneas de tablas en Markdown (solo los métodos que las generan)
  - cifras recuperadas: de las respuestas esperadas del banco de preguntas se sacan los
    números clave y se revisa si aparecen en el texto extraído (es una APROXIMACIÓN:
    sirve para comparar métodos entre sí, no es una medida exacta de calidad).

Instalación mínima:
    pip install pymupdf pdfplumber pypdf pdfminer.six pymupdf4llm pandas
Opcionales:
    pdftotext (poppler)  -> Windows: https://github.com/oschwartz10612/poppler-windows
    Tesseract OCR        -> para el método "pymupdf_ocr"
    pip install docling  -> para el método "docling" (pesado: baja modelos de ~1 GB)

Uso:
    python compare_extractors.py --pdfs data/tech/NASDAQ_NTAP_2022.pdf \
        --questions tests/eval/ntap_2022_questions.json
    python compare_extractors.py --pdfs data/tech --max-pages 60
    python compare_extractors.py --pdfs NASDAQ_FLWS_2021.pdf --dump-page 50
    python compare_extractors.py --pdfs data/tech --methods pymupdf pdfplumber pypdf
"""
import argparse
import bisect
import glob
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd

MIN_CHARS = 50  # una página con menos caracteres que esto se considera "vacía"


# ----------------------------------------------------------------------------
# Métodos de extracción: cada uno recibe la ruta del PDF y devuelve (páginas, notas)
# ----------------------------------------------------------------------------
def m_pymupdf(path, max_pages=None):
    import pymupdf
    with pymupdf.open(path) as doc:
        return [p.get_text("text") for p in list(doc)[:max_pages]], ""


def m_pymupdf_sort(path, max_pages=None):
    import pymupdf
    with pymupdf.open(path) as doc:
        return [p.get_text("text", sort=True) for p in list(doc)[:max_pages]], ""


def m_pymupdf_blocks(path, max_pages=None):
    import pymupdf
    out = []
    with pymupdf.open(path) as doc:
        for p in list(doc)[:max_pages]:
            blocks = p.get_text("blocks", sort=True)
            out.append("\n".join(b[4].strip() for b in blocks if b[6] == 0))
    return out, ""


def m_pymupdf4llm(path, max_pages=None):
    import pymupdf
    import pymupdf4llm
    with pymupdf.open(path) as doc:
        n = len(doc)
    pages = list(range(min(n, max_pages or n)))
    chunks = pymupdf4llm.to_markdown(path, pages=pages, page_chunks=True)
    return [c["text"] for c in chunks], "Markdown con tablas"


def m_pdfplumber(path, max_pages=None):
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        return [(p.extract_text() or "") for p in pdf.pages[:max_pages]], ""


def m_pypdf(path, max_pages=None):
    from pypdf import PdfReader
    reader = PdfReader(path)
    return [(p.extract_text() or "") for p in reader.pages[:max_pages]], ""


def m_pdfminer(path, max_pages=None):
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LTTextContainer
    out = []
    for i, layout in enumerate(extract_pages(path)):
        if max_pages and i >= max_pages:
            break
        out.append("".join(el.get_text() for el in layout if isinstance(el, LTTextContainer)))
    return out, ""


def m_pdftotext(path, max_pages=None):
    cmd = ["pdftotext", "-layout"]
    if max_pages:
        cmd += ["-l", str(max_pages)]
    res = subprocess.run(cmd + [str(path), "-"], capture_output=True, check=True)
    pages = res.stdout.decode("utf-8", errors="ignore").split("\f")
    if pages and not pages[-1].strip():
        pages = pages[:-1]
    return pages, "poppler -layout"


def _find_tessdata():
    if os.environ.get("TESSDATA_PREFIX"):
        return
    for c in ["/usr/share/tesseract-ocr/5/tessdata", "/usr/share/tesseract-ocr/4.00/tessdata",
              "/usr/share/tessdata", r"C:\Program Files\Tesseract-OCR\tessdata"]:
        if os.path.isdir(c):
            os.environ["TESSDATA_PREFIX"] = c
            return


def _image_coverage(page):
    """Fracción de la página cubierta por imágenes (0 a 1)."""
    import pymupdf
    area = page.rect.width * page.rect.height
    cov = 0.0
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) & page.rect
        cov += r.width * r.height
    return min(cov / area, 1.0) if area else 0.0


def m_pymupdf_ocr(path, max_pages=None):
    """PyMuPDF para todo y Tesseract solo en páginas casi vacías o dominadas por una imagen
    (como los estados financieros que vienen como imagen con solo el título como texto)."""
    import pymupdf
    _find_tessdata()
    out, ocr_pages = [], 0
    with pymupdf.open(path) as doc:
        for p in list(doc)[:max_pages]:
            text = p.get_text("text")
            n = len(text.strip())
            if n < MIN_CHARS or (n < 1500 and _image_coverage(p) > 0.5):
                tp = p.get_textpage_ocr(language="eng", dpi=200, full=True)
                text = p.get_text("text", textpage=tp)
                ocr_pages += 1
            out.append(text)
    return out, f"OCR en {ocr_pages} páginas"


def m_docling(path, max_pages=None):
    from docling.document_converter import DocumentConverter
    doc = DocumentConverter().convert(str(path)).document
    n = max(doc.pages.keys()) if doc.pages else 0
    n = min(n, max_pages or n)
    return [doc.export_to_markdown(page_no=i) for i in range(1, n + 1)], "Markdown con tablas (ML)"


METHODS = {
    "pymupdf": m_pymupdf,
    "pymupdf_sort": m_pymupdf_sort,
    "pymupdf_blocks": m_pymupdf_blocks,
    "pymupdf4llm": m_pymupdf4llm,
    "pdfplumber": m_pdfplumber,
    "pypdf": m_pypdf,
    "pdfminer": m_pdfminer,
    "pdftotext": m_pdftotext,
    "pymupdf_ocr": m_pymupdf_ocr,
    "docling": m_docling,
}
DEFAULT_METHODS = ["pymupdf", "pymupdf_sort", "pymupdf4llm", "pdfplumber", "pypdf",
                   "pdfminer", "pdftotext", "pymupdf_ocr"]  # docling solo si se pide


# ----------------------------------------------------------------------------
# Cifras clave: se sacan de las respuestas esperadas y se buscan en el texto
# ----------------------------------------------------------------------------
NUM = re.compile(r"\(?\$?\d[\d,]*(?:\.\d+)?")


def parse_numbers(text):
    vals = []
    for tok in NUM.findall(text):
        clean = tok.strip("($").replace(",", "")
        try:
            vals.append(float(clean))
        except ValueError:
            pass
    return vals


def as_text(x):
    """Algunas respuestas esperadas son diccionarios o listas (por ejemplo, tablas por segmento):
    se aplanan a texto para poder buscar sus números."""
    if isinstance(x, str):
        return x
    if isinstance(x, dict):
        return " ".join(as_text(v) for v in x.values())
    if isinstance(x, (list, tuple)):
        return " ".join(as_text(v) for v in x)
    return "" if x is None else str(x)


def key_facts(questions):
    """Números de las respuestas esperadas que vale la pena buscar."""
    facts = set()
    for q in questions:
        for tok in NUM.findall(as_text(q.get("expected_answer", ""))):
            clean = tok.strip("($").replace(",", "")
            try:
                x = float(clean)
            except ValueError:
                continue
            has_dec = "." in clean
            if not has_dec and (1900 <= x <= 2100 or x < 100):
                continue  # años y enteros chicos: demasiado genéricos
            facts.add(x)
    return sorted(facts)


def fact_found(x, sorted_vals):
    """¿Aparece x (en millones, miles, unidades o tal cual) entre los números del texto?"""
    def near(target, tol):
        i = bisect.bisect_left(sorted_vals, target - tol)
        return i < len(sorted_vals) and sorted_vals[i] <= target + tol
    if x >= 100:
        return near(x, 0.051) or near(x * 1000, 51) or near(x * 1e6, 51000)
    return near(x, 1e-9) or near(x * 1000, 51)  # decimales chicos: 42.5 o 20.0 -> 20,000


def load_questions(files):
    by_doc = {}
    for f in files:
        if not os.path.exists(f):
            print(f"AVISO: no existe {f}; se omite ese banco de preguntas "
                  f"(revisa la ruta con: dir {os.path.dirname(f) or '.'})")
            continue
        d = json.load(open(f, encoding="utf-8-sig"))
        by_doc[d["doc"]] = d["questions"]
    return by_doc


# ----------------------------------------------------------------------------
def collect_pdfs(paths):
    out = []
    for p in paths:
        p = Path(p)
        out += sorted(p.rglob("*.pdf")) if p.is_dir() else [p]
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pdfs", nargs="+", required=True, help="PDFs o carpetas")
    ap.add_argument("--questions", nargs="*", default=[], help="JSON del banco de preguntas")
    ap.add_argument("--methods", nargs="*", default=DEFAULT_METHODS, choices=list(METHODS))
    ap.add_argument("--max-pages", type=int, default=None, help="limitar páginas por PDF (más rápido)")
    ap.add_argument("--dump-page", type=int, default=None, help="guardar el texto de esa página por método")
    ap.add_argument("--show-missing", action="store_true",
                    help="listar las cifras clave que NO se encontraron (con el mejor método de cada PDF)")
    ap.add_argument("--out", default="extraction_out")
    args = ap.parse_args()

    questions = load_questions(args.questions)
    pdfs = collect_pdfs(args.pdfs)
    os.makedirs(args.out, exist_ok=True)
    rows = []

    for pdf in pdfs:
        facts = key_facts(questions.get(pdf.name, []))
        print(f"\n=== {pdf.name} ({len(facts)} cifras clave a buscar) ===")
        best = (-1, None, [])  # (cifras halladas, método, números del texto)
        for name in args.methods:
            try:
                t0 = time.perf_counter()
                pages, notes = METHODS[name](pdf, args.max_pages)
                secs = time.perf_counter() - t0
            except Exception as e:  # librería no instalada, PDF raro, etc.
                print(f"  {name:<15} OMITIDO ({type(e).__name__}: {str(e)[:70]})")
                continue
            full = "\n".join(pages)
            vals = sorted(parse_numbers(full))
            found = sum(fact_found(x, vals) for x in facts)
            if found > best[0]:
                best = (found, name, vals)
            empty = sum(len(p.strip()) < MIN_CHARS for p in pages)
            rows.append({
                "pdf": pdf.name, "metodo": name, "paginas": len(pages),
                "segundos": round(secs, 1),
                "seg_por_pag": round(secs / max(len(pages), 1), 3),
                "caracteres": len(full), "pags_vacias": empty,
                "lineas_tabla_md": sum(l.lstrip().startswith("|") for l in full.splitlines()),
                "cifras_halladas": f"{found}/{len(facts)}" if facts else "-",
                "recall_cifras": round(found / len(facts), 2) if facts else None,
                "notas": notes,
            })
            print(f"  {name:<15} {secs:7.1f}s  vacías={empty:<3} cifras={found}/{len(facts)}  {notes}")
            if args.dump_page and args.dump_page <= len(pages):
                f = Path(args.out) / f"{pdf.stem}_p{args.dump_page}_{name}.txt"
                f.write_text(pages[args.dump_page - 1], encoding="utf-8")
        if args.show_missing and facts and best[1]:
            faltan = [x for x in facts if not fact_found(x, best[2])]
            print(f"  >> Sin encontrar con el mejor método ({best[1]}): "
                  f"{', '.join(f'{x:g}' for x in faltan) if faltan else 'ninguna'}")

    if not rows:
        sys.exit("No se pudo ejecutar ningún método.")
    df = pd.DataFrame(rows)
    df.to_csv(Path(args.out) / "extraction_comparison.csv", index=False, encoding="utf-8-sig")
    def resumen(d, titulo):
        print(f"\n=== {titulo} ===")
        agg = d.groupby("metodo").agg(
            pdfs=("pdf", "nunique"), seg_por_pag=("seg_por_pag", "mean"),
            pags_vacias=("pags_vacias", "sum"), lineas_tabla_md=("lineas_tabla_md", "sum"),
            recall_cifras=("recall_cifras", "mean"),
        ).round(3).sort_values("recall_cifras", ascending=False)
        print(agg.to_string())

    resumen(df, "RESUMEN POR MÉTODO (promedio sobre los PDFs donde corrió cada método)")
    ran = df["metodo"].nunique()
    comunes = df.groupby("pdf")["metodo"].nunique()
    comunes = comunes[comunes == ran].index
    if 0 < len(comunes) < df["pdf"].nunique():
        resumen(df[df["pdf"].isin(comunes)],
                f"COMPARABLE: solo los {len(comunes)} PDFs donde corrieron TODOS los métodos")
        print("AVISO: algún método se omitió en varios PDFs; compara con esta segunda tabla.")
    print(f"\nDetalle: {Path(args.out) / 'extraction_comparison.csv'}")


if __name__ == "__main__":
    main()
