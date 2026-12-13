# FACT — Pruebas de extracción y suite de pruebas de ingesta

> **Estado:** borrador para la reunión de ingesta (documento de trabajo, aún no es decisión final).
> **Autor:** ingrevelo · **Fecha:** 2026-12-10
> **Coteja:** el documento de avances de extracción de **@JuanPabloS1610** (rol 3, limpieza & chunking) contra [`docs/FACT-Ingestion-Proposal.md`](FACT-Ingestion-Proposal.md).
> **Relacionado:** [`FACT-RAG-Evaluation-Plan.md`](FACT-RAG-Evaluation-Plan.md) (métricas), [`FinalProject-FinancialAdvisor-Decisions-ES.md`](FinalProject-FinancialAdvisor-Decisions-ES.md) (Decisiones 1, 3, 6, 8).

---

## 0. Qué cubre este documento

Juan Pablo (rol 3) compartió un documento con **pruebas empíricas de extracción de texto** sobre el corpus. Este doc:

1. Resume esas pruebas.
2. Las **coteja** con la propuesta de ingesta (fases 2 y 3).
3. Propone un **suite de pruebas más amplio** para cerrar con datos las decisiones que siguen abiertas.

La conclusión corta: **las pruebas confirman el núcleo de la propuesta de extracción y le ponen números.** Lo que queda por decidir es **tablas** (asociación etiqueta–valor), **chunking** (estructural vs fijo) y el **etiquetado de preguntas de cálculo**. El suite de §3 está diseñado para decidir esos tres.

---

## 1. Resumen de las pruebas de @JuanPabloS1610

Comparó **8 métodos de extracción** sobre **6 de los 7 sets del banco de evaluación** (54 preguntas: Apple 2022, Cisco 2020, Allscripts 2021, Microsoft 2021, NetApp 2022, Pegasystems 2020 — falta solo **FLWS**, el caso con estados financieros en imagen, que probó aparte).

**Métrica:** tiempo por documento + **% de cifras esperadas que aparecen** en el texto extraído (proxy aproximado), más una auditoría de páginas-imagen.

| Método | s/doc | Cifras halladas | Observación |
|---|---|---|---|
| **PyMuPDF** | **0,7** | **93,5%** | Más rápido, misma calidad |
| PyMuPDF ordenado | 6 | 93,5% | Sin ganancia, 8× más lento |
| pypdf | 12 | 93,5% | Misma calidad, más lento |
| pdfminer | 28 | 77,8% | Falló en Pegasystems (108 páginas vacías) |
| pdfplumber | 44 | 93,5% | Misma calidad, el más lento de texto |
| pymupdf4llm | 57 | 93,5% | Tablas en Markdown; ~80× más lento |
| PyMuPDF + OCR (Tesseract) | 0,7–2 | 93,5% | No aportó nada en estos 6 documentos |

Extrapolado a 198 documentos: PyMuPDF ≈ 2 min; pymupdf4llm ≈ 3 h. No probó `pdftotext` (requiere Poppler en Windows) ni Docling (modelos pesados).

**Auditoría de páginas-imagen:** 200 PDFs (198 del alcance + 2 de evaluación), 34.659 páginas. Solo **727 (2,1%)** vacías o dominadas por imagen —un **tope**, incluye fotos decorativas y páginas en blanco—; 146/200 PDFs (73%) tienen al menos una, solo 18 tienen más de 10. **OCR de todas ≈ 7 min.** Más cargados: ASML 2018 (28/226), ASML 2019 (19), ASML 2021/2022 (17), NXP 2020 (17), Activision 2020 (15), Baidu 2018 (15).

**Estimación de chunks:** ≈ **66.000** (500 tok / 50 solape) a ≈ **119.000** (300/50). Base: 34.659 págs × ~3.400 chars/pág ≈ 30 M tokens, margen ±30%.

El documento declara sus límites: 6 documentos, métrica aproximada, auditoría que sobreestima las páginas que necesitan OCR.

---

## 2. Cotejo con la propuesta de ingesta

### 2.1 Coincidencias (las pruebas validan la propuesta con datos)

