# FACT — PoC de ingesta · Parte 2 · Informe consolidado de validación del gold set

**Autor:** ingrevelo · **Fecha:** 2026-12-10
**Alcance:** validación del *gold set* de evaluación (preguntas/respuestas de referencia) de las 6 empresas que aún no estaban enriquecidas por el autor (AAPL, MDRX, MSFT, CSCO, FLWS, PEGA). NTAP ya venía enriquecida por el autor.
**Estado:** PROPUESTA para revisión del equipo. Este informe se comparte en el repo; los archivos `*_validated.json` que lo respaldan siguen en el workspace del PoC (todavía no en el repo) y se integrarán en el PR del eval (ver §6).
**Contexto:** forma parte del PoC de ingesta. Ver también la [propuesta de ingesta (fases 2 y 3)](FACT-Ingestion-Proposal.md) y la [agenda de la reunión](FACT-Ingestion-Meeting-Agenda.md).

> **Qué significa "validado" acá.** Para cada pregunta verifiqué **contra el texto extraído del 10-K** que cada cifra/frase de la respuesta esté realmente en la(s) página(s) propuesta(s). **No inventé páginas ni ground truth.** Donde el autor había dejado `source.page` (AAPL, MDRX) se usó como cruce; en el resto confirmé la presencia de las cifras/frases y elegí la página de evidencia principal. Las dudas reales quedaron marcadas (`flags`), no resueltas a la fuerza.

---

## 1. Resumen

| Empresa | Año | Preguntas | grounded | calculated | Pendiente |
|---|---|---:|---:|---:|---|
| AAPL | 2022 | 12 | 12 | 0 | — |
| MDRX | 2021 | 6 | 6 | 0 | — |
| MSFT | 2021 | 12 | 9 | 3 | — |
| CSCO | 2020 | 10 | 9 | 1 | — |
| FLWS | 2021 | 7 | 7 | 0 | ✅ q3 resuelto por OCR |
| PEGA | 2020 | 8 | 8 | 0 | ✅ q6 corregido (292.66) |
| **Subtotal validado** | | **55** | **51** | **4** | |
| NTAP | 2022 | 6 | *ya enriquecida por el autor* | | — |
| **TOTAL gold** | | **61** | | | |

- **55 preguntas validadas** en esta Parte 2 + 6 de NTAP = **61/61 cubiertas** (7 sets).
- **51 grounded / 4 calculated.** Las 4 `calculated`: **MSFT q4, q8, q9** y **CSCO q4**.
- **Las 2 correcciones de la §4 YA se aplicaron** (2026-12-10): PEGA q6 corregido a 292.66 y FLWS q3 recuperado por OCR. Ver §4.

---

## 2. Detalle por pregunta

Leyenda: **G** = grounded (la respuesta se lee literal en el documento) · **C** = calculated (el titular se deriva; en el documento solo están los componentes) · ⚠️ = tiene `flag`.

### AAPL 2022 — 12/12 grounded
| Q | Tipo | Páginas | Contenido |
|---|---|---|---|
| q1 | G | 24, 25 | ventas netas 394,328 / 365,817 / +8% |
| q2 | G | 24, 40 | ventas por categoría (5) + crecimientos |
| q3 | G | 25, 52 | ventas por geografía (5) |
| q4 | G | 26 | márgenes brutos (6 %) |
| q5 | G | 32, 38 | utilidad neta 99,803 / 94,680; EPS 6.11 / 5.61 |
| q6 | G | 26, 32 | I+D 26,251 / 21,914 |
| q7 | G | 23, 49 | recompras $90.2B / dividendos $14.8B |
| q8 | G | 25 | definición de segmentos |
| q9 | G | 4 | líneas de producto |
| q10 | G | 8 | riesgo macro |
| q11 | G | 4, 37 | año fiscal (def. en p4; Notes en p37) |
| q12 | G | 54 | auditor (Ernst & Young) |

### MDRX 2021 — 6/6 grounded *(cruzado con `source.page` del autor)*
| Q | Tipo | Páginas | Contenido |
|---|---|---|---|
| q1 | G | 34 | ingresos por categoría: $1.5B / 916M / 587M |
| q2 | G | 9 | dos segmentos |
| q3 | G | 11 | empleados por país (8,000 + %) |
| q4 | G | 12 | directivos (nombres/edades) |
| q5 | G | 18 | Practice Fusion / DPA |
| q6 | G | 10 | dependencia de un cliente (12% / 10%) |

