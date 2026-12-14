# Proyecto Final — Financial Advisor Chatbot
## Sustento de Decisiones y Fundamento Teórico

> Documento compañero de `FinalProject-FinancialAdvisor-Context.md`.
> Propósito: darle al equipo la **teoría y los trade-offs** detrás de cada decisión que debemos tomar, para que la reunión de decisiones del Día 1 sea informada, no a ciegas.
> Creado: 2026-11-24 · César Revelo · Proyecto Final AnyoneAI

---

## 0. Cómo leer este documento

Cada decisión sigue la misma estructura: **qué decide → la teoría/términos que necesitas → las opciones → tabla de trade-offs → recomendación + qué dato falta todavía.** Los términos se definen la primera vez que aparecen.

Un sistema RAG tiene **dos mitades**, y casi cada decisión afecta a una o a ambas:

- **Ingesta (offline):** ocurre una vez. `PDF → texto → chunks → embeddings → base vectorial`. Dominada por **costo total, almacenamiento y tiempo de procesamiento**.
- **Inferencia (online):** ocurre en cada pregunta del usuario. `pregunta → embedding de la pregunta → recuperar los chunks más cercanos → armar un prompt con ellos → GPT responde`. Dominada por **latencia (tiempo de respuesta), calidad y costo por consulta**.

> **Términos base usados en todo el documento**
> - **Token:** la unidad con que los modelos cuentan texto. ≈ ¾ de una palabra en inglés (100 tokens ≈ 75 palabras). El cobro es por token.
> - **Embedding:** convertir un texto en una lista de números (un *vector*) que captura su **significado**. Dos textos con significado parecido quedan como vectores cercanos entre sí.
> - **Vector / dimensión:** el embedding es un vector de, p. ej., 1536 números. Cada número es una **dimensión**. Más dimensiones = más matiz, pero más memoria.
> - **Chunk:** un fragmento de documento (p. ej. ~500 tokens). Indexamos fragmentos, nunca documentos enteros.
> - **Retriever / Generator:** el *retriever* busca los fragmentos relevantes; el *generator* (GPT) redacta la respuesta con ellos.

---

## ⚠️ Correcciones al documento de ruta original (verificadas el 2026-11-24)

Tres supuestos de `FinalProject-FinancialAdvisor-Context.md` conviene actualizarlos antes de comprometernos con ellos:

1. **Embeddings:** la ruta propone `text-embedding-ada-002`. Hoy **`text-embedding-3-small`** es ~5× más barato ($0.02 vs ~$0.10 por 1M tokens) **y** de mayor calidad. Casi no hay razón para usar ada-002.
2. **Generador:** la ruta propone `gpt-3.5-turbo`. Hoy **`gpt-4o-mini`** ($0.15 / $0.60 por 1M tokens de entrada/salida, 128K de contexto) lo supera en calidad a precio similar o menor.
3. **Tamaño del corpus:** la ruta estima *"50K vectores → caben en el free tier de Pinecone"*, asumiendo ~5 chunks por documento. Eso es **muy optimista** para 10-Ks (reportes de 100+ páginas). El número real puede ser **10–30× mayor** y **desbordar el free tier**. Ver Decisión 1 y el Apéndice.

---

# PARTE A — Las cinco decisiones del equipo

## Decisión 1 — Base de datos vectorial: Pinecone vs ElasticSearch

**Qué decide.** Dónde guardamos cientos de miles de vectores y cómo encontramos, en cada pregunta, los ~5 más parecidos al vector de la pregunta — rápido.

**Por qué necesitamos una BD especializada.** Comparar el vector de la consulta contra *todos* los vectores guardados (*búsqueda exacta*, O(n)) es demasiado lento a escala. Una BD vectorial usa un **índice ANN** para hacerlo en milisegundos.