| Decisión | Propuesta (§) | Dato empírico de las pruebas |
|---|---|---|
| **Extractor = PyMuPDF por página** | §1 | Misma calidad que todos, 17–60× más rápido; ~2 min para los 198 |
| **Salida = 1 JSON por documento, nivel página** | §1 | Idéntico (preserva `page` para citar) |
| **OCR solo en páginas escaneadas/imagen, no masivo** | §1 | Cuantificado: 2,1% de páginas, ~7 min; respalda el flag "escaneado" del EDA |
| **Limpieza: cabeceras/pies repetidos, nº de página, de-hyphenation** | §2 | Misma lista, + la disciplina de **medir cuánto elimina cada regla** |

La propuesta §1 decía *"si los escaneados son ~0, no hacemos OCR"* sin número. Las pruebas **ponen el número** (2,1%, tope) y definen el caso de uso: OCR dirigido a esas páginas, marcándolas `ocr: true`.

### 2.2 Divergencias y complementos (a conciliar en la reunión)

1. **Flag `ocr` por página** — Juan Pablo lo agrega al JSON de extracción (`{page, text, ocr}`); el esquema de §1 no lo tenía. **Adoptarlo:** es barato y permite auditar/filtrar lo que vino de OCR. Debería propagarse al chunk como `is_ocr`.
2. **Tablas (hueco real)** — La propuesta §2 propone **linealizar** cada fila como `etiqueta: valor (año)` y tratar la tabla como chunk propio. La métrica de las pruebas **no toca esto**: mide si la *cifra aparece en el texto*, no si **queda pegada a su etiqueta y período**. Se probó `pymupdf4llm` (tablas en Markdown) pero se descartó por lento (~80×) con igual recuperación de cifras — la métrica no podía ver la ventaja de la asociación etiqueta–valor. **Ni las pruebas ni la propuesta cierran la decisión de tablas**; hace falta una prueba específica (Bloque A2).
3. **Chunking estructural vs fijo** — Las pruebas son de **fase 2 (extracción)**; no entran en §3 (la decisión grande), que sigue abierta. La estimación de chunks (66k–119k) **alimenta** esa decisión: 300/50 casi duplica el conteo.

### 2.3 Punto desactualizado (menor)

El documento cita el **límite de 100.000 vectores del free tier de Pinecone**. El equipo ya decidió **pgvector** (propuesta §0: *"ya no aplica el límite del free tier de Pinecone"*). No cambia el análisis, pero conviene notarlo. El **conteo de chunks sí sigue siendo útil**: dimensiona pgvector y el trade-off de tamaño de chunk.

### 2.4 Hallazgo transversal: las cifras "que faltan" son cálculos

> Ejemplos del propio documento: 56.118 = free cash flow de Microsoft (76.740 − 20.622); 43.906 = suma de recompras + dividendos.

Dos consecuencias para el equipo:

- La extracción es **mejor** que el 93,5% aparente: el ~6,5% "perdido" es mayormente aritmética, no fallas de extracción.
- **Rol 5 (RAG) y banco de eval:** hay preguntas que exigen que el chatbot **calcule**, no solo recupere. Hay que **etiquetar** esas preguntas (retrieval vs cálculo), o la métrica de *numeric correctness* castigará injustamente a la extracción y al retrieval (Bloque A4).

---

## 3. Suite de pruebas ampliado

El trabajo de Juan Pablo es un buen punto de partida, pero es **una métrica aproximada sobre 6 documentos**. Proponemos 5 bloques, atados a las métricas que ya define el plan de evaluación (**recall@k**, **citation accuracy**, **numeric correctness**).

### 3.1 Plan de corpus (3 niveles)

- **Gold** — los **7 sets del banco** (61 preguntas): añadir **FLWS** explícito como caso imagen (quedó aparte).
- **Imagen-heavy** — los que marcó la auditoría: **ASML 2018–2022, NXP 2020, Activision 2020, Baidu 2018** + reportes "de revista".
- **Escala / robustez** — muestra estratificada aleatoria de las 48 empresas × años (2016–2022).

### 3.2 Bloque A — Fidelidad de extracción *(amplía lo de Juan Pablo)*

