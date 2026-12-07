# FACT — Propuesta de contrato del API

> **Estado:** borrador para conversar con el equipo (documento de trabajo, aún no es decisión final). Compartido en el repo: `docs/FACT-API-Contract-Proposal.md`.
> **Autor:** ingrevelo · **Fecha:** 2026-12-04
> Componente: `API — FastAPI, /chat` · en el deck figura como **"Contract defined"**.

---

## 0. Para qué sirve este documento

El contrato es la **frontera estable** entre la UI (Chainlit) y el backend (FastAPI), y entre el equipo de API y el de pipeline RAG. Si lo cerramos primero, todos pueden trabajar en paralelo sin bloquearse, y el *demo mode* actual se reemplaza por el pipeline real **sin tocar la UI**.

Esta propuesta toma lo que ya está en el deck —

```http
POST /chat
in:  { question, session_id }
out: { answer, sources[] }
```

— y lo deja listo para producción: tipos exactos, errores, versionado, streaming, salud del servicio y la regla anti-alucinación. Todo lo marcado como **(abierto)** es decisión para la reunión, no algo ya resuelto.

---

## 1. Principios de diseño (la base para discutir)

1. **El contrato vive en el código.** Lo definimos con modelos **Pydantic** y dejamos que FastAPI genere el **OpenAPI/Swagger** automáticamente. Así la documentación nunca miente respecto a la implementación (la doc escrita a mano siempre termina desfasada).
2. **Aditivo por defecto.** Agregar un campo opcional a la respuesta no rompe a nadie; renombrar o quitar uno, sí. Todo cambio rompedor va a una versión nueva.
3. **Versión en la URL desde el día uno:** `POST /v1/chat`. Es visible en cualquier log y evita dolor cuando evolucionemos.
4. **La respuesta siempre cita o se abstiene.** El contrato debe hacer imposible "responder sin fuentes y sonar seguro". Es el corazón de la propuesta de valor de FACT.

---

## 2. Endpoints propuestos

| Método | Ruta | Para qué | Prioridad |
|---|---|---|---|
| `POST` | `/v1/chat` | La pregunta → respuesta con fuentes. El endpoint principal. | **Core** |
| `GET` | `/v1/health` | Liveness/readiness: ¿está vivo el API y sus dependencias (vector store, LLM)? Lo usa el `healthcheck` de Docker Compose. | **Core** |
| `GET` | `/v1/companies` | Lista de empresas en scope (48) para poblar las *example cards* y un futuro filtro. | Nice-to-have |

---

## 3. Request — `POST /v1/chat`

```jsonc
{
  "question": "What were NetApp's net revenues in fiscal 2022, and how much did they grow?",
  "session_id": "b1f2...",        // opcional; si falta, el server crea uno y lo devuelve
  "top_k": 5,                      // opcional; override del valor por defecto del server
  "filters": {                    // opcional; acota la búsqueda (todo futuro, puede ir vacío en v1)
    "ticker": "NTAP",
    "year": 2022
  }
}
```

- **`question`** — obligatorio. Validar longitud mínima/máxima (p. ej. 3–2000 caracteres) para rechazar vacíos y abusos.
- **`session_id`** — opcional. **(abierto, importante):** ¿implica memoria multi-turno (el bot recuerda lo anterior) o es solo para agrupar logs/trazas? Las dos opciones son válidas; cambian el pipeline. Propuesta: en v1 es solo correlación de logs; memoria conversacional queda para v2.
- **`top_k`** — opcional. Deja a quien prueba ajustar cuántos chunks se recuperan sin tocar el server. Default server-side: 5.
- **`filters`** — opcional. Útil porque ya tenemos *ticker/year/company* por documento. En v1 puede ignorarse; dejar el campo definido ahora evita un cambio rompedor después.

---

## 4. Response — `200 OK`

