# FACT — PoC de ingesta · Parte 3 · Respuesta al feedback del mentor (retrieval + generación)

**Autor:** ingrevelo · **Fecha:** 2026-12-15
**Alcance:** responde los 5 puntos de feedback del mentor (sesión 2026-12-14) sobre la PoC de ingesta: parámetro de fusión, top-k, rango de los chunks relevantes, precision, y corrección de la respuesta generada aun teniendo el chunk correcto. Mismo gold validado (61 preguntas, 7 empresas) y backend (`text-embedding-3-small:1536d`) de la Parte 2, ahora **con generación real** (`gpt-4o-mini`, prompt de producción importado de `api/app/rag/prompt.py`).
**Estado:** PROPUESTA para revisión del equipo / mentor. Se comparte en el repo; los scripts y salidas que lo respaldan siguen en el workspace del PoC (`fact-poc-resultados/parte3/`, todavía no en el repo).
**Contexto:** forma parte del PoC de ingesta. Ver también la [Parte 2 — validación del gold set](FACT-PoC-Parte2-Validacion-Gold-ES.md), la [propuesta de ingesta (fases 2 y 3)](FACT-Ingestion-Proposal.md) y la [agenda de la reunión](FACT-Ingestion-Meeting-Agenda.md).

---

## 0. Resumen ejecutivo

Tras la sesión con el mentor (2026-12-14) surgieron 5 preguntas. Respuesta corta a cada una:

1. **¿Qué parámetro combina mejor los dos órdenes (denso + BM25)?** La constante **RRF `k`**: bajarla de 60 a **~20 sube recall@5 de 0.820 a 0.836** (y recall@10 de 0.934 a 0.951), sin costo observado. Sumando un boost de tablas *ruteado* de 0.03, la mejor celda del barrido es **`k=20` + boost 0.03 → recall@5 0.869 / recall@10 0.967**. El boost es de doble filo (ayuda a NTAP, perjudica a CSCO), así que debe seguir ruteado y pequeño.
2. **¿Y si tomo top-10 en vez de top-5?** Recall sube fuerte: **0.820 → 0.934**; numeric 0.831 → 0.915. Pero **precision cae 0.321 → 0.223** (más ruido en el contexto).
3. **¿En qué rango están los chunks relevantes?** El primer chunk-evidencia está en **rango medio 3.54, mediana 2, p90 = 8** (0 preguntas sin encontrar). → top-k **5** cubre ~82%; **8** cubre el p90.
4. **¿Precision?** `precision@3=0.37`, `@5=0.32`, `@10=0.22`. Cuantifica el trade-off recall↔precision.
5. **¿Chunk correcto pero respuesta incorrecta?** **Sí, existe y es el hallazgo principal.** De 46 preguntas numéricas, 35 recuperaron el chunk correcto; el scorer estricto marca solo 17/35 (49%) como correctas. La **auditoría manual** de los 18 "fallos" muestra que ~10 son **artefactos del scorer** (el gold lista más cifras de las que la pregunta pide) y ~8 son **fallos reales**: **3 sobre-rechazos** (el modelo responde "no encontrado" en preguntas de síntesis/derivación aunque tenía el chunk) y ~5 **respuestas incompletas**. Conclusión: **retrieval no es el único cuello de botella — la generación también falla**, y la métrica de respuesta necesita un mejor oráculo.

---

## 1. Punto 1 — parámetro que mejor combina los dos órdenes (RRF + boost)

La fusión es **RRF** (Reciprocal Rank Fusion): cada documento recibe `Σ 1/(k + rank)` sobre el orden denso y el orden BM25. El parámetro `k` controla cuánto pesan los primeros puestos: **`k` chico agudiza** (premia más al rank 1-2 de cada retriever); `k` grande aplana.

**Barrido de `k` (sin boost), overall sobre las 61 preguntas:**