- **A1. Presencia de cifras** (la métrica actual) — rápida, como proxy.
- **A2. Asociación etiqueta–valor** *(NUEVA; decide lo de tablas):* ¿la cifra queda junto a su fila y período tras extraer/limpiar? Compara prosa cruda vs linealizada vs Markdown (pymupdf4llm).
- **A3. Integridad de cita:** la `page` guardada contiene de verdad ese texto.
- **A4. Etiquetado retrieval vs cálculo:** marcar cada pregunta del banco (cierra el hallazgo de §2.4).

### 3.3 Bloque B — OCR: disparo y calidad

- **B1. Precisión / recall del detector** de página-imagen sobre muestra etiquetada (no gastar OCR en fotos decorativas; no perder estados en imagen tipo FLWS).
- **B2. Recuperación de cifras por OCR** en las páginas-estado (plantilla: el 24/26 → 26/26 observado en FLWS).

### 3.4 Bloque C — Corrección de la limpieza

- **C1. Stats por regla** — cuánto elimina cada una (ya propuesto en el documento).
- **C2. Guard de no-pérdida:** que no borre líneas financieras reales (falsos positivos = 0).
- **C3. De-hyphenation / reflow:** palabras partidas se reúnen; ninguna cifra se parte.
- **C4. Determinismo (golden files):** mismo PDF → misma salida (hash estable) para detectar regresiones.

### 3.5 Bloque D — Chunking *(la decisión de fase 3)*

- **Configuraciones:** fijo 300/50, 500/50, 800/100, y **estructural por Item** (+ tabla como chunk propio).
- **Métricas por config** sobre las 61 preguntas: **recall@5**, **citation / evidence-page accuracy**, **numeric correctness**, + **nº de chunks, tamaño de índice, latencia**.
- Correr primero en el **vertical slice** (2–3 empresas), como ya propone la ruta de ingesta.

### 3.6 Bloque E — Robustez / borde

PDFs corruptos o encriptados, 0-byte, no-ASCII, PDFs enormes (ASML 226 pp.), y verificación del **de-dup** (199 → 198).

### 3.7 Dueños sugeridos

| Bloque | Dueño(s) |
|---|---|
| A (fidelidad) | rol 3 (@JuanPabloS1610) + rol 2 |
| A4 (etiquetado cálculo) | rol 3 + rol 5 + dueños del banco de eval |
| B (OCR) | rol 2 / rol 3 |
| C (limpieza) | rol 3 |
| D (chunking) | rol 3 + rol 5 |
| E (robustez) | rol 2 |

---

## 4. Qué queda por decidir en la reunión

Hereda las preguntas abiertas de la propuesta de ingesta (§6 de `FACT-Ingestion-Proposal.md`), ahora con datos para tres de ellas:

1. **Tablas:** ¿linealizar `etiqueta: valor` o confiar en la prosa? → decidir con **Bloque A2** (la métrica actual no lo resuelve).
2. **Chunking:** fijo vs estructural por Item → decidir con **Bloque D** sobre las 61 preguntas.
3. **Preguntas de cálculo:** etiquetarlas en el banco y definir si el cálculo lo hace el modelo (rol 5) → **Bloque A4**.
4. **Esquema del chunk:** incorporar `is_ocr` (de §2.2) y congelarlo como contrato con rol 4.
5. **Dimensiones del embedding:** 1536 vs 512 (sin cambios respecto a la propuesta; con pgvector no aprieta el espacio).

---

## 5. Referencias

- [`docs/FACT-Ingestion-Proposal.md`](FACT-Ingestion-Proposal.md) — método y ruta de fases 2 y 3.
- [`docs/FACT-RAG-Evaluation-Plan.md`](FACT-RAG-Evaluation-Plan.md) — recall@k, citation accuracy, numeric correctness; banco de 61 preguntas en `tests/eval/`.
- [`docs/FinalProject-FinancialAdvisor-Decisions-ES.md`](FinalProject-FinancialAdvisor-Decisions-ES.md) — Decisión 1 (corpus), 3 (chunking), 6 (embeddings), 8 (Haystack 2.x).
- Documento de avances de extracción de @JuanPabloS1610 (compartido por el equipo; base de este cotejo).