*Nota:* reclasifiqué **q3 a grounded** (el borrador la marcaba `calculated`): los porcentajes de plantilla los **divulga la empresa** ("approximately 60%…"); el "approximately" es suyo, no un cálculo nuestro.

### MSFT 2021 — 9 grounded / 3 calculated
| Q | Tipo | Páginas | Contenido |
|---|---|---|---|
| q1 | G | 34, 48 | ingresos 143,015 → 168,088 (+18%) |
| q2 | G | 35, 84 | 3 segmentos + crecimientos |
| q3 | G | 36 | Azure +50%; server products +$11.2B / +27% |
| q4 | **C** | 35, 84 | márgenes de segmento (~45/43/36%) **derivados** de ingresos operativos reportados (24,351/26,126/19,439) |
| q5 | G | 34, 48 | utilidad 44,281 → 61,271; EPS 5.76 → 8.05 |
| q6 | G | 35 | impuesto único India +$620M / +$0.08 |
| q7 | G | 37, 48 | I+D 20,716 / 19,269 |
| q8 | **C** | 51 | **FCF 56,118 = 76,740 − 20,622** (56,118 ausente del texto) |
| q9 | **C** | 51 | **total devuelto 43,906 = 27,385 + 16,521** (43,906 ausente) |
| q10 | G | 16 | empleados 181,000 (103,000 + 78,000) |
| q11 | G | 34 | margen bruto cloud comercial +4 pts a 71% |
| q12 | G | 35 | suscriptores M365 +22% a 51.9M |

### CSCO 2020 — 9 grounded / 1 calculated
| Q | Tipo | Páginas | Contenido |
|---|---|---|---|
| q1 | G | 52, 53 | ingresos 51,904 → 49,301 (−5%) |
| q2 | G | 61 | IP −10%, Security +12% (tabla de productos) |
| q3 | G | 62, 63 | margen bruto 62.9% → 64.3% (+1.4 pts) |
| q4 | **C** | 53, 80 | EPS sube pese a caída de utilidad: **−199M acciones = diferencia derivada** (EPS 2.61→2.64 y −4% reportados) |
| q5 | G | 5 | software 29% / suscripciones 74% |
| q6 | G | 96 | RPO 28,354 / ~54% |
| q7 | G | 59, 122 | Américas 29,291 |
| q8 | G | 67 | **FCF 14,656 SÍ divulgado** (no-GAAP, p67) |
| q9 | G | 68 | efectivo devuelto 8,635 = 6,016 + 2,619 (tabla de capital) |
| q10 | G | 55, 69 | COVID / Webex / Business Resiliency |

### FLWS 2021 — 7/7 grounded *(documento en escala de miles)*
| Q | Tipo | Páginas | Contenido |
|---|---|---|---|
| q1 | G | 3, 33 | negocio / 3 segmentos |
| q2 | G | 3, 40 | ingresos 2,122.2M / 1,489.6M / +42.5% (texto: `2,122,245` miles) |
| q3 ⚠️ | G | 46, 58 | op. cash flow 173.3M (p46) + utilidad 118.7M (p58); **falta 139.4 y 57.4** |
| q4 | G | 34, 35 | riesgo COVID (Harry & David 38 de 39) |
| q5 | G | 40, 58, 69 | utilidad 59.0→118.7M; op. income 80.4→149.1M (p69, miles); margen 41.8→42.2% |
| q6 | G | 63 | deuda total 181.5M / term loan 185.0M / 92.6M previo |
| q7 | G | 41, 69 | Consumer Floral 1,025.0M (~48%, +72.8%); Gourmet 955.6M; BloomNet 142.9M |