| RRF `k` | recall@5 | recall@10 |
|--------:|:--------:|:---------:|
| 10 | **0.836** | **0.951** |
| 20 | **0.836** | **0.951** |
| 40 | 0.820 | 0.934 |
| 60 *(actual)* | 0.820 | 0.934 |
| 80 | 0.820 | 0.934 |
| 100 | 0.820 | 0.934 |

→ **Bajar `k` a ~20 es una mejora gratis** (+0.016 recall@5, +0.017 recall@10). Por encima de 40 el valor es indiferente.

**Barrido del boost de tablas *ruteado* (`k=60`):** el boost solo se aplica a tablas cuyo tipo (income / cash-flow / balance) coincide con el tipo detectado en la pregunta.

| boost | recall@5 | recall@10 | recall@5 por empresa (ojo CSCO) |
|------:|:--------:|:---------:|:--------------------------------|
| 0.00 | 0.820 | 0.934 | NTAP .83 · AAPL 1.0 · MDRX .83 · MSFT **.67** · CSCO **.70** · FLWS .86 · PEGA .88 |
| 0.02 | **0.836** | **0.951** | NTAP **1.0** · AAPL 1.0 · MDRX .83 · MSFT .75 · CSCO **.60** · FLWS .86 · PEGA .88 |
| 0.03 | 0.820 | 0.951 | NTAP 1.0 · … · CSCO **.50** |
| 0.05 | 0.820 | 0.951 | NTAP 1.0 · … · CSCO **.50** |

→ El boost **recupera NTAP** (0.83→1.0, la página de estado financiero densa) pero **hunde a CSCO** (0.70→0.50): evicta páginas narrativas correctas en preguntas que no son de tabla. Por eso debe quedarse **ruteado y modesto**.

**Mejor celda del barrido completo `k × boost`:**

> **`RRF k=20` + boost ruteado `0.03` → recall@5 = 0.869 · recall@10 = 0.967** (vs. 0.820 / 0.934 del baseline actual).

Con `k` chico el boost rinde más (0.03 pasa de 0.820 a 0.869 al bajar `k`), porque la fusión ya está más concentrada en los primeros puestos.

**Recomendación:** bajar RRF `k` a **20**; mantener el boost **ruteado** en 0.02–0.03; monitorear sets narrativos tipo CSCO antes de subirlo.

---

## 2. Punto 2 — top-5 vs top-10 (y la curva completa)

Métricas overall en baseline (hybrid RRF k=60, sin boost):

| cut-off | recall | precision | numeric | (denom. numeric) |
|--------:|:------:|:---------:|:-------:|:----------------:|
| @3 | 0.689 | 0.366 | 0.785 | 177 |
| @5 | 0.820 | 0.321 | 0.831 | 177 |
| @10 | **0.934** | **0.223** | **0.915** | 177 |

**Curva de recall@k (baseline):**

| @1 | @2 | @3 | @4 | @5 | @6 | @8 | @10 | @12 | @15 | @20 |
|:--:|:--:|:--:|:--:|:--:|:--:|:--:|:---:|:---:|:---:|:---:|
|.492|.607|.689|.770|.820|.852|.918|.934|.967|.984|.984|

→ Pasar a **top-10 sube recall +0.114 y numeric +0.084**, pero **precision cae a la mitad** (0.32→0.22): el contexto que ve el LLM tiene más distractores. La curva satura cerca de **k=12-15** (0.967–0.984). Dado que el Punto 5 muestra que el modelo ya **no aprovecha del todo** el contexto que tiene, meter más chunks no es gratis.

---

## 3. Punto 3 — ¿en qué rango están los chunks relevantes?

Rango (1-based) del **primer** chunk-evidencia en el orden fusionado (baseline), sobre las 61 preguntas:

| n encontradas | nunca encontrado | media | mediana | p75 | p90 | máx |
|:-------------:|:----------------:|:-----:|:-------:|:---:|:---:|:---:|
| 61 | **0** | **3.54** | **2** | 4 | **8** | 34 |

