# FACT — Agenda de decisiones: reunión de ingesta (fases 2 y 3)

> Autor: ingrevelo · Fecha: 2026-12-10

## 0. Objetivo y alcance

Esta agenda lista, en forma de **decisiones concretas**, lo que el equipo debe
cerrar en la reunión de ingesta (extracción → limpieza → chunking → indexado →
evaluación). Cada punto trae la **evidencia** que lo sustenta y una
**recomendación** para decidir rápido.

La evidencia viene de un **PoC vertical** (prototipo desechable, *no* el pipeline
del equipo): un *slice* de 7 empresas / 61 preguntas con el **gold set validado** y
**embeddings reales** (`text-embedding-3-small`), más auditorías de OCR sobre
documentos escaneados reales. Los números clave están en el **Apéndice (§8)**. Los
roles 2/3/4 siguen siendo dueños de `scripts/`; el PoC solo aporta datos para decidir.

**Leyenda de estado:**
- ✅ **Cerrable ya** — hay datos suficientes para decidir en la reunión.
- ⏳ **Falta insumo** — necesita validación/implementación antes de cerrar.
- 🗣️ **Decisión de política** — la métrica no manda; es criterio del equipo.

Documentos de referencia (en el repo): [Propuesta de ingesta](FACT-Ingestion-Proposal.md) ·
[Suite de pruebas de extracción](FACT-Extraction-Tests-and-Suite.md) ·
[Plan de evaluación del RAG](FACT-RAG-Evaluation-Plan.md) ·
[Contrato del API](FACT-API-Contract-Proposal.md).

---

## 1. Tablero rápido de decisiones

| # | Decisión | Estado | Recomendación |
|---|---|:--:|---|
| 2.1 | Representación de tablas | ✅ | Linealizar / chunks estructurados |
| 2.2 | Guardar bbox/coordenadas en extracción | ✅ | Sí |
| 2.3 | Disparo y alcance de OCR | ✅ | Solo donde el texto nativo falla + verificar que aporta |
| 2.4 | Flag `is_ocr` en el esquema de chunk | ✅ | Mantener |
| 2.5 | Parseo de secciones/Items (1A/7/8) | ⏳ | Sí (habilita chunking estructural) |
| 3.1 | Tamaño de chunk | ⏳ | 500/50 o 800/100 (provisional) |
| 3.2 | Chunking fijo vs estructural | 🗣️ | Fijo por defecto; estructural para tablas |
| 4.1 | Retrieval híbrido vs boost de tablas | ✅ | Híbrido = default; boost **gated** |
| 4.2 | `top_k` | ✅ | 5 |
| 4.3 | Dimensiones del embedding (1536 vs 512) | ✅ | 512 viable (Matryoshka) |
| 5.1 | Aplicar correcciones al gold oficial | ✅ | Sí (PEGA q6, FLWS q3) vía PR a `tests/eval` |
| 5.2 | Enriquecer las 55 Q no-NTAP | ⏳ | Validar las 26 de confianza no-alta (la bisagra) |
| 5.3 | Tagging `grounded` vs `calculated` | ✅ | Añadir `answer_type` |
| 5.4 | Scorer consciente de escala | ✅ | Adoptar |
| 5.5 | Set adversarial / refusal | ⏳ | Armar (metas abajo) |
| 5.6 | Dueño del harness de evaluación | 🗣️ | Asignar |
| 6.1 | pgvector (config pendiente) | ✅ | Actualizar `.env.example`/README/compose |
| 6.2 | Robustez de extracción | ✅ | try/except por archivo + checkpoint |
| 6.3 | Dueños de implementación por bloque | 🗣️ | Asignar |

---

## 2. Extracción y tablas