### PEGA 2020 — 8/8 grounded
| Q | Tipo | Páginas | Contenido |
|---|---|---|---|
| q1 | G | 4, 5 | modelo de negocio (transición a suscripción) |
| q2 | G | 5 | 4 factores de éxito |
| q3 | G | 23, 26 | mudanza de HQ (Cambridge, pago único $18M, Feb/Oct 2021) |
| q4 | G | 10 | empleados 5,776 (2,476 / 1,306 / 1,668 / 326) |
| q5 | G | 20 | efectivo fuera de EE.UU. $66.0M |
| q6 ⚠️ | G | 25 | gráfico de acción $100 — **error en el gold** (ver §4) |
| q7 | G | 38, 39 | balance/resultados (miles): 1,604,262 / 460,135 / 1,062,090 / 1,017,517 / 310,913 |
| q8 | G | 105 | subsidiarias + jurisdicciones (Exhibit 21) |

---

## 3. Hallazgos transversales (para el diseño del eval)

1. **`grounded` vs `calculated` depende de *cómo reporta cada empresa*, no del tipo de pregunta.** El mejor ejemplo es el flujo de caja libre:
   - **MSFT** no publica el FCF → la cifra (56,118) **no está en el texto** → `calculated` (el chatbot debe restar 76,740 − 20,622).
   - **CSCO** publica una **reconciliación no-GAAP** → el FCF (14,656) **está literal en p67** → `grounded`.
   Conclusión: el eval debe tolerar ambos caminos (recuperar vs calcular) según el documento.

2. **Las 4 respuestas `calculated`** exigen aritmética del modelo, no recuperación:
   - MSFT q4 (márgenes de segmento = utilidad operativa / ingresos),
   - MSFT q8 (FCF = flujo operativo − capex),
   - MSFT q9 (total devuelto = recompras + dividendos),
   - CSCO q4 (reducción de 199M acciones = diferencia de recuentos reportados).

3. **FLWS obliga al scorer scale-aware (item 1).** Los estados reportan en **miles** (`2,122,245`) y el gold en **millones con decimal** (`$2,122.2M`). Sin el `value_present(scale_aware=True)` del item 1, casi todas las preguntas de FLWS fallan. Validado en `scale_note` del archivo.

4. **La calidad de extracción es el cuello de botella real, no el scorer — y se comprobó de punta a punta.** Las 2 "misses" que el item 1 no podía resolver (FLWS 139.4 y 57.4) **no eran defecto del scorer**: estaban en el documento (p53, estado de flujos) pero esa tabla **no se textualizó** en la extracción nativa. Al correr **OCR (Tesseract 5.4, 350 dpi) sobre p53** se recuperó la línea completa: `Net cash provided by operating activities 173,290 139,417 78,100` y `Accounts payable and accrued expenses 57,397` → **139.4 y 57.4 recuperadas exactas**. Esto cierra el círculo item 1 (scorer) + item 2 (OCR funciona) + item 3 (gold): **el arreglo es OCR sobre las páginas-tabla, no tocar el scorer.** Texto OCR guardado en `enrichment_draft/FLWS_2021_statements_ocr.json`.

---

## 3bis. Métricas de recuperación sobre las 61 preguntas (nuevo)

Con el gold validado en las 7 empresas ya se puede **medir recuperación sobre las 61 preguntas** (antes solo sobre 24). Corrida con el mismo harness: chunking estructural + híbrido BM25+denso (RRF, OpenAI `text-embedding-3-small`), con el texto OCR de FLWS pp.50-53 inyectado al corpus. `numeric@5` es scale-aware (ítem 1) y **excluye las cifras `derived`** de las 4 preguntas calculated (no son recuperables por definición). Archivo: `block_d_route_all61.json`.

| Empresa | n | recall@5 (híbrido) | recall@5 (+boost) | numeric@5 (híbrido) | numeric@5 (+boost) |
|---|--:|--:|--:|--:|--:|
| NTAP | 6 | 0,833 | **1,0** ↑ | 0,889 | 1,0 ↑ |
| AAPL | 12 | 1,0 | 1,0 | 1,0 | 1,0 |
| MDRX | 6 | 0,833 | 0,833 | 0,833 | 0,833 |
| MSFT | 12 | 0,667 | **0,75** ↑ | 0,895 | 0,947 ↑ |
| CSCO | 10 | 0,70 | **0,50** ↓ | 0,75 | 0,708 ↓ |
| FLWS | 7 | 0,857 | 0,857 | 0,533 | **0,733** ↑ |
| PEGA | 8 | 0,875 | 0,875 | 0,833 | 0,833 |
| **GLOBAL** | **61** | **0,820** | **0,820** | **0,831** | **0,876** |