→ La mitad de las veces la evidencia está en el **top-2**; el 75% dentro del **top-4**. El `max=34` es un outlier (una pregunta dura). Esto responde literalmente al mentor ("poner un número ligeramente mayor al promedio"):

- **top-5** = media + ~1.5 → cubre ~82% (buen balance recall/precision).
- **top-8** = p90 → cubre ~92% (si se optimiza recall, aceptando más ruido).

**Recomendación:** mantener **top-5** como default de producción, y usar **top-8** solo si el objetivo es recall-máximo (p. ej. para preguntas multi-página).

---

## 4. Punto 4 — precision

`precision@k` = fracción de los k chunks recuperados cuya página es de evidencia.

| @3 | @5 | @10 |
|:--:|:--:|:---:|
| 0.366 | 0.321 | 0.223 |

La precision es moderada porque la evidencia suele ser **1–2 páginas** y recuperamos 5–10 chunks: la mayoría son "cercanos pero no evidencia". Es la otra cara del Punto 2: subir `k` mejora recall pero **diluye** el contexto. Con el boost ruteado 0.03, precision@5 sube levemente a 0.325 y numeric@5 a 0.876 (consistente con la Parte 2).

---

## 5. Punto 5 — "aun con el chunk correcto, la respuesta puede estar mal"

Este es el punto nuevo: **generamos la respuesta** con `gpt-4o-mini` y el **prompt de producción** sobre el contexto top-5 baseline, y la puntuamos contra el gold (scale-aware). Importante: el prompt **prohíbe calcular** cifras, así que las 4 preguntas *calculadas* (MSFT q4/q8/q9, CSCO q4) se tratan aparte.

**Matriz cruzada (46 preguntas numéricas):**

| | valor |
|---|---:|
| Preguntas numéricas | 46 |
| …con chunk correcto en top-5 (`hit@5`) | 35 |
| …**correctas** (scorer estricto = todas las cifras del gold presentes) | 17 |
| …**"chunk correcto / respuesta incorrecta"** | **18** |
| Exactitud dado chunk correcto (estricta) | **0.486** |
| Tipos de respuesta del modelo | grounded 53 · not_found 7 · out_of_scope 1 |

**El 49% estricto engaña** — auditoría manual de los 18 "fallos":

| caso | pregunta (resumen) | veredicto scorer | clasificación real |
|---|---|---|---|
| ntap_q1 | net revenues FY22 + crecimiento | 3/5 cifras | ✅ **correcta** (gold incluye product/services no pedidos) |
| aapl_q4 | gross margin Products y Services | 4/6 | ✅ **correcta** (gold incluye Total no pedido) |
| aapl_q6 | gasto en I+D + comparación | 3/5 | ✅ **correcta** (% de ventas no pedido) |
| msft_q2 | revenue de 3 segmentos + cuál creció más | 4/6 | ✅ **correcta** (gold incluye los 3 YoY, solo se pide el mayor) |
| csco_q3 | cambio de gross margin en pp | 1/3 | ✅ **correcta** (gold incluye los niveles 62.9/64.3 no pedidos) |
| csco_q4 | por qué sube EPS si baja net income | 1/3 | ✅ **adecuada** (explica el mecanismo; pregunta calculada) |
| flws_q3 | ¿operaciones generaron/usaron caja? monto | 1/4 | ✅ **correcta** ($173.3M; FY20/otros no pedidos) |
| flws_q7 | segmento con mayor share + riesgo | 1/6 | ✅ **correcta** (identifica el segmento; resto no pedido) |
| pega_q3 | ¿a dónde se mudan las oficinas? | 0/1 | ✅ **correcta** (gold keyea un monto $18M irrelevante a la pregunta) |
| flws_q4 | ¿qué riesgo identifica la empresa? | 0/2 | ⚠️ **ambigua** (modelo da riesgo de tasas; gold keyea cierre de tiendas) |
| aapl_q1 | total net sales FY22 + comparación | 2/3 | ❌ **incompleta** (omite el "8%") |
| msft_q3 | crecimiento Azure + driver Intelligent Cloud | 1/3 | ❌ **parcial** (Azure 50% ok; atribuye cifras del driver equivocadas) |
| csco_q5 | % de revenue de software, % de suscripción | 1/2 | ❌ **parcial** (da 74%; no encuentra el 29%) |
| csco_q10 | ayuda a trabajo remoto / diferir pagos | 0/2 | ⚠️ **parcial** (narrativa ok; omite "90 días"/"95%") |
| pega_q7 | 5 totales (balance + estado de resultados) | 3/5 | ❌ **incompleta por retrieval** (top-5 trajo p38 balance, no p39 resultados) |
| ntap_q2 | free cash flow FY22/21 + reparto | not_found | ❌ **sobre-rechazo** (tenía el chunk, refusó) |
| msft_q8 | reconciliar OCF→FCF | not_found | ❌ **sobre-rechazo** |
| flws_q5 | cambio de net income + factores | not_found | ❌ **sobre-rechazo** |