> - **ANN (Approximate Nearest Neighbors):** en vez de comparar contra todos los vectores, revisa solo un subconjunto prometedor. Sacrifica una pizca de exactitud a cambio de ser 100–1000× más rápido.
> - **HNSW** (el algoritmo más usado): construye un "grafo de navegación por capas" — como un mapa de carreteras con autopistas (saltos largos) y calles (saltos cortos). La búsqueda baja de autopistas a calles hasta el vecino correcto. Muy rápido y preciso; consume RAM.
> - **Métrica de similitud:** cómo se mide "cercanía". La más común es **similitud coseno** (el ángulo entre vectores; ignora la magnitud, conserva la dirección/significado). Debe ser **la misma** en ingesta y en consulta.

### Pinecone — gestionada (SaaS, nube)
- **A favor:** cero infraestructura. Creas un índice con una API key; ellos operan los servidores, el escalado y las copias. Ideal para un equipo que no quiere perder tiempo en DevOps.
- **Límites del free "Starter" (verificado 2026-11-24):** ~**2 GB de almacenamiento**, ~1M lecturas/mes, ~2M escrituras/mes, **1 proyecto**, hasta **5 índices serverless** en `us-east-1` (AWS). El viejo dato de *"100,000 vectores"* **no** está en sus páginas oficiales; el límite real es el de **almacenamiento (2 GB)**.

### ElasticSearch — auto-hospedado (lo corres tú, p. ej. en Docker)
- **A favor:** control total, sin límites de plan, datos en tu propia máquina/servidor, y además hace **búsqueda léxica (BM25)** — coincidencia de palabras exactas — que combinada con la vectorial da **búsqueda híbrida** (útil cuando el usuario pide un ticker exacto como "AAPL" o una cifra literal). Desde la v8 tiene vectores densos con HNSW nativo.
- **En contra:** tú administras el contenedor, la RAM (ES es pesado, pide varios GB), los índices y las copias. Más fricción operativa y un `docker compose` más pesado para el demo.

> **BM25 (búsqueda léxica):** algoritmo clásico que puntúa documentos por **coincidencia de palabras** (frecuencia del término, rareza del término, longitud del documento). No entiende significado, pero es imbatible para nombres propios, códigos y cifras exactas — justo donde a veces falla la búsqueda puramente semántica.

### La cuenta de almacenamiento que debe guiar esta decisión
- Un vector de `text-embedding-3-small` = **1536 dims × 4 bytes ≈ 6 KB** (sin metadatos).
- 2 GB / 6 KB ≈ **~300,000 vectores** como techo cómodo del free tier.
- A **5 chunks/doc** → 50K vectores (~0.3 GB) → **cabe holgado**.
- Un 10-K de 100 páginas ≈ 60–65K tokens ≈ **~130 chunks** a 500 tokens. Incluso a **50 chunks/doc** promedio → **500K vectores ≈ 3 GB → NO cabe** en el free tier.
- **Palanca de rescate:** `text-embedding-3-small` permite **recortar dimensiones** (parámetro `dimensions`, p. ej. a 512) gracias a *Matryoshka Representation Learning* — el modelo se entrena para que los primeros números del vector ya concentren lo esencial, así puedes truncar perdiendo poca calidad. A 512 dims cada vector baja a ~2 KB → **~1M vectores en 2 GB**.

### Nota sobre Haystack (afecta esta decisión)
El stack usa **Haystack** como capa de abstracción: nuestro código habla con un `DocumentStore` y Haystack maneja el backend (Pinecone *o* ElasticSearch *u* otros). Por eso **la elección del backend no amarra** — podemos empezar con uno y migrar con poco cambio de código.
**Pero:** el documento de ruta usa nombres de **Haystack 1.x** (`PreProcessor`, `EmbeddingRetriever`, `PromptNode`). La línea vigente es **Haystack 2.x** (~2.28), una reescritura con otra API (`DocumentSplitter`, `DocumentCleaner`, embedders, `OpenAIGenerator`, pipelines por conexiones). **Sigan tutoriales de 2.x** o perderemos horas con ejemplos que ya no compilan. (Ver Decisión 8.)

