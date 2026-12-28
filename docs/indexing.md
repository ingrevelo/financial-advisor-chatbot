# Indexado en Postgres + pgvector (ING-5, Milestone 4)

Script: [`scripts/index_documents.py`](../scripts/index_documents.py) · Dueño: rol 4 (Indexado & Vector DB).

Toma los chunks que produce el chunking (`scripts/preprocess.py`), calcula el embedding de cada uno con OpenAI y los guarda en Postgres con la extensión **pgvector**, listos para la búsqueda híbrida del retriever (ING-6).

## Qué recibe

Los archivos **JSONL** de `data/chunks/` (se cambia con `--chunks`), un chunk por línea. El formato es el **esquema congelado del chunk**: [`FACT-Chunk-Schema.md`](FACT-Chunk-Schema.md), implementado en [`scripts/chunk_schema.py`](../scripts/chunk_schema.py).

```json
{"chunk_id": "ntap_2022_p55_c03", "text": "Net revenues: 6,318 (2022); ...", "company": "NetApp, Inc.",
 "ticker": "NTAP", "year": 2022, "page": 55, "source_file": "NASDAQ_NTAP_2022.pdf",
 "section": "Item 8 - Financial Statements", "is_table": true, "is_ocr": false}
```

Antes de pedir un solo embedding, el script valida **todos** los chunks con `validate_chunk`. Si alguno no cumple el esquema, o si un `chunk_id` aparece dos veces, se detiene con un error que dice archivo y línea, sin gastar nada en OpenAI.

## Dónde lo guarda

Tabla `rag.chunks` (schema `rag`, separado del schema `api` que usa la API en la misma base). Cada campo del chunk tiene su columna:

| Columna | Tipo | Viene de |
|---|---|---|
| `chunk_id` | `TEXT` PK | `chunk_id` |
| `content` | `TEXT` | `text` |
| `embedding` | `vector(N)`, con N = `OPENAI_EMBEDDING_DIMENSIONS` (1536) | embedding de la línea de empresa y año seguida de `text` (ver abajo) |
| `content_tsv` | `tsvector`, generada por Postgres | `to_tsvector('english', content)` |
| `source_file`, `page`, `company`, `ticker`, `year` | `NOT NULL` | los campos del mismo nombre |
| `is_table`, `is_ocr` | `BOOLEAN NOT NULL` | los campos del mismo nombre |
| `section`, `statement_type` | `TEXT`, pueden ser `NULL` | campos opcionales |
| `indexed_at` | `TIMESTAMPTZ` | hora de la carga |

### Qué texto se embebe

A cada chunk se le antepone una línea con la empresa, el ticker y el año antes de pedir el embedding:

```
NetApp, Inc. (NTAP), fiscal year 2022
```

Una página de un 10-K casi nunca repite esos datos, así que sin la línea los vectores de dos reportes se parecen. En las pruebas de [`chunking-embedding-eval.md`](chunking-embedding-eval.md) mejoró la búsqueda en todas las combinaciones de modelo y chunking. La línea no se guarda: `content` sigue siendo el `text` del chunk. La pregunta del usuario se embebe sin ella.

Si ya tenías documentos indexados, hay que correr `index_documents.py` de nuevo para que tengan la línea.

`statement_type` todavía no está en el esquema del chunk (se suma en un PR aparte). La columna ya existe para no tener que migrar la tabla cuando llegue.

Índices:

- **HNSW** con distancia coseno sobre `embedding`: la búsqueda vectorial (el retriever consulta con `<=>`).
- **GIN** sobre `content_tsv`: la búsqueda por palabras, la mitad BM25 de la búsqueda híbrida.
- **B-tree** sobre `(ticker, year)`: trae rápido los chunks de un documento.
- **B-tree** sobre `source_file`: hace rápido el borrado de un documento al reindexarlo.