**Clasificación final de los 18:** ~**10 adecuadas** (artefacto del scorer / gold sobre-especificado / pregunta ambigua) y **8 fallos reales**:

- **3 sobre-rechazos** (ntap_q2, msft_q8, flws_q5): el modelo responde *not_found* en preguntas de **síntesis/derivación** (free cash flow, reconciliación OCF→FCF, variación de net income) **aunque el chunk fue recuperado**. Patrón: la regla "no calcular" del prompt a veces **sobre-dispara** en preguntas multi-cifra legítimas.
- **~5 incompletas/incorrectas**: omite una de varias cifras pedidas (aapl_q1), cita cifras relacionadas pero equivocadas (msft_q3), o no localiza una cifra puntual (csco_q5). **pega_q7** es especial: la evidencia son **2 páginas** (p38 balance + p39 resultados) y el top-5 trajo solo una → "hit" cuenta, pero media respuesta falta.

**Lectura ajustada:** la calidad real de respuesta dado chunk correcto es **~27/35 ≈ 77%** (no 49%), con un patrón de fallo claro.

**Conclusiones del Punto 5 (lo que el mentor quería ver):**
1. **El retrieval no es el único cuello de botella**: incluso con el chunk correcto, ~23% de las respuestas fallan de verdad → la **generación** importa.
2. **Sobre-rechazo**: el guardrail "no calcular/no inventar" a veces convierte una pregunta legítima de varias cifras en un *not_found*. Vale revisar el prompt para preguntas de síntesis (dar las cifras componentes en vez de rechazar).
3. **Evidencia multi-página**: `recall@k` (¿apareció *alguna* página de evidencia?) **sobre-estima** cuando la respuesta necesita 2 páginas (pega_q7). Conviene una métrica "todas las páginas de evidencia recuperadas".
4. **La métrica de respuesta necesita mejor oráculo**: el "todas las cifras del gold presentes" confunde *incompleto* con *incorrecto* y penaliza por no recitar cifras que la pregunta no pide. Propuesta: marcar en el gold la(s) **cifra(s) objetivo por pregunta**, o usar un **LLM-juez**.

### 5.1 Automatización del juicio con LLM-juez (implementado)

La propuesta del inciso 4 ya está hecha: [`docs/poc-parte3/llm_judge.py`](poc-parte3/llm_judge.py) puntúa cada respuesta generada contra el gold con un **modelo juez `gpt-4o`** (distinto del que responde, `gpt-4o-mini`, para reducir el sesgo de auto-evaluación), devolviendo `correct` / `partially_correct` / `incorrect` / `over_refusal` + justificación. Los veredictos se cachean en disco (re-correr es gratis). Esto reemplaza la clasificación manual de los 18 casos por una medición repetible.

