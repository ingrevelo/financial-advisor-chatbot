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

Índices: HNSW con distancia coseno sobre `embedding` (el retriever debe consultar con `<=>`) y B-tree sobre `(ticker, year)` para filtrar antes de la búsqueda vectorial.

El script crea la extensión, el schema, la tabla y los índices si no existen.

## Cómo se corre

```bash
pip install -r scripts/requirements-index.txt
python scripts/index_documents.py data/chunks/*.jsonl --batch-size 100
```

Variables (de `.env` o del entorno): `DATABASE_URL`, `OPENAI_API_KEY`, `OPENAI_EMBEDDING_MODEL`, `OPENAI_EMBEDDING_DIMENSIONS`.

## Comportamiento

- **Por lotes:** pide los embeddings de `--batch-size` chunks por llamada y hace commit por lote. Si se corta, se pierde como mucho un lote.
- **Reintentos:** ante rate limit (RPM/TPM), timeout, error de conexión o error 5xx de OpenAI, reintenta con backoff exponencial y jitter (hasta 6 intentos, máximo 60 s de espera).
- **Idempotente:** el `id` es determinístico, así que reindexar el mismo chunk actualiza su fila en lugar de duplicarla. Se puede volver a correr sobre los mismos archivos sin problema.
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

- Cerrar con el rol 3 el formato exacto de los chunks.
- Servicio `db` (imagen `pgvector/pgvector`) en `docker-compose.yml`: lo define el rol 1; `.env.example` ya apunta a `db:5432`.
- Acordar con el rol 5 la consulta del retriever (coseno, filtros por `ticker`/`year`).