Lectura:
- **Línea base honesta:** híbrido solo → **recall@5 0,82 / numeric@5 0,83** sobre 61 (el 0,958 previo era sobre 24 preguntas de 3 empresas favorables).
- **El boost enrutado es un empate en recall a escala (0,82 → 0,82):** recupera NTAP q5 y sube MSFT, pero **hunde a CSCO (0,70 → 0,50)** —al subir las tablas-estado expulsa del top-5 las páginas de MD&A con cifras no-GAAP (FCF p67). Las ganancias y la regresión se cancelan.
- **El boost sí sube numeric@5 (0,83 → 0,88):** cuando acierta la página, concentra más cifras. **FLWS numeric 0,533 → 0,733** confirma además que la inyección del OCR funcionó (139.417/57.397 ya recuperables).
- **Conclusión (cuantificada sobre 61):** híbrido = default robusto; boost **opcional y acotado** (gated por tipo de pregunta).

## 4. Correcciones — **APLICADAS (2026-12-10)**

### 4.1 PEGA q6 — error en el gold → **corregido**
La tabla de rendimiento de la acción en **p25** del 10-K dice, para $100 invertidos:
`2015 $100 · 2016 $131.46 · 2017 $172.58 · 2018 $175.44 · 2019 $292.66 · 2020 $490.22`
El gold tenía **2019 = 202.66** (transposición 2↔9). **Corregido a 292.66** en `pega_2020_validated.json` (tanto en `expected_answer` como en `key_figures`). El gold original del repo (`tests/eval/pega_2020_questions.json`) **no se tocó**: la corrección vive en el archivo validado, lista para el futuro PR.

### 4.2 FLWS q3 — brecha de extracción → **resuelta por OCR**
Las páginas de estados primarios (**pp.50-53**) no textualizaron sus tablas (solo extrajo el pie "See accompanying Notes"); p53 es el **estado de flujos de caja**. Al correr **OCR (Tesseract 5.4, 350 dpi)** sobre p53 se recuperó:
`Net cash provided by operating activities 173,290 139,417 78,100` y `Accounts payable and accrued expenses 57,397 …`
→ el **flujo operativo del año previo = 139,417 ($139.4M)** y el **aumento de cuentas por pagar = 57,397 ($57.4M)** quedan **grounded en p53**. `flws_2021_validated.json` q3 ahora lista evidencia `[46, 53]` con las 4 cifras y un `resolved_note`; el texto OCR está en `enrichment_draft/FLWS_2021_statements_ocr.json`.

**Acción que queda para el pipeline real (no para este gold):** la ingesta de producción debe **OCR-ear las páginas-tabla de estados** (en FLWS, pp.50-53) para que esas cifras estén en el corpus que ve el chatbot. El gold de evaluación ya no está bloqueado.

---

## 5. Archivos

Carpeta: `fact-poc-resultados/parte2/enrichment_draft/`
- `aapl_2022_validated.json`, `mdrx_2021_validated.json`, `msft_2021_validated.json`,
  `csco_2020_validated.json`, `flws_2021_validated.json`, `pega_2020_validated.json`

Cada archivo usa el esquema enriquecido (igual que `ntap_2022_questions.json`): `evidence_pages`, `key_figures` (`label`/`value`/`unit`/`tolerance`), `answer_type` (`grounded`/`calculated`), `source` original, y `flags`/`scale_note` donde corresponde. Scripts de validación y armado en `fact-poc-resultados/parte2/scripts/` (`validate_<ticker>.py`, `finalize_<ticker>.py`).

## 6. Siguiente paso sugerido

Cuando apruebes el contenido, convertir los 6 `*_validated.json` al esquema de `tests/eval` y abrirlo como **PR en rama nueva** (política del repo: solo ingrevelo mergea a main). Las dos correcciones de §4 ya están aplicadas en los archivos validados. Aparte del gold, el pipeline de ingesta real debe **OCR-ear las páginas-tabla de estados** (p.ej. FLWS pp.50-53) para que esas cifras estén en el corpus.