| Criterio | Pinecone | ElasticSearch |
|---|---|---|
| Esfuerzo de setup | Muy bajo | Medio-alto |
| Costo de infra | Free (tope 2 GB) | Gratis el SW, consume tu RAM |
| Techo de datos | ~300K vectores (~1M con dims=512) | Tu disco |
| Búsqueda híbrida (léxica+vectorial) | No nativa | Sí |
| Demo `docker compose` | Más ligero (servicio externo) | Más pesado (+1 contenedor grande) |

**Recomendación:** Pinecone **si** el EDA (Milestone 2) confirma que el corpus cabe en ~300K chunks (o si usamos dimensiones reducidas); ElasticSearch si queremos control total, búsqueda híbrida, o si el corpus es grande. **Esta decisión debe esperar el dato real de tamaño del Milestone 2 — no decidir a ciegas.**

> **Resultado (2026-12-09): Postgres + pgvector.** No se eligió ninguna de las dos opciones anteriores. El vector store es el servicio `db` de `docker-compose.yml` (imagen `pgvector/pgvector`, datos en un volumen con nombre):
> - Es el mismo Postgres al que la API ya se conecta mediante `DATABASE_URL`, por lo que el stack no necesita otro servicio ni una cuenta externa.
> - Corre en local, así que `docker compose up` funciona en un clon nuevo sin ninguna clave.
> - Los filtros por metadata (`company`, `year`) son SQL simple.
>
> La comparación anterior se conserva como registro del análisis original.

---

## Decisión 2 — Interfaz de usuario: Chainlit vs Streamlit vs demo de Azure

**Qué decide.** El front end tipo ChatGPT: caja de texto, historial de conversación, respuestas en streaming (texto que aparece palabra por palabra) y un panel de "fuentes" (empresa, año, página).

> - La UI es el *cliente* y habla con nuestro *servidor* (FastAPI).
> - **Streaming** (texto que aparece token a token) mejora la velocidad percibida; usa **WebSocket** o **SSE** (canales que mantienen la conexión abierta para enviar datos a medida que se generan, en vez de esperar la respuesta completa).
> - **Estado de sesión:** recordar el historial de cada usuario por separado.

### Chainlit — hecho específicamente para apps de chat con LLM
- **A favor:** la UI de chat, el streaming, los "pasos" intermedios y el panel de fuentes (`cl.Element`) vienen **de fábrica** con muy poco código. Es asíncrono (encaja con llamadas lentas a APIs). Se ve profesional sin esfuerzo de frontend.
- **En contra:** menos flexible para pantallas que no sean chat (dashboards, tablas); ecosistema más pequeño que Streamlit.

### Streamlit — framework general para data apps
- **A favor:** el equipo ya lo conoce (Sprint 4), ecosistema enorme, y desde 1.24 tiene `st.chat_message` / `st.chat_input` para chats decentes.
- **En contra — teoría importante:** su modelo de ejecución es **"re-run completo"** — Streamlit **vuelve a ejecutar todo el script de arriba a abajo en cada interacción**. Para mantener el historial hay que guardarlo a mano en `st.session_state`, y el streaming token-a-token es más incómodo que en Chainlit. Para un chat, remas contra el framework.

### Demo Azure Search OpenAI — UI en React, para copiar
- **A favor:** la más pulida visualmente.
- **En contra:** es React (otro stack para el equipo), pensada para infraestructura de Azure; adaptarla a nuestro backend puede costar más que escribir una desde cero. Solo vale la pena si alguien domina React.

**Recomendación:** **Chainlit**, salvo que el equipo valore mucho reusar lo sabido de Streamlit. Para "chatbot tipo ChatGPT con panel de fuentes", Chainlit entrega más con menos.

---

## Decisión 3 — Estrategia de chunking (fragmentación)

Probablemente la decisión con **mayor impacto en la calidad** de las respuestas, y es teoría central de RAG.

