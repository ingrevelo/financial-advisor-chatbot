# FACT — Propuesta de ingesta (fases 2 y 3)

> **Estado:** borrador para conversar con el equipo (documento de trabajo, aún no es decisión final). Compartido en el repo: `docs/FACT-Ingestion-Proposal.md`.
> **Autor:** ingrevelo · **Fecha:** 2026-12-09
> Relacionado: `docs/FinalProject-FinancialAdvisor-Decisions-ES.md` (Decisión 1 tamaño, Decisión 3 chunking) y `docs/FACT-RAG-Evaluation-Plan.md` (las métricas con las que elegimos el chunking).

Esta propuesta cubre el **método** (qué herramientas y cómo) y la **ruta** (orden, entregables y dueños) para las fases **2 (Extracción & EDA)** y **3 (Limpieza & Chunking)** de la ingesta, mirando ya hacia la fase 4 (Indexado). La idea es llegar a la reunión con una postura por cada decisión y las preguntas abiertas acotadas.

---

## 0. Punto de partida — lo que ya está resuelto

No es necesario reabrir esto; es la base sobre la que construimos:

- **Extractor:** PyMuPDF, ya en uso en el EDA (`scripts/eda_sample.py`, `scripts/quality_check.py`).
- **EDA hecho:** por documento tenemos páginas, densidad de texto (chars/página), flag de "probablemente escaneado" y **conteo de tablas** (`data/tech_quality.csv`).
- **Scoping hecho:** filtro a 48 empresas tecnológicas (`scripts/filter_tech_docs.py`), corpus 2016–2022 (~198 PDFs únicos).
- **Decisiones previas:** embeddings `text-embedding-3-small`; Haystack 2.x (`DocumentCleaner`, `DocumentSplitter`); vector store **pgvector** (ya no aplica el límite del free tier de Pinecone); metadatos obligatorios por chunk.

**Lo que falta decidir (y sigue en stubs):** la extracción masiva (`scripts/extract_text.py`), y la limpieza + chunking (`scripts/preprocess.py`).

---

## 1. Fase 2 — Extracción masiva (cerrar la fase)

| Decisión | Propuesta | Por qué |
|---|---|---|
| Extractor de texto | **PyMuPDF** para el cuerpo | rápido y ya probado; los 10-K son PDFs digitales, no escaneados |
| Tablas financieras | **pdfplumber** (o `find_tables()` de PyMuPDF) solo en páginas marcadas como table-heavy por el EDA | las cifras de las tablas son el core del eval (`key_figures`) |
| OCR | solo para los PDFs con flag "escaneado"; si son ~0, **no hacemos OCR** | ya están contados; no agregar complejidad que no se usa |
| Formato de salida | **1 JSON por documento, a nivel de página** | preservar el número de página es obligatorio para citar y para `evidence_pages` del eval |
| Ejecución | batching + checkpoints resumibles (reusar el patrón de `quality_check.py`) | la corrida dura horas; debe poder reanudarse |

**Salida propuesta** (`data/extracted/{ticker}_{year}.json`):

```jsonc
{
  "ticker": "NTAP",
  "company": "NetApp, Inc.",
  "year": 2022,
  "source_file": "NASDAQ_NTAP_2022.pdf",
  "pages": [
    { "page": 1, "text": "..." },
    { "page": 2, "text": "..." }
  ]
}
```

---

## 2. Fase 3 — Limpieza

- **`DocumentCleaner` de Haystack 2.x:** quitar líneas vacías, espacios extra y **cabeceras/pies repetidos** (substrings que se repiten entre páginas), más números de página y puntos de índice.
- Arreglar **de-hyphenation** (palabras partidas al final de línea) y normalizar saltos de línea.
- **Tablas:** linealizar cada fila como `etiqueta: valor (año)`, para que una cifra no se separe de su encabezado de columna. Es clave para la métrica de *numeric correctness* del eval. Conservar la página de la tabla.

---

## 3. Fase 3 — Chunking (la decisión grande)

