"""
Descarga PDFs del bucket S3 por ticker y año, SIN depender de la lista de empresas de
tecnología (scripts/tech_companies.csv). Sirve para documentos que tienen banco de
preguntas pero no están en el alcance, como MDRX 2021 y PEGA 2020.

Colócalo en la carpeta scripts/ del repo (usa download_sample.py y tu .env).

Uso:
    python scripts\\download_by_ticker.py MDRX:2021 PEGA:2020
    python scripts\\download_by_ticker.py MDRX            (todos los años de ese ticker)
    python scripts\\download_by_ticker.py MDRX:2021 --out data\\tech
"""
import argparse
import re
import sys
from pathlib import Path

from download_sample import BUCKET, get_client, list_all

ROOT = Path(__file__).resolve().parents[1]
KEY_RE = re.compile(r"/NASDAQ_(?P<ticker>[A-Z0-9.\-]+?)_(?P<year>20\d\d)(?P<suffix>_[^/]*)?\.pdf$", re.I)


def find_matches(objs, ticker, year=None):
    """Devuelve (key, size) del PDF que coincide; si hay copias, prefiere el nombre limpio."""
    rows = []
    for key, size in objs:
        m = KEY_RE.search(key)
        if m and m["ticker"].upper() == ticker.upper() and (year is None or int(m["year"]) == year):
            rows.append((0 if not m["suffix"] else 1, len(key), key, size, int(m["year"])))
    best = {}
    for pref, ln, key, size, y in sorted(rows):
        best.setdefault(y, (key, size))  # un PDF por año: el de nombre más limpio
    return [(y, *best[y]) for y in sorted(best)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("targets", nargs="+", help="TICKER:AÑO o solo TICKER")
    ap.add_argument("--out", default=str(ROOT / "data" / "eval"), help="carpeta de destino")
    args = ap.parse_args()

    client = get_client()
    print(f"Listando s3://{BUCKET}/ ...")
    objs = list_all(client)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    for t in args.targets:
        ticker, _, year = t.partition(":")
        found = find_matches(objs, ticker, int(year) if year else None)
        if not found:
            anios = sorted({y for y, *_ in find_matches(objs, ticker)})
            print(f"{t}: no encontrado. Años disponibles para {ticker.upper()}: {anios or 'ninguno'}")
            continue
        for y, key, size in found:
            dest = out / f"NASDAQ_{ticker.upper()}_{y}.pdf"  # nombre normalizado, igual al campo 'doc' del banco
            client.download_file(BUCKET, key, str(dest))
            print(f"Descargado {dest} ({size / 1e6:.2f} MB)  <- {key}")


if __name__ == "__main__":
    sys.exit(main())