```jsonc
{
  "answer": "Net revenues were $6,318 million in fiscal 2022, up about 10% from $5,744 million in fiscal 2021...",
  "answer_type": "grounded",      // grounded | not_found | out_of_scope
  "sources": [
    {
      "company": "NetApp, Inc.",
      "ticker": "NTAP",
      "year": 2022,
      "page": 35,
      "file": "NASDAQ_NTAP_2022.pdf",
      "snippet": "Net revenues ... $6,318 ...",   // opcional: el texto citado
      "score": 0.82                                // opcional: relevancia del retriever
    },
    { "company": "NetApp, Inc.", "ticker": "NTAP", "year": 2022, "page": 55, "file": "NASDAQ_NTAP_2022.pdf" }
  ],
  "session_id": "b1f2...",        // eco del recibido, o el nuevo que creó el server
  "answer_id": "ans_9k3...",      // id único de esta respuesta (para feedback y eval)
  "meta": {                        // opcional, útil para demo y observabilidad
    "demo": true,                  // true mientras corre en demo mode → la UI muestra el badge "Demo answer"
    "model": "gpt-4o-mini",
    "retrieved": 5,
    "latency_ms": 1840
  }
}
```

El bloque `sources[]` mapea **exactamente** el panel "Sources (2)" del deck (company / year / page / file) y le agrega `snippet` y `score` como opcionales.

**Decisiones clave de este esquema:**

- **`answer_type`** es la pieza anti-alucinación:
  - `grounded` → respuesta con fuentes reales.
  - `not_found` → el retriever no encontró nada relevante; `answer` dice "no encontré esto en los reportes" y `sources` va vacío. **Nunca** inventar una cifra.
  - `out_of_scope` → la pregunta pide recomendación de compra/venta, precio en tiempo real o predicción; se rechaza con un mensaje estándar. (Coincide con "Out of scope for version 1" del deck.)
- **`answer_id`** nos permite enganchar *feedback* del usuario (👍/👎) y enlazar cada respuesta con las 61 preguntas de evaluación.
- **`meta.demo`** deja que la UI muestre el aviso "Demo answer" **desde el contrato**, sin lógica duplicada en el front.

---

## 5. Síncrono vs. streaming *(abierto)*

Chainlit luce mucho mejor con respuesta **token a token**. El contrato soporta ambos sin romperse:

- **v1 (simple):** JSON completo como el de arriba. Fácil de testear y de mockear en demo mode.
- **Streaming (opción):** mismo endpoint con `Accept: text/event-stream`. Se emiten eventos `token` con el texto parcial y un evento final `done` que trae `sources[]`, `answer_id` y `meta`.

**Propuesta:** arrancar síncrono (demo + eval son más fáciles) y añadir streaming como mejora aditiva. A discutir según cómo quede la demo.

---

## 6. Errores — modelo estándar

Cuerpo único para todos los errores, para que la UI los maneje de forma uniforme:

```jsonc
{
  "error": {
    "code": "no_relevant_sources",
    "message": "I couldn't find this information in the annual reports.",
    "detail": null
  }
}
```

| HTTP | `code` | Cuándo |
|---|---|---|
| `422` | `validation_error` | Falta `question` o viola las reglas (lo genera FastAPI/Pydantic solo). |
| `400` | `bad_request` | Payload mal formado. |
| `404` | `session_not_found` | Solo si decidimos que `session_id` deba existir previamente (probablemente no en v1). |
| `503` | `dependency_unavailable` | El vector store o el LLM no responden. |
| `500` | `internal_error` | Fallo inesperado; nunca filtrar el stack al cliente. |

> Nota: `not_found` y `out_of_scope` **no** son errores HTTP — son respuestas `200 OK` con su `answer_type`, porque el sistema funcionó correctamente; simplemente no hay una cifra que citar.

---

## 7. `GET /v1/health`

```jsonc
// 200 OK si todo bien; 503 si alguna dependencia crítica falla
{
  "status": "ok",                 // ok | degraded | down
  "checks": {
    "vector_store": "ok",
    "llm": "ok"
  }
}
```

Lo consume el `healthcheck:` del servicio en `docker-compose.yml`, para que Compose no marque el API como listo antes de tiempo.

---

## 8. Modelos Pydantic (el contrato "en el código")

> Esto es lo que, pegado en FastAPI, genera el OpenAPI automáticamente. Comentarios en inglés (convención del repo).