**¿Por qué fragmentar y no indexar el documento entero?**
1. **Límite del modelo de embeddings:** procesa un máximo de tokens por llamada.
2. **Dilución semántica:** meter 100 páginas en **un** vector hace que el embedding sea un "promedio" de todo y pierda el detalle. Un vector debe representar **una idea**, no un libro.
3. **Precisión del retriever:** darle a GPT un fragmento enfocado de 500 tokens es mucho mejor que darle 100 páginas con 99% de ruido (además, el prompt tiene una **ventana de contexto** limitada y cuesta por token).

> - **Trade-off central (precisión vs recall):** chunks **pequeños** = recuperación muy **precisa** (traes justo lo relevante) pero **fragmentada** (una idea puede quedar cortada a la mitad). Chunks **grandes** = más **contexto completo** pero más **ruido** y embeddings menos nítidos.
> - **Overlap (solapamiento):** chunks vecinos **comparten** las últimas ~50 fichas del anterior, así una frase que cae en el borde no se pierde — aparece completa en al menos un chunk.

**Estrategias, de más simple a más sofisticada:**
- **Tamaño fijo (tokens/caracteres) con overlap:** "cada 500 tokens, 50 de solape". Simple, predecible, buen punto de partida. Ignora la estructura (puede cortar una tabla).
- **Por frase / por párrafo:** respeta límites naturales del texto; chunks de tamaño irregular.
- **Por página:** fácil con PDFs, y el número de página es metadato útil para citar — **pero** los 10-K tienen **tablas financieras** que se parten entre páginas, y romperlas destruye su sentido.
- **Recursiva (recursive character splitting):** corta por los separadores más "limpios" primero (saltos de sección → párrafos → frases → palabras) hasta lograr el tamaño objetivo. Buen equilibrio y es el estándar de facto.
- **Semántica / estructural:** corta donde cambia el tema (por similitud entre frases) o por la estructura del documento (secciones de un 10-K: *MD&A*, *Risk Factors*, *Financial Statements*). Lo mejor para documentos estructurados como los 10-K, pero más complejo.

**Metadatos (no es opcional):** cada chunk debe guardar `{company, ticker, year, page, source_file}`. Sirven para (a) **citar** la fuente en la respuesta, y (b) **filtrar** la búsqueda ("solo documentos de Apple de 2022") antes del paso vectorial — lo que mejora mucho la precisión.

> **Específico de 10-Ks:** largos, estructurados, llenos de tablas numéricas. Un corte ingenuo por tamaño fijo puede separar un número de su encabezado de columna ("Revenue") y volverlo inútil. Vale la pena probar chunking **estructural/recursivo** y evaluar.

**Cómo decidirlo bien:** **midiendo**, no por opinión. Armar ~20 preguntas reales con respuesta conocida, probar 2–3 estrategias (p. ej. 300/50, 500/50, 800/100 tokens) y ver cuál recupera los chunks correctos más veces. Se hace en el **Milestone 3/4**.

---

## Decisión 4 — Reparto de roles del equipo

Aquí la "teoría" es de arquitectura de software + gestión de proyecto: cómo partir el trabajo para avanzar **en paralelo** sin bloquearse.

**Dos formas clásicas de partir un RAG:**
- **Por fase del pipeline:** (1) Ingesta [S3 → extracción → chunking → indexado], (2) Pipeline RAG [retriever + prompt + GPT], (3) API [FastAPI], (4) UI [Chainlit], (5) Infra [Docker Compose + orquestación].
- **Por capa horizontal:** datos / retrieval / generación / servicio / presentación.

**La clave es el *contrato de interfaz*.** Si acordamos temprano **cómo se hablan** los componentes (p. ej. "`/chat` recibe `{question, session_id}` y devuelve `{answer, sources[]}`"; "el DocumentStore tiene chunks con tal esquema de metadatos"), cada quien puede desarrollar **contra ese contrato** sin esperar a los demás (usando *mocks* — respuestas falsas temporales — mientras tanto).

> **Camino crítico:** la cadena de tareas que **no** se pueden paralelizar porque cada una depende de la anterior. Aquí es: EDA → extracción → chunking → **indexado** → retriever. Nada del RAG real funciona hasta tener datos indexados — por eso **la ingesta debe arrancar primero**, y los demás trabajan contra datos de muestra o mocks en paralelo.