> **Ojo para el retriever (ING-6):** en una búsqueda vectorial con filtro (`WHERE ticker = ... AND year = ... ORDER BY embedding <=> ... LIMIT k`), Postgres usa el índice `(ticker, year)` **o** el HNSW, no los dos. Si elige HNSW, junta unos 40 candidatos de toda la tabla y recién después filtra, así que puede devolver menos de `k` chunks (o ninguno), sin error. Con el corpus completo es lo normal. Se evita activando la búsqueda iterativa de pgvector antes de consultar: `SET LOCAL hnsw.iterative_scan = relaxed_order;`.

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
| `company` | string | Nombre de la empresa. Si los chunks lo escriben distinto, se toma el primero en orden alfabético. |
| `years` | lista de enteros | Años de reporte indexados, ordenados. |

Reglas:

- **Refleja toda la tabla, no solo la última corrida.** Se arma con una consulta sobre `rag.chunks` después de insertar. Así, indexar una empresa nueva no borra las anteriores.
- Las entradas van ordenadas por `ticker`.
- Si la tabla está vacía, el archivo queda como `[]`.
- Se escribe de forma atómica (primero un `.tmp` y después se renombra), así que la API nunca lee un archivo a medio escribir.
- `data/` está en `.gitignore`: el archivo es un resultado de la ingesta y no se commitea.

## Cómo se corre

```bash
pip install -r scripts/requirements-index.txt
python scripts/index_documents.py                                  # lee data/chunks/
python scripts/index_documents.py --chunks otra/carpeta --batch-size 64
python scripts/index_documents.py --companies-out /otra/ruta/companies.json

# Con Docker (usa la base del servicio db)
docker compose --profile ingestion run --rm ingestion python scripts/index_documents.py
```

Variables (de `.env` o del entorno): `DATABASE_URL`, `OPENAI_API_KEY`, `OPENAI_EMBEDDING_MODEL`, `OPENAI_EMBEDDING_DIMENSIONS`. Sin una `OPENAI_API_KEY` real el script no arranca.

Desde código, las funciones del contrato de ING-5 son `load_chunks`, `embed_chunks`, `upsert_chunks` e `index_corpus` (esta última encadena las otras y escribe `companies.json`).

## Comportamiento

- **Primero valida, después gasta:** lee y valida todos los chunks antes de llamar a OpenAI.
- **Por documento:** agrupa los chunks por `source_file`. Pide los embeddings de cada documento de a `--batch-size` chunks por llamada (32 por defecto: con 128, un lote de chunks de tablas grandes supera el límite de 300.000 tokens por llamada de OpenAI) y, cuando los tiene todos, lo escribe en **una sola transacción**: borra las filas anteriores de ese `source_file` e inserta las nuevas. Si se corta, se pierde como mucho el documento que se estaba escribiendo, y ese documento conserva sus filas anteriores.
- **Reindexar no deja restos:** si cambia la extracción (por ejemplo, con OCR) o el chunking (otro tamaño), un documento puede salir con otra cantidad de chunks o con otros `chunk_id`. Como se borran sus filas viejas antes de insertar, en la tabla quedan exactamente los chunks nuevos. Los demás documentos no se tocan.
- **No importa el orden de los archivos:** los chunks de un mismo PDF pueden venir repartidos en varios `.jsonl`; se juntan antes de escribir.
- **Reintentos:** ante rate limit (RPM/TPM), timeout, error de conexión o error 5xx de OpenAI, reintenta con backoff exponencial y jitter (hasta 6 intentos, máximo 60 s de espera).
- **Idempotente:** la clave es `chunk_id`. Correr dos veces sobre los mismos archivos deja la tabla igual.

## Cuidado: cambios de tabla y de dimensiones

La tabla se crea **la primera vez** que corre el script. Si después cambia su forma, hay que borrarla y reindexar todo. El script lo detecta y se detiene con un mensaje claro en dos casos:

- Se cambió `OPENAI_EMBEDDING_DIMENSIONS` o el modelo: los vectores de distinta dimensión o de distinto modelo no son comparables (ver Decisión 6 en `FinalProject-FinancialAdvisor-Decisions-ES.md`).
- La tabla la creó una versión anterior de este script (sin la columna `chunk_id`).

Para borrarla: `DROP TABLE rag.chunks;`

## Tests

```bash
pip install -r scripts/requirements-index.txt pytest
pytest tests/test_index_documents.py
```

Los tests unitarios no necesitan OpenAI ni base de datos, y corren en el CI. Los de integración corren solo si `TEST_DATABASE_URL` apunta a un Postgres con pgvector:

