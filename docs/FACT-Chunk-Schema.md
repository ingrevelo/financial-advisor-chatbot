# FACT — Esquema del chunk (contrato fase 3 ↔ fase 4)

> **Estado:** contrato **congelado** (ING-2). Base: [`FACT-Ingestion-Proposal.md`](FACT-Ingestion-Proposal.md) §4.
> **Cambio aditivo (no-breaking, sigue v1.0):** se sumó el campo opcional `statement_type` para enrutar el boost de tablas, capturándolo en la ingesta y así no reprocesar el corpus más adelante.
> **Implementación:** [`scripts/chunk_schema.py`](../scripts/chunk_schema.py) · **Muestra:** [`tests/fixtures/chunks_sample.jsonl`](../tests/fixtures/chunks_sample.jsonl) · **Test:** `tests/test_chunk_schema.py`.

Este es el formato de un chunk: la unidad que produce la **limpieza + chunking** (fase 3, ING-3) y que consume el **indexado** (fase 4, ING-5). Lo congelamos primero —como hicimos con el contrato `/chat`— para que el indexado se construya contra chunks de muestra mientras se afina el chunker, sin bloquearse mutuamente.

Un chunk es un objeto JSON (una línea en los archivos `data/chunks/*.jsonl`).

## Campos

| Campo | Tipo | Obligatorio | Descripción |
|---|---|:--:|---|
| `chunk_id` | `str` | ✅ | Estable y único. Convención: `"{ticker_lower}_{year}_p{page}_c{nn}"` (p. ej. `ntap_2022_p55_c03`). |
| `text` | `str` | ✅ | Cuerpo del chunk. Las filas de tabla llegan **linealizadas** como `etiqueta: valor (año)`. |
| `company` | `str` | ✅ | Razón social, p. ej. `NetApp, Inc.` |
| `ticker` | `str` | ✅ | Símbolo, p. ej. `NTAP`. |
| `year` | `int` | ✅ | Año fiscal del 10-K. |
| `page` | `int` | ✅ | Página fuente (base 1). Necesario para **citar** y para `evidence_pages` del eval. |
| `source_file` | `str` | ✅ | Nombre del PDF original, p. ej. `NASDAQ_NTAP_2022.pdf`. |
| `is_table` | `bool` | ✅ | `true` si el chunk es una tabla financiera (linealizada). |
| `is_ocr` | `bool` | ✅ | `true` si el texto vino de OCR (página escaneada). |
| `section` | `str` | opcional | Item del 10-K, p. ej. `Item 8 - Financial Statements`. Solo con parseo estructural. |
| `statement_type` | `str` | opcional | Tipo de estado financiero de la tabla: `income_statement`, `balance_sheet`, `cash_flow`, `equity`, `other`. Enruta el **boost de tablas *gated*** del retriever (ING-6). Solo en chunks de tabla (`is_table=true`). |

**Para qué sirven los metadatos:** (a) **citar** la fuente — calzan con `sources[]` del contrato del API (company, ticker, year, page, source_file); (b) **filtrar** la búsqueda (p. ej. "solo Apple 2022") antes del paso vectorial.

## Reglas de valor

- `text` y `chunk_id` no pueden ser vacíos.
- `page >= 1`.
- `year` dentro de `1990–2100`.
- No se permiten campos desconocidos (atrapa typos como `pagina` o `isTable`).
- `is_table` / `is_ocr` deben ser booleanos (no `0`/`1`): el validador mantiene `bool` e `int` separados.
- `statement_type`, si está presente, debe ser uno de `income_statement | balance_sheet | cash_flow | equity | other`, y solo aplica a chunks de tabla (`is_table=true`).

## Uso

```python
from scripts.chunk_schema import validate_chunk, is_valid_chunk

errores = validate_chunk(chunk)   # lista de strings; vacía = válido
if errores:
    raise ValueError(f"chunk inválido: {errores}")
```

> **Nota:** los chunks de `tests/fixtures/chunks_sample.jsonl` son **ilustrativos** (para validar el esquema), no datos de evaluación. El gold set vive en `tests/eval/`.