**Flujo de trabajo en Git (evita el caos de equipo):** `main` (siempre estable) + ramas por feature + Pull Requests con revisión. Nadie empuja directo a `main`. Sync diario corto de 15 min. Esto está en el registro de riesgos de la ruta por algo: los conflictos de merge son el problema #1 de los proyectos grupales.

**Sugerencia de reparto (4 personas):** 1 Ingesta+Indexado · 1 Pipeline RAG+prompting · 1 API (FastAPI)+Docker · 1 UI (Chainlit)+tests+demo. La persona de ingesta es la del camino crítico y debe empezar ya.

---

## Decisión 5 — API key de OpenAI: seguridad + costos

Dos sub-temas: **manejar el secreto** y **controlar el gasto**.

### Manejo del secreto
> **API key:** una contraseña que identifica tu cuenta ante OpenAI. Quien la tenga **gasta tu dinero.**
- **Nunca** en el código ni en Git. Una key filtrada a un repo (aun privado) la rastrean bots y la explotan en minutos.
- Vive en un archivo **`.env`** (variables de entorno locales), que está en `.gitignore`. Al repo solo sube **`.env.example`** (nombres de variables, valores vacíos).
- > **Variable de entorno:** un valor que vive en el sistema/contenedor, fuera del código; el programa lo lee en tiempo de ejecución. Separa *configuración* de *código*.
- Compártanla en el equipo por un canal seguro (gestor de contraseñas), **nunca** por chat ni commit.
- En el dashboard de OpenAI: pongan un **límite de gasto** (hard limit) para que un bug en un bucle no genere una factura sorpresa.

### Costo (dos fuentes, verificadas 2026-11-24)
> **Dos esquemas de precio distintos:** los modelos de **embeddings** cobran solo por tokens de **entrada** (devuelven vectores, no texto). Los modelos **generativos** cobran por tokens de **entrada Y de salida**, a tarifas distintas.

- **Fase de ingesta (una vez) — embeddings:**
  - `text-embedding-3-small`: **$0.02 / 1M tokens** (vs ~$0.10 de ada-002).
  - Ejemplo: 500K chunks × ~300 tokens = 150M tokens → **~$3** con 3-small (sería ~$15 con ada-002). Barato incluso con corpus grande. → razón de peso para usar 3-small.
- **Fase de inferencia (por consulta) — generación:**
  - `gpt-4o-mini`: **$0.15 / 1M entrada**, **$0.60 / 1M salida**.
  - Ejemplo por pregunta: ~2,500 tokens de entrada (system + pregunta + 5 chunks) + ~300 de salida ≈ **$0.0006** → **~1,600 preguntas por dólar**. El gasto de desarrollo es mínimo.

> **Límites de tasa — RPM / TPM** = *requests per minute* / *tokens per minute*. OpenAI limita cuántas llamadas/tokens por minuto admite tu cuenta. En la ingesta masiva (miles de chunks) **los vas a topar**, así que hay que indexar **por lotes** con reintentos y pausas (backoff). Esto afecta el tiempo de ingesta.

---

# PARTE B — Decisiones técnicas acopladas (decídanlas a propósito, no por inercia)

No están en las "cinco", pero son decisiones reales que conviene tomar con criterio.

### Decisión 6 — Modelo de embeddings: `ada-002` vs `text-embedding-3-small` vs `-3-large`
- `3-small` (1536 dims): mejor y ~5× más barato que ada-002, y permite **recortar dimensiones** (menos almacenamiento). **Elección por defecto.**
- `3-large` (3072 dims): algo más de calidad, más caro, el doble de almacenamiento. Solo si el EDA muestra que `small` recupera mal.
- **Regla de oro:** el **mismo** modelo y las **mismas** dimensiones deben usarse en ingesta y en consulta; cambiar de modelo implica **reindexar todo**.