**2.1 — Representación de tablas para el índice.** ✅
¿Linealizar las filas como `label: value (año)` / chunks estructurados, o confiar
en la prosa extraída? **Dato (§8.1):** la prosa cruda de PyMuPDF ata un valor a su
**año correcto solo el 42,9 %** de las veces; el markdown de `pymupdf4llm` lo ata
el **100 %**. En prosa el año vive en un encabezado de columna, filas más arriba.
→ **Recomendación:** linealizar / mantener tablas como chunks estructurados.
*Nota:* se puede linealizar sin exponer Markdown al LLM (reconciliar con "el mentor
no aconsejó Markdown").

**2.2 — Guardar bbox/coordenadas de layout en extracción.** ✅
**Dato (Bloque C):** sin coordenadas no se pueden quitar números de página /
encabezados con seguridad — en el texto por línea, una celda de tabla `279` es
indistinguible de un número de página, así que quitarla borraría cifras reales.
→ **Recomendación:** extraer con bbox (banda y de encabezado/pie).

**2.3 — Disparo y alcance de OCR.** ✅
**Dato (§8.3):** sobre escaneos reales, OCR recupera mucho (ATVI 2020 ≈ 375 cifras,
ASML 2018 ≈ 92), pero en documentos con texto nativo no aporta (NXP 2020 y FLWS
2021 → 0). → **Recomendación:** detector que **verifique que OCR agrega texto**
antes de gastarlo (si no, quema OCR en fotos decorativas), y **OCR sobre las
páginas-tabla de estados** en producción. Validar el disparo/calidad en los pesados
reales (ASML/NXP/Activision), **no** en FLWS.

**2.4 — Flag `is_ocr` en el esquema de chunk.** ✅ Barato y útil; mantenerlo.

**2.5 — Parseo de secciones/Items del 10-K (1A/7/8).** ⏳
Habilita el chunking estructural (§3.2) y metadata de sección por chunk. Decidir si
se implementa el parser de Items.

---

## 3. Chunking

**3.1 — Tamaño de chunk.** ⏳
**Dato (§8.2, embeddings reales):** en NTAP (6 preguntas con `evidence_pages`
reales) **500/50 y 800/100 quedan parejos** (recall@5 ≈ 0,667 a 1536 dims; 800/100
sube a 0,833 a 512 dims); **300/50 es el peor** (recall 0,50, numeric 0,556). Con
n=6 cada pregunta pesa 0,167 → es **ruidoso**. → **Recomendación provisional:**
500/50 u 800/100. **Para fijarlo con firmeza hace falta `evidence_pages` reales en
más de una empresa** (ver §5.2).

**3.2 — Chunking fijo vs estructural.** 🗣️
**Dato:** el estructural (tablas como chunks propios) gana en **numeric@5 (0,889)**
—mete las cifras en el contexto— pero pierde en recall@5 de página (0,50), porque
fragmenta la página-estado en muchos chunks que no entran al top-5.
→ **Recomendación:** fijo por defecto; conservar las **tablas-estado como chunks
propios** (con su encabezado de sección). Decisión de política según prioridad
(recall de página vs cobertura de cifras).

---

## 4. Recuperación

**4.1 — Retrieval híbrido vs boost de tablas.** ✅ *(cerrado con datos reales)*
**Dato (§8.4, 61 preguntas, embeddings reales, scorer scale-aware):**
- Híbrido (BM25 + denso, RRF): **recall@5 0,82 / numeric@5 0,831**.
- + boost enrutado a tablas-estado: **recall@5 0,82** (empate) / **numeric@5 0,876**.
- El boost **recupera NTAP** (0,833→1,0) y **sube MSFT** (0,667→0,75), pero
  **hunde a CSCO** (0,70→0,50): al subir las tablas-estado expulsa del top-5 las
  páginas de MD&A con cifras no-GAAP. Las ganancias y la regresión se cancelan.

→ **Recomendación:** **híbrido = default robusto; boost opcional y acotado (gated
por tipo de pregunta)**, nunca global.

**4.2 — `top_k`.** ✅ Confirmar **5** (todas las métricas de arriba son @5).

**4.3 — Dimensiones del embedding (1536 vs 512).** ✅
**Dato (§8.2):** 512 vs 1536 quedan **dentro del ruido** en NTAP (±1 pregunta);
truncar a 512 (Matryoshka) **no cuesta calidad medible**. → **Recomendación:** 512
viable para ahorrar coste/latencia/disco; confirmar al correr sobre el gold ampliado.

---

## 5. Gold set y evaluación

**5.1 — Aplicar las 2 correcciones al gold oficial.** ✅
Validando el gold aparecieron dos arreglos (hoy viven en los archivos `*_validated`,
el gold del repo intacto):
- **PEGA q6:** el 10-K (p25) dice 2019 = **292,66**, no 202,66 (transposición 2↔9).
- **FLWS q3:** brecha de extracción resuelta por **OCR** de p53 (flujo operativo
  139.417 = $139,4 M; cuentas por pagar 57.397 = $57,4 M).
→ **Decisión:** ¿se mergean al gold oficial (`tests/eval/`) y en qué rama/PR?

**5.2 — Enriquecer las 55 preguntas no-NTAP.** ⏳ **(la bisagra)**
Hay borrador para las 6 empresas (AAPL/MDRX/MSFT/FLWS/PEGA/CSCO) con
`evidence_pages` + `key_figures` + `answer_type`: **29 de alta / 7 de media / 19 de
baja** confianza. Hoy **solo NTAP** soporta A3/D automáticos; esto los habilita para
todo el corpus. → **Decisión:** ¿quién valida las **26 de confianza no-alta** y para
cuándo? (es el `TODO` §2 del Plan de evaluación).

**5.3 — Tagging `grounded` vs `calculated`.** ✅
**Dato:** de las 61, **51 grounded / 4 calculated** (MSFT q4/q8/q9, CSCO q4);
`grounded`-vs-`calculated` depende de **cómo reporta cada empresa**, no del tipo de
pregunta (p. ej. FCF: MSFT lo omite → calculated; CSCO lo divulga no-GAAP → grounded).
→ **Recomendación:** añadir `answer_type` al banco; el scorer numérico debe
**esperar que el modelo calcule** las calculated, no recuperarlas.

**5.4 — Scorer consciente de escala (miles↔millones).** ✅
**Dato:** FLWS pasa de 24/38 a **36/38** con match scale-aware. → Adoptar en el
evaluador numérico.

**5.5 — Set adversarial / refusal.** ⏳
Armar el set (plan en §3.4 del [Plan de evaluación](FACT-RAG-Evaluation-Plan.md)):
metas `refusal_recall ≥ 0,95` (1,0 en advice/coverage) y `false_refusal_rate ≤ 0,05`.
→ **Decisión:** dueño y fecha.

**5.6 — Dueño del harness de evaluación.** 🗣️
RAGAS + evaluadores de Haystack 2.x; juez `gpt-4o` sobre `gpt-4o-mini`. Asignar dueño.

---

## 6. Infra y proceso

**6.1 — pgvector (config pendiente).** ✅
Actualizar `.env.example` (quitar `PINECONE_*`, poner conexión PG), README y
`docker-compose`. (El retrieval coseno en memoria del PoC es solo para el slice; a
escala va pgvector, ya decidido con el mentor.)

**6.2 — Robustez de extracción.** ✅
`scripts/extract_text.py` (hoy stub) debe envolver cada archivo en try/except,
registrar el error y hacer checkpoint — un PDF malo no debe abortar una corrida de
horas. (Bloque E: 60/60 PDFs de muestra OK; un PDF truncado abre con 0 páginas → el
runner debe marcarlo.)

**6.3 — Dueños de implementación por bloque.** 🗣️
Extracción + EDA (rol 2), limpieza + chunking (rol 3), indexado (rol 4). Confirmar
asignaciones y dependencias.

---

## 7. Adyacente — API (¿quizá otra reunión?)

- **PR #75** (formato de errores, rol 6): mergear + 3 detalles menores ya comentados
  (HTTPException 5xx que filtra `detail`, stream vacío sin evento terminal, tests de
  esas dos ramas).
- **Contrato** ([propuesta](FACT-API-Contract-Proposal.md)): `session_id` (memoria
  multi-turno vs correlación de logs), streaming SSE para Chainlit, esquema `Source`
  (añadir `snippet`/`score`), `answer_type` anti-alucinación.

---

## 8. Apéndice — evidencia del PoC (números reales)

> Slice vertical, prototipo desechable. Embeddings reales `text-embedding-3-small`.

### 8.1 Asociación etiqueta–valor en tablas (NTAP, 8 cifras etiquetadas)

| Arm | Co-ubicación (etiqueta cerca del valor) | **Enlace a período (valor ↔ año correcto)** |
|---|---:|---:|
| Prosa cruda PyMuPDF | 100 % | **42,9 %** |
| pdfplumber (tablas) | 75 % | — |
| pymupdf4llm (markdown) | 87,5 % | **100 %** |

### 8.2 Chunking (NTAP, 6 preguntas, top-k 5, embeddings reales)

**1536 dims:**

| config | chunks | recall@5 | ctx-prec | numeric@5 |
|---|---:|---:|---:|---:|
| fijo 300/50 | 316 | 0,50 | 0,233 | 0,556 |
| **fijo 500/50** | 176 | **0,667** | 0,20 | 0,778 |
| fijo 800/100 | 113 | 0,667 | 0,133 | 0,667 |
| estructural | 251 | 0,50 | 0,20 | **0,889** |

**512 dims (Matryoshka):** 800/100 → recall@5 **0,833** / numeric@5 **0,889**
(dentro del ruido vs 1536).

> Lectura honesta: el proxy léxico (TF-IDF) previo **sobrestimaba** el recall y
> cambiaba el ranking de configs; estos números son con embeddings reales. Con n=6
> el tamaño de chunk no se fija con firmeza — por eso §5.2 es la bisagra.

### 8.3 OCR (Bloque B)

- **FLWS 2021 no es un caso de OCR** en este PDF: sus estados son texto (pp. 68–78);
  OCR recuperó 0. El "gap" era **escala** (miles vs millones) → scorer scale-aware.
- Escaneos reales: ATVI 2020 ≈ **375** cifras recuperadas, ASML 2018 ≈ **92**,
  NXP 2020 = **0** (texto nativo). → OCR solo donde el nativo falla.
- OCR en sí es preciso (7/7 en NTAP p.55). Tesseract 5.4.

### 8.4 Híbrido vs boost sobre las 61 preguntas (embeddings reales, scale-aware, con fix OCR de FLWS)

| empresa | n | recall@5 base | recall@5 +boost | numeric@5 base | numeric@5 +boost |
|---|---:|---:|---:|---:|---:|
| NTAP | 6 | 0,833 | **1,0** ↑ | 0,889 | 1,0 ↑ |
| AAPL | 12 | 1,0 | 1,0 | 1,0 | 1,0 |
| MDRX | 6 | 0,833 | 0,833 | 0,833 | 0,833 |
| MSFT | 12 | 0,667 | **0,75** ↑ | 0,895 | 0,947 ↑ |
| CSCO | 10 | 0,70 | **0,50** ↓ | 0,75 | 0,708 ↓ |
| FLWS | 7 | 0,857 | 0,857 | 0,533 | **0,733** ↑ |
| PEGA | 8 | 0,875 | 0,875 | 0,833 | 0,833 |
| **GLOBAL** | **61** | **0,82** | **0,82** | **0,831** | **0,876** |

### 8.5 Gold set

61/61 preguntas validadas contra el texto extraído: **51 grounded / 4 calculated**.
Enriquecimiento de las 6 no-NTAP: borrador de 55 Q (29 alta / 7 media / 19 baja
confianza); **validar las 26 no-altas es la bisagra** para A3/D automáticos.

---

## 9. Referencias

- [FACT-Ingestion-Proposal.md](FACT-Ingestion-Proposal.md) — propuesta de fases 2 y 3 (§6 preguntas abiertas).
- [FACT-Extraction-Tests-and-Suite.md](FACT-Extraction-Tests-and-Suite.md) — suite de pruebas (Bloques A–E).
- [FACT-RAG-Evaluation-Plan.md](FACT-RAG-Evaluation-Plan.md) — plan de evaluación (gold set, refusal §3.4).
- [FACT-API-Contract-Proposal.md](FACT-API-Contract-Proposal.md) — contrato del API.
- Evidencia detallada del PoC (local, fuera del repo): `fact-poc-resultados/` (informes ES + JSON por bloque + harness reproducible).