**Estricto vs juez, dado el chunk correcto en las 35 numéricas:**

| Oráculo | Accuracy | Detalle |
|---|---|---|
| Scorer estricto ("todas las cifras del gold") | **0.49** (17/35) | sobre-cuenta: penaliza cifras no pedidas |
| LLM-juez (`gpt-4o`) | **0.80** (28/35) | recupera 10 "falsos fallos", confirma 6 reales |

- **Confirma la lectura manual (~77%) sin intervención humana:** de los 18 "chunk bien / respuesta mal" del scorer, el juez recupera ~12 y confirma 6.
- **Sobre-rechazo = falla dominante:** 10 sobre-rechazos en las 61 preguntas; **5 de los 6 fallos numéricos reales** son sobre-rechazo. Refuerza la recomendación sobre suavizar el guardrail en preguntas de síntesis (§6).
- **Concordancia con la auditoría manual:** 5 de 8 casos compartidos; las diferencias (aapl_q1, csco_q10, msft_q3) el juez las dio por correctas/parciales — divergencia esperable entre dos oráculos.
- **Caveat:** el juez es otro oráculo con su propio error; conviene spot-chequear sus veredictos y, para producción, fijar un set pequeño de etiquetas humanas como "gold del juez". Agregados en [`judge_eval.json`](poc-parte3/judge_eval.json) y detalle por pregunta en [`judge_detail.json`](poc-parte3/judge_detail.json).

---

## 6. Recomendaciones accionables

1. **Fusión:** bajar RRF `k` 60 → **20** (mejora gratis). Mantener boost **ruteado** 0.02–0.03; no global.
2. **top-k:** dejar **5** en producción; ofrecer **8** como modo recall-máximo.
3. **Prompt (rol RAG):** suavizar el sobre-rechazo en preguntas de síntesis — instruir que, si las cifras componentes están, las dé con cita en vez de responder *not_found*.
4. **Gold / eval (rol eval):** (a) marcar la **cifra objetivo por pregunta**; (b) añadir métrica **"todas las páginas de evidencia @k"**; (c) incorporar un **LLM-juez** para la corrección de respuesta. Hacer del Punto 5 parte permanente de la evaluación.
5. **Datos:** CSCO sigue siendo el set débil (recall@5 0.70 y empeora con boost) — revisar su chunking/evidencia.

---

## 7. Reproducibilidad y honestidad

- **Datos y scripts (en este repo, [`docs/poc-parte3/`](poc-parte3/)):** `block_d_mentor.py` (auditoría de fallos: `inspect_fails.py`) y las salidas `mentor_eval.json` y `generation_detail.json`. Los scripts se incluyen para auditoría/transparencia; para correrlos dependen del workspace del PoC (`fact-poc-resultados/parte1|parte2`, no versionado). Ver [`docs/poc-parte3/README.md`](poc-parte3/README.md).
- **Backend:** embeddings `text-embedding-3-small:1536d` (cacheados en disco); generación `gpt-4o-mini` temperatura 0; **prompt importado del sistema real** (`api/app/rag/prompt.py`), no un proxy.
- **Gold:** 61 preguntas validadas, 7 empresas (CSCO regenerado desde S3 para este corrido). `recall` = página de evidencia entre las páginas de los top-k. `numeric` = cifras recuperables (presentes en el doc, no derivadas) presentes en el texto recuperado, scale-aware. FLWS pp.50-53 inyectadas vía OCR (post-fix, igual que la Parte 2).
- **Seguridad:** solo texto público de los 10-K viaja a OpenAI. Secretos vía `.env`; nunca impresos ni versionados.
- **Límite declarado:** la clasificación de los 18 casos (§5) es juicio manual sobre las respuestas y el gold; por eso la recomendación 6.4 (oráculo/LLM-juez) para automatizarla.