### Decisión 7 — Modelo generador: `gpt-3.5-turbo` vs `gpt-4o-mini` vs `gpt-4o`
- `gpt-4o-mini`: excelente calidad/precio, 128K de contexto → **el caballo de batalla** para desarrollo y demo. *Nota:* una guía de 2026 menciona un posible retiro de la familia 4o hacia ene-2027 — lejos de la fecha de entrega, pero **confirmar en la página oficial de deprecations** antes de cerrar.
- `gpt-4o` (el grande): para el demo final si queremos máxima calidad y el presupuesto lo permite.
- **Patrón recomendado:** desarrollar y testear con el *mini*; subir al grande solo para la demo.

### Decisión 8 — Framework y versión: Haystack 2.x (vs LangChain)
- Usar **Haystack 2.x** (no 1.x): seguir la documentación oficial de Deepset, no tutoriales viejos. Los nombres de componentes difieren del documento de ruta.
- **Haystack vs LangChain:** Haystack está más orientado a *pipelines* de búsqueda/RAG en producción (más ordenado); LangChain es más amplio y con más ejemplos, pero más cambiante. La ruta ya eligió Haystack; mantenerlo evita dispersión. Decidirlo **conscientemente** como equipo.

---

# Matriz de decisiones (para la reunión del Día 1)

| # | Decisión | Recomendación | Dato que falta / condición |
|---|---|---|---|
| 1 | Vector store | **Decidido: Postgres + pgvector** (originalmente Pinecone, o ES si el corpus es grande) | — |
| 2 | UI | Chainlit | — |
| 3 | Chunking | Recursivo/estructural, evaluar 2–3 tamaños | Medir con 20 preguntas reales |
| 4 | Roles | Por fase; ingesta arranca primero | Nº de integrantes |
| 5 | API key / costo | `.env` + límite de gasto; costo real bajo | Quién provee la key |
| 6 | Embeddings | `text-embedding-3-small` (no ada-002) | — |
| 7 | Generador | `gpt-4o-mini` dev, `gpt-4o` demo | Verificar deprecations |
| 8 | Framework | Haystack **2.x** | Confirmar vs LangChain |

**El dato que destraba casi todo es el Milestone 2 (EDA):** tamaño real del corpus, % de PDFs escaneados y chunks estimados. De ahí salen las respuestas firmes a las decisiones 1, 3 y 6.

---

# Apéndice — Cálculos de tamaño y costo

**Almacenamiento de vectores**
- 1 vector `3-small` = 1536 dims × 4 bytes ≈ **6 KB** (sin metadatos).
- Free tier de 2 GB ≈ **~300K vectores** holgados.
- A `dimensions=512` → ~2 KB/vector → **~1M vectores en 2 GB**.
- Escenarios de nº de chunks (10K docs): 5/doc = 50K vec (~0.3 GB) · 50/doc = 500K vec (~3 GB) · 130/doc = 1.3M vec (~8 GB).

**Embeddings (ingesta, una vez), `3-small` @ $0.02/1M tokens, ~300 tok/chunk**
- 50K chunks → 15M tok → **~$0.30**
- 500K chunks → 150M tok → **~$3**
- 1.3M chunks → ~400M tok → **~$8**

**Generación (inferencia), `gpt-4o-mini` @ $0.15/1M entrada, $0.60/1M salida**
- Por consulta ≈ 2,500 entrada + 300 salida ≈ **$0.0006** → **~1,600 consultas/$**

---

# Fuentes (verificadas 2026-11-24)
- Precios de la API de OpenAI — https://openai.com/api/pricing/
- Precio de text-embedding-3-small (economize) — https://www.economize.cloud/resources/open-ai/pricing/text-embedding-3-small/
- Precios de Pinecone — https://www.pinecone.io/pricing/
- Cuotas y costos de Pinecone — https://docs.pinecone.io/guides/manage-cost
- Docs de Haystack 2.x (Deepset) — https://docs.haystack.deepset.ai/
- Pipeline RAG con Haystack 2.0 — https://blog.gopenai.com/creating-a-simple-rag-pipeline-using-haystack-2-0-c84c7c660569
