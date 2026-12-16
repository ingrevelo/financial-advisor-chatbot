"""
Auditoría de páginas-imagen: ¿cuántas páginas de los PDFs del alcance NO tienen texto
extraíble (estados financieros como imagen, páginas escaneadas, etc.) y necesitarían OCR?

Una página se marca así:
  - "vacía":          menos de 50 caracteres de texto
  - "dominada por imagen": una imagen cubre más de la mitad de la página y hay poco texto
    (menos de 1.500 caracteres), como el balance de 1-800-Flowers que solo traía el título.

Colócalo en la carpeta scripts/ del repo. Usa PyMuPDF (rápido: ~0,006 s por página).

Uso:
    python scripts\\audit_image_pages.py                       # audita data\\tech (+ data\\eval)
    python scripts\\audit_image_pages.py --download            # antes baja los PDFs que falten
                                                              # según data\\tech_manifest.csv (~784 MB)
    python scripts\\audit_image_pages.py --pdfs data\\eval      # otra carpeta

Salidas: data\\page_audit_docs.csv (una fila por documento) e impresión de un resumen.
"""
import argparse
import csv
import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "data" / "tech_manifest.csv"
MIN_CHARS = 50
IMG_COVER = 0.5
IMG_PAGE_MAX_CHARS = 1500
OCR_SECONDS_PER_PAGE = 0.6  # medido en pruebas anteriores (aproximado)


def image_coverage(page):
    area = page.rect.width * page.rect.height
    cov = 0.0
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) & page.rect
        cov += r.width * r.height
    return min(cov / area, 1.0) if area else 0.0


def audit_pdf(path):
    pages = empty = image_dom = 0
    flagged = []
    with pymupdf.open(path) as doc:
        for i, p in enumerate(doc, 1):
            pages += 1
            n = len(p.get_text("text").strip())
            if n < MIN_CHARS:
                empty += 1
                flagged.append(i)
            elif n < IMG_PAGE_MAX_CHARS and image_coverage(p) > IMG_COVER:
                image_dom += 1
                flagged.append(i)
    return pages, empty, image_dom, flagged


def download_missing(dest):
    """Baja los PDFs del manifest que aún no estén en la carpeta (usa tu .env)."""
    from download_sample import BUCKET, get_client
    if not MANIFEST.exists():
        sys.exit("Falta data\\tech_manifest.csv. Corre primero: python scripts\\filter_tech_docs.py")
    client = get_client()
    dest.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader(open(MANIFEST, encoding="utf-8")))
    for i, r in enumerate(rows, 1):
        name = f"NASDAQ_{r['ticker']}_{r['year']}.pdf"
        out = dest / name
        if out.exists():
            continue
        print(f"[{i}/{len(rows)}] descargando {name} ({float(r['size_mb']):.1f} MB)")
        client.download_file(BUCKET, r["s3_key"], str(out))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pdfs", nargs="*", default=[str(ROOT / "data" / "tech"), str(ROOT / "data" / "eval")])
    ap.add_argument("--download", action="store_true", help="bajar antes los PDFs que falten del manifest")
    ap.add_argument("--out", default=str(ROOT / "data" / "page_audit_docs.csv"))
    args = ap.parse_args()

    if args.download:
        download_missing(ROOT / "data" / "tech")

    pdfs = []
    for p in args.pdfs:
        p = Path(p)
        if p.is_dir():
            pdfs += sorted(p.glob("*.pdf"))
        elif p.exists():
            pdfs.append(p)
    if not pdfs:
        sys.exit("No encontré PDFs. Usa --download o revisa la ruta con --pdfs.")

    rows = []
    for k, pdf in enumerate(pdfs, 1):
        try:
            pages, empty, imgdom, flagged = audit_pdf(pdf)
        except Exception as e:
            print(f"[{k}/{len(pdfs)}] {pdf.name}: ERROR {type(e).__name__}: {str(e)[:60]}")
            continue
        rows.append({
            "pdf": pdf.name, "paginas": pages, "vacias": empty, "dominadas_por_imagen": imgdom,
            "paginas_a_revisar": len(flagged),
            "pct_a_revisar": round(100 * len(flagged) / max(pages, 1), 1),
            "lista_paginas": " ".join(map(str, flagged[:60])) + (" ..." if len(flagged) > 60 else ""),
        })
        if k % 25 == 0:
            print(f"  ... {k}/{len(pdfs)} PDFs auditados")

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    total_pages = sum(r["paginas"] for r in rows)
    total_flag = sum(r["paginas_a_revisar"] for r in rows)
    con = [r for r in rows if r["paginas_a_revisar"] > 0]
    print("\n=== RESUMEN DE LA AUDITORÍA ===")
    print(f"PDFs auditados:                 {len(rows)}")
    print(f"Páginas en total:               {total_pages}")
    print(f"Páginas a revisar (OCR):        {total_flag} ({100 * total_flag / max(total_pages, 1):.2f}%)")
    print(f"PDFs con al menos 1 de ellas:   {len(con)} ({100 * len(con) / len(rows):.0f}%)")
    print(f"PDFs con más de 10 de ellas:    {sum(r['paginas_a_revisar'] > 10 for r in rows)}")
    print(f"Tiempo estimado de OCR:         ~{total_flag * OCR_SECONDS_PER_PAGE / 60:.0f} minutos (aproximado)")
    print("\nTop 10 PDFs con más páginas a revisar:")
    for r in sorted(rows, key=lambda r: -r["paginas_a_revisar"])[:10]:
        print(f"  {r['pdf']:<32} {r['paginas_a_revisar']:>4} de {r['paginas']:<4} págs  ({r['pct_a_revisar']}%)")
    print(f"\nDetalle por documento: {args.out}")


if __name__ == "__main__":
    main()