```bash
docker run -d -p 5433:5432 -e POSTGRES_PASSWORD=postgres pgvector/pgvector:0.8.1-pg17
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5433/postgres pytest tests/test_index_documents.py
```

## Tiempos y costos de la corrida completa

Medido al indexar el corpus completo en una base local (Docker, `pgvector/pgvector`), el 22 y 23 de diciembre de 2026. La entrada fue `data/chunks_tables`: los chunks de 500/50 con las tablas extraídas.

Para generar esa carpeta a partir de los PDF, ejecuta estos comandos desde la raíz del repositorio. Sustituye `ruta/a/los/pdf` por la carpeta que contiene los reportes. Para el OCR se necesita Tesseract.

```bash
python scripts/extract_text.py --input ruta/a/los/pdf --out data/extracted --no-resume --ocr --tables
python scripts/preprocess.py --extracted data/extracted --out data/chunks_tables
```

| Qué | Valor |
|---|---|
| Reportes | 203, de 49 empresas, años 2016 a 2022 |
| Chunks | 54.007 (4.768 de tablas) |
| Tokens enviados a OpenAI | 29.531.861 |
| Tokens por chunk | 547 de promedio; 532 en texto y 704 en tablas; 6.015 el más largo |
| Llamadas a la API | 1.790 con respuesta, de hasta 32 chunks por llamada |
| Tiempo de indexado | 31 minutos, en dos corridas de 10 y 21 minutos |
| Ritmo | unos 1.740 chunks y 6,5 reportes por minuto |
| Costo de los embeddings | USD 0,59 |
| Tamaño en Postgres | 1.056 MB: 602 MB de tabla y 454 MB de índices (420 MB el HNSW) |

Cómo se obtuvo cada número:

- **Tiempo:** de los registros de `index_documents.py` y de la columna `indexed_at`. Incluye la validación, las llamadas a OpenAI y la escritura.
- **Tokens:** contados con `tiktoken` (`cl100k_base`) sobre el texto que se embebe, que es la línea de empresa y año más el `content` de cada fila.
- **Costo:** tokens por USD 0,02 el millón, el precio de lista de `text-embedding-3-small`. No se comparó con la factura de OpenAI. Antes de otra corrida conviene mirar el precio vigente.

Lo que limita el tiempo es la cuota de OpenAI, no la base. La cuenta tiene 1.000.000 de tokens por minuto y la corrida usó cerca de 980.000. Hubo 612 respuestas 429 por esa cuota, y todas se resolvieron con los reintentos. Con una cuota más alta el tiempo baja; con una más baja sube en la misma proporción.

La primera corrida se cortó a los 10 minutos, con 62 reportes escritos, porque la cuenta se quedó sin crédito. El script termina con error en ese caso y los reportes ya escritos quedan completos. No tiene una opción para saltear lo ya indexado: la segunda corrida usó una carpeta con los chunks de los 141 reportes que faltaban.

Para estimar otra corrida: 1 millón de tokens son unos 1.830 chunks, 1 minuto con esta cuota y USD 0,02. Si cambia el tamaño de los chunks, cuenta los tokens de nuevo antes de estimar el costo. El solape total puede cambiar y el encabezado de empresa y año se repite en cada chunk.

### Tiempos de extracción y chunking con OCR

Juan Pablo midió estas etapas en una corrida separada, en Windows con Tesseract:

- **Extracción con OCR (203 reportes):** unos 19 minutos, estimados a partir de la primera y la última escritura de los JSON de salida.
- **Chunking (500/50, con tablas):** 86 segundos para todo el corpus.

Esa corrida produjo 54.055 chunks, incluidos 4.774 de tablas y 153 con OCR. No es el mismo conjunto de 54.007 chunks de la tabla de indexación. No se confirmó si el conjunto indexado se generó sin OCR.

## Pendiente

- Confirmar con el rol 6 la ruta desde donde la API lee `companies.json` para `GET /companies`.
- Retriever (ING-6), con el rol 5: el código está en [`rag-retriever.md`](rag-retriever.md). Falta probarlo contra una base con las empresas indexadas y medir su recall.
