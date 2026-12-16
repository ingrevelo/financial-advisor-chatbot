# Indexado en Postgres + pgvector (Milestone 4)

Script: [`scripts/index_documents.py`](../scripts/index_documents.py) · Dueño: rol 4 (Indexado & Vector DB).

Toma los chunks que produce el chunking (`scripts/preprocess.py`), calcula el embedding de cada uno con OpenAI y los guarda en Postgres con la extensión **pgvector**.

## Qué recibe

Uno o más archivos **JSONL**, un chunk por línea:

```json
{"text": "...", "source_file": "NASDAQ_NTAP_2022.pdf", "page": 35, "chunk_index": 2,
 "company": "NetApp, Inc.", "ticker": "NTAP", "year": 2022}
```

| Campo | Obligatorio | Notas |
|---|---|---|
| `text` | sí | Contenido del chunk. Es lo que se embebe. |
| `source_file` | sí | Nombre del PDF de origen. |
| `page` | no | Página del PDF (se usa para citar la fuente). |
| `chunk_index` | no (default 0) | Posición del chunk dentro de la página/documento. |
| `company`, `ticker`, `year` | no | Para citar y para filtrar en el retriever. |
| cualquier otro | no | Se guarda tal cual en la columna `metadata` (JSONB). |

El formato de entrada **todavía no está cerrado con el rol 3 (chunking)**. Por eso cualquier campo nuevo entra en `metadata` sin cambiar la tabla; si alguno pasa a ser importante para filtrar, se promueve a columna.

## Dónde lo guarda

Tabla `rag.chunks` (schema `rag`, separado del schema `api` que usa la API en la misma base):

| Columna | Tipo |
|---|---|
| `id` | `TEXT` PK: sha256 de `source_file|page|chunk_index` |
| `content` | `TEXT` |
| `embedding` | `vector(N)`, con N = `OPENAI_EMBEDDING_DIMENSIONS` |
| `source_file`, `page`, `chunk_index`, `company`, `ticker`, `year` | metadatos fijos |
| `metadata` | `JSONB` con el resto |
| `indexed_at` | `TIMESTAMPTZ` |

Índices: HNSW con distancia coseno sobre `embedding` (el retriever debe consultar con `<=>`) y B-tree sobre `(ticker, year)` para filtrar antes de la búsqueda vectorial. Otro B-tree sobre `source_file` hace rápido el borrado de un documento al reindexarlo.

El script crea la extensión, el schema, la tabla y los índices si no existen.

## Catálogo de empresas: `companies.json`

Al terminar de indexar, el script escribe `data/companies.json` (se cambia con `--companies-out`). Es la lista de empresas que hay en la tabla, y la API la sirve en `GET /companies` (issue #40) para que la UI muestre sobre qué empresas se puede preguntar (issue #54).

```json
[
  {"ticker": "MSFT", "company": "Microsoft Corp.", "years": [2021, 2023]},
  {"ticker": "NTAP", "company": "NetApp, Inc.", "years": [2022]}
]
```

| Campo | Tipo | Notas |
|---|---|---|
| `ticker` | string | Clave de cada entrada. Una entrada por ticker. |
| `company` | string o `null` | Nombre de la empresa. Si los chunks lo escriben distinto, se toma el primero en orden alfabético. |
| `years` | lista de enteros | Años de reporte indexados, ordenados. Lista vacía si los chunks no traen `year`. |

Reglas:

- **Refleja toda la tabla, no solo la última corrida.** Se arma con una consulta sobre `rag.chunks` después de insertar. Así, indexar una empresa nueva no borra las anteriores.
- Las entradas van ordenadas por `ticker`. Los chunks sin `ticker` no aparecen.
- Si la tabla está vacía, el archivo queda como `[]`.
- Se escribe de forma atómica (primero un `.tmp` y después se renombra), así que la API nunca lee un archivo a medio escribir.
- `data/` está en `.gitignore`: el archivo es un resultado de la ingesta y no se commitea.

## Cómo se corre

```bash
pip install -r scripts/requirements-index.txt
python scripts/index_documents.py data/chunks/*.jsonl --batch-size 100
python scripts/index_documents.py data/chunks/*.jsonl --companies-out /otra/ruta/companies.json
```

Variables (de `.env` o del entorno): `DATABASE_URL`, `OPENAI_API_KEY`, `OPENAI_EMBEDDING_MODEL`, `OPENAI_EMBEDDING_DIMENSIONS`.

## Comportamiento

- **Por documento:** agrupa los chunks por `source_file`. Pide los embeddings de cada documento de a `--batch-size` chunks por llamada y, cuando los tiene todos, lo escribe en **una sola transacción**: borra las filas anteriores de ese `source_file` e inserta las nuevas. Si se corta, se pierde como mucho el documento que se estaba escribiendo, y ese documento conserva sus filas anteriores.
- **Reindexar no deja restos:** si cambia la extracción (por ejemplo, con OCR) o el chunking (otro tamaño), un documento puede salir con otra cantidad de chunks o con otros `id`. Como se borran sus filas viejas antes de insertar, en la tabla quedan exactamente los chunks nuevos. Los demás documentos no se tocan.
- **Un archivo repetido en la entrada:** se espera que los chunks de un documento vengan seguidos. Si un `source_file` vuelve a aparecer más adelante en la misma corrida, sus chunks se agregan sin borrar (para no perder la primera parte) y se loguea un warning.
- **Reintentos:** ante rate limit (RPM/TPM), timeout, error de conexión o error 5xx de OpenAI, reintenta con backoff exponencial y jitter (hasta 6 intentos, máximo 60 s de espera).
- **Idempotente:** el `id` es determinístico (`source_file`, `page`, `chunk_index`). Correr dos veces sobre los mismos archivos deja la tabla igual.
- **Líneas inválidas** (JSON roto, sin `text` o sin `source_file`) se saltean con un warning.

## Cuidado: dimensiones

La columna `embedding` se crea con las dimensiones configuradas **la primera vez**. Si después se cambia `OPENAI_EMBEDDING_DIMENSIONS` o el modelo, hay que borrar la tabla y reindexar todo: los vectores de distinta dimensión o de distinto modelo no son comparables (ver Decisión 6 en `FinalProject-FinancialAdvisor-Decisions-ES.md`).

## Tests

```bash
pip install -r scripts/requirements-index.txt pytest
pytest tests/test_index_documents.py
```

Los tests unitarios no necesitan OpenAI ni base de datos. El de integración corre solo si `TEST_DATABASE_URL` apunta a un Postgres con pgvector:

```bash
docker run -d -p 5433:5432 -e POSTGRES_PASSWORD=postgres pgvector/pgvector:pg16
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5433/postgres pytest tests/test_index_documents.py
```

## Pendiente

- Cerrar con el rol 3 el formato exacto de los chunks. Para que `companies.json` no quede vacío, los chunks tienen que traer `ticker`, `company` y `year`.
- Confirmar con el rol 6 el formato de `companies.json` y la ruta desde donde lo lee la API.
- Acordar con el rol 5 la consulta del retriever (coseno, filtros por `ticker`/`year`).