- **Baseline (para no bloquear a nadie):** tamaño fijo con overlap vía `DocumentSplitter` → **500 tokens / 50 de solape**.
- **Recomendación:** **chunking estructural por secciones del 10-K** (Items: 1A Risk Factors, 7 MD&A, 8 Financial Statements, …) con tope de tamaño dentro de cada sección. Da chunks coherentes y un metadato `section` útil para filtrar y mejorar retrieval. Las **tablas van como chunk propio** (no se parten a la mitad).
- **Cómo lo cerramos: midiendo, no opinando.** Probar 2–3 configuraciones (300/50, 500/50, 800/100; fijo vs estructural) y elegir por **recall@k** y **citation accuracy** sobre el banco de 61 preguntas (`tests/eval/`). Así la fase 3 queda atada al plan de evaluación.

---

## 4. Esquema del chunk — el contrato entre fase 3 y fase 4

Congelar este esquema primero (como hicimos con `/chat`) para que el indexado (rol 4) se construya contra chunks de muestra mientras se afina el chunking.

```jsonc
{
  "chunk_id": "ntap_2022_p55_c03",   // estable y único
  "text": "Net revenues: 6,318 (2022) ...",
  "company": "NetApp, Inc.",
  "ticker": "NTAP",
  "year": 2022,
  "page": 55,                         // para citar y para evidence_pages
  "source_file": "NASDAQ_NTAP_2022.pdf",
  "section": "Item 8 - Financial Statements",  // opcional (si hacemos parseo estructural)
  "is_table": false
}
```

Estos metadatos sirven para (a) **citar** la fuente (calza con `sources[]` del contrato del API) y (b) **filtrar** la búsqueda (p. ej. "solo Apple 2022") antes del paso vectorial.

---

## 5. Ruta — orden, entregables y dueños

La ingesta es el **camino crítico**; la tratamos como un pipeline con **contratos congelados** entre etapas para poder paralelizar:

| # | Etapa | Entregable | Dueño |
|---|---|---|---|
| 1 | Extracción | `data/extracted/{ticker}_{year}.json` (nivel página) | rol 2 (Todos) — *tooling casi listo, falta la corrida masiva* |
| 2 | Limpieza + Chunking | `data/chunks/*.jsonl` con el esquema de §4 | rol 3 (Juan Pablo) + rol 5 (RAG) para la evaluación de chunking |
| 3 | Indexado | embeddings (`text-embedding-3-small`) → pgvector | rol 4 (Albano) |

**Primero un *vertical slice*:** 2–3 empresas de punta a punta (extraer → limpiar → chunkear → indexar → recuperar → evaluar) **antes** de la corrida completa de ~198 documentos. Desbloquea a todos y abarata el riesgo del camino crítico.

**Cronograma sugerido:**
1. Esta semana: extracción masiva + **congelar el esquema de chunk** + vertical slice.
2. Luego: evaluación de chunking (2–3 configs sobre las 61 preguntas) → elegir configuración.
3. Después: corrida completa → indexado en pgvector.

---

## 6. Preguntas abiertas para decidir en la reunión

1. **Tablas:** ¿linealizar a `etiqueta: valor`, o ignorarlas y confiar en la prosa? *(recomiendo linealizar: el eval tiene `key_figures` numéricas)*
2. **Chunking:** ¿fijo o estructural por Item? *(recomiendo estructural + tope, con baseline fijo para arrancar ya)*
3. **Tamaños a probar:** 300 / 500 / 800 tokens.
4. **Dimensiones del embedding:** 1536 completas vs truncar a 512 (Matryoshka). *(con pgvector el almacenamiento ya no aprieta → recomiendo 1536 salvo que latencia/espacio digan otra cosa)*
5. **Dueño del harness de evaluación de chunking** (rol 3 + rol 5).
6. **Parseo de secciones/Items:** ¿vale la pena el esfuerzo? *(recomiendo que sí: suele ser una mejora grande de retrieval)*

---

## 7. Referencias

- `docs/FinalProject-FinancialAdvisor-Decisions-ES.md` — Decisión 1 (tamaño del corpus), Decisión 3 (chunking), Decisión 6 (embeddings), Decisión 8 (Haystack 2.x).
- `docs/FACT-RAG-Evaluation-Plan.md` — recall@k, citation accuracy y numeric correctness; banco de 61 preguntas en `tests/eval/`.
- `docs/FACT-API-Contract-Proposal.md` — `sources[]` que la ingesta debe poder poblar (company, ticker, year, page, source_file).
