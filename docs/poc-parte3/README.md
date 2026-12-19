# PoC Parte 3 — datos crudos y scripts

Material de respaldo del informe [`../FACT-PoC-Parte3-Feedback-Mentor-ES.md`](../FACT-PoC-Parte3-Feedback-Mentor-ES.md)
(respuesta al feedback del mentor sobre retrieval + generación, sobre las 61 preguntas del gold validado).

## Contenido

| Archivo | Qué es |
|---|---|
| `mentor_eval.json` | Resultados agregados: barrido RRF `k` × boost, métricas recall/precision/numeric @3/@5/@10, curva de recall, distribución del rango del primer chunk-evidencia, y el resumen de generación (matriz `retrieval_hit × answer_correct`). |
| `generation_detail.json` | Las 61 respuestas generadas (`gpt-4o-mini`) con su `answer_type`, conteo de cifras presentes y el flag `retrieval_hit@5`. Insumo de la auditoría del §5. |
| `block_d_mentor.py` | Script principal: construye chunks, embebe (cacheado), corre los barridos/métricas y genera+puntúa las respuestas. |
| `inspect_fails.py` | Vuelca los casos "chunk correcto / respuesta incorrecta" con sus cifras gold y la respuesta, para la clasificación manual del §5. |
| `llm_judge.py` | **LLM-juez** que automatiza esa clasificación manual: puntúa cada respuesta generada contra el gold (veredicto `correct`/`partially_correct`/`incorrect`/`over_refusal`) con un modelo juez (`gpt-4o`), con caché en disco. |
| `judge_eval.json` | Agregados del juez: distribución de veredictos, accuracy dado `retrieval_hit@5`, comparación estricto-vs-juez y lista de sobre-rechazos. |
| `judge_detail.json` | Veredicto + justificación del juez por cada una de las 61 preguntas. |

## Cómo se produjo

- **Embeddings:** `text-embedding-3-small` a 1536 dims.
- **Generación:** `gpt-4o-mini`, temperatura 0, con el **prompt de producción** importado de `api/app/rag/prompt.py` (no un proxy).
- **Juez:** `gpt-4o`, temperatura 0 (modelo distinto al que responde, para reducir el sesgo de auto-evaluación). Los resultados de esta carpeta son de ese juez. Como OpenAI apaga `gpt-4o` el 14/01/2027, `llm_judge.py` ahora usa `gpt-6-sol` y deja sus salidas en `out/`.
- **Gold:** 61 preguntas validadas, 7 empresas (NTAP·AAPL·MDRX·MSFT·CSCO·FLWS·PEGA).
- **Honestidad:** a OpenAI solo se envió texto de chunks de 10-K públicos. Ningún secreto (OpenAI/AWS) se imprimió ni se versionó; las claves viven solo en el `.env` local.

## Reproducibilidad (importante)

Estos scripts se incluyen **para auditoría y transparencia**, no como paquete ejecutable dentro de este repo. Para correrlos dependen del **workspace del PoC** (no versionado), que aporta:

- los módulos reutilizados `block_c`, `block_d`, `block_d_hybrid`, `block_d_boost`, `block_d_route`, `fact_lib` (en `fact-poc-resultados/parte1|parte2/scripts/`);
- los documentos extraídos y PDFs (`.../out/extracted/`, `.../data/pdfs/`);
- los `*_validated.json` del gold (`fact-poc-resultados/parte2/enrichment_draft/`);
- un `OPENAI_API_KEY` válido en el `.env` del repo.

Las rutas absolutas dentro de los scripts apuntan a ese workspace local del autor y habría que ajustarlas en otra máquina. Los dos JSON de salida sí son el resultado final, listos para leer.