```python
# api/schemas.py  —  FACT API contract (v1). Comments in English by repo convention.
from enum import Enum
from pydantic import BaseModel, Field


class AnswerType(str, Enum):
    """How the system answered — the anti-hallucination guarantee lives here."""
    GROUNDED = "grounded"        # answer backed by real sources
    NOT_FOUND = "not_found"      # retrieval found nothing relevant; no figures invented
    OUT_OF_SCOPE = "out_of_scope"  # investment advice / live price / prediction → refused


class ChatFilters(BaseModel):
    """Optional retrieval filters. Ignored in v1 but defined now to stay additive."""
    ticker: str | None = None
    company: str | None = None
    year: int | None = None


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=2000)
    session_id: str | None = None          # created by the server if absent
    top_k: int | None = Field(default=None, ge=1, le=20)
    filters: ChatFilters | None = None


class Source(BaseModel):
    """One citation. Mirrors the deck's Sources panel: company / year / page / file."""
    company: str
    ticker: str
    year: int
    page: int
    file: str
    snippet: str | None = None             # optional cited text
    score: float | None = None             # optional retriever relevance


class ResponseMeta(BaseModel):
    demo: bool = False                      # true while running in demo mode
    model: str | None = None
    retrieved: int | None = None
    latency_ms: int | None = None


class ChatResponse(BaseModel):
    answer: str
    answer_type: AnswerType
    sources: list[Source] = []             # empty when answer_type != GROUNDED
    session_id: str
    answer_id: str
    meta: ResponseMeta | None = None


class ErrorBody(BaseModel):
    code: str
    message: str
    detail: str | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody
```

---

## 9. Versionado y evolución

- **Aditivo** (no rompe, no sube versión): agregar un campo **opcional** a la respuesta, un nuevo `answer_type`, un nuevo endpoint.
- **Rompedor** (sube a `/v2/`): renombrar/quitar un campo, cambiar un tipo, volver obligatorio algo que era opcional, cambiar el significado de un campo.
- Regla práctica: **la UI nunca debería romperse por un cambio interno del pipeline.** Si un cambio obliga a tocar la UI, es rompedor.

---

## 10. Checklist de decisiones para la reunión

- [ ] **`session_id`:** ¿memoria conversacional en v1, o solo correlación de logs? (Propuesta: solo logs en v1.)
- [ ] **Streaming:** ¿arrancamos síncrono y lo añadimos después? (Propuesta: sí.)
- [ ] **Esquema de `Source`:** ¿incluimos `snippet` y `score` desde v1, o solo los 4 campos del deck?
- [ ] **`filters`:** ¿los exponemos ya aunque el pipeline aún no los use?
- [ ] **Comportamiento `not_found`:** confirmar que es `200 OK` + `sources: []`, nunca una cifra inventada.
- [ ] **`out_of_scope`:** acordar el mensaje estándar de rechazo (recomendaciones/precios/predicciones).
- [ ] **`/v1/companies`:** ¿lo necesitamos para las example cards o las dejamos hardcodeadas en la UI por ahora?
- [ ] **Auth / rate-limit:** ¿el prototipo va sin auth? ¿Algún límite básico por sesión?

---

## 11. Ejemplo completo (caso NetApp del deck)

**Request**
```json
{ "question": "What were NetApp's net revenues in fiscal 2022, and how much did they grow compared to fiscal 2021?" }
```

**Response `200 OK`**
```json
{
  "answer": "Net revenues were $6,318 million in fiscal 2022, up about 10% from $5,744 million in fiscal 2021. Product revenues were $3,284 million and services revenues $3,034 million. Fiscal 2022 ended on April 29, 2022.",
  "answer_type": "grounded",
  "sources": [
    { "company": "NetApp, Inc.", "ticker": "NTAP", "year": 2022, "page": 35, "file": "NASDAQ_NTAP_2022.pdf" },
    { "company": "NetApp, Inc.", "ticker": "NTAP", "year": 2022, "page": 55, "file": "NASDAQ_NTAP_2022.pdf" }
  ],
  "session_id": "b1f2c3d4",
  "answer_id": "ans_9k3m7",
  "meta": { "demo": true, "model": "gpt-4o-mini", "retrieved": 5, "latency_ms": 1840 }
}
```

Esta respuesta reproduce exactamente lo que muestra la slide 10 del deck, ahora con el contrato completo detrás.
