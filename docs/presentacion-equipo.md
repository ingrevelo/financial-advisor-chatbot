# Financial Advisor Chatbot — Presentación de equipo

> **Un chatbot RAG que responde preguntas sobre empresas del NASDAQ a partir de sus
> reportes anuales (10-K), con respuestas citadas y verificables.**
>
> _Proyecto final · AnyoneAI · Briefing de equipo · 30 de noviembre de 2026_

> _Versión Markdown del deck del equipo. La fuente editable es la presentación en claude.ai;
> este archivo es la copia versionada en el repo. Las líneas 🗒️ son notas del orador._

---

## 1. El proyecto — Qué construimos y por qué

- **Objetivo:** responder preguntas en lenguaje natural sobre empresas del NASDAQ, fundamentadas en sus reportes anuales y citando la fuente.
- **Problema:** la información es pública pero está enterrada: 100+ páginas por 10-K y miles de documentos. Buscar o comparar es lento y propenso a error.
- **Valor:** respuestas en segundos, con **cita verificable**. No inventa: si no está en los documentos, lo dice.

> 🗒️ El diferenciador es el *grounding*: respuestas ancladas a documentos oficiales.

---

## 2. Arquitectura — Cómo funciona (patrón RAG)

**Ingesta · offline, una vez:**

```
S3 (PDFs) → Extracción → Chunking → Embeddings → Vector DB
```

**Inferencia · online, por pregunta:**

```
Usuario → UI → FastAPI → Retriever ↔ Vector DB → GPT → Respuesta
```

La base vectorial es el **puente**: se llena en la ingesta y se consulta en cada pregunta. Todo corre con `docker compose up`.

> 🗒️ La misma base vectorial conecta las dos fases.

---

## 3. Hallazgos del EDA — Lo que dicen los datos

| Métrica | Valor | Nota |
|---|---|---|
| PDFs en el corpus | **9.855** | ~30 GB en total |
| Escaneados | **0 / 75** | OCR no necesario |
| Vectores (corpus completo) | **~2,2 M** | no cabe en Pinecone free |
| Páginas por documento | **~126** | docs grandes → *chunking* |

Extracción limpia con **PyMuPDF** y OCR descartado. Pero el corpus completo es inmanejable para el plan gratuito.

> 🗒️ Muestra de 75 PDFs (aleatoria + exploratoria).

---

## 4. Alcance — Hay que acotar por rubro

Con el corpus completo no entra en Pinecone free. Acotando a **~40 empresas tech × 5 años** baja a ~44 K vectores: entra sobrado, se ingesta en minutos y da un demo más sólido.

- ✅ **Dentro (v1):** sector tecnológico · Q&A con citas · tendencias y comparaciones
- ⛔ **Fuera (v1):** tiempo real / precios · consejo de inversión · otros sectores · predicciones
- ✨ **Stretch:** métricas compuestas (ratios) · datos recientes de SEC EDGAR

> 🗒️ Limitar el alcance es lo que hace viable el proyecto.

---

## 5. Estado actual — Dónde estamos

**✅ Hecho**

- **Repositorio privado** con estructura completa
- **README + CONTRIBUTING** (flujo de Git, 7 roles)
- **Scaffolding** de api / ui / scripts / docs
- **EDA** sobre 75 documentos + scripts

**🟠 Pendiente**

- Definir **rubro y tamaño** del subconjunto
- Elegir **fuente de datos** y **base vectorial**
- Asignar **roles**
- Construir el **filtro por sector** e iniciar la ingesta

> 🗒️ La base está lista; faltan decisiones para arrancar la construcción.

---

## 6. Agenda de trabajo — Cómo trabajamos hoy

Cada integrante llega con **su propuesta** en tres frentes. Hoy las ponemos en común y las cerramos juntos.

1. **Producto** — qué construimos, **para quién** y qué problema resuelve: rubro, persona y preguntas que debe responder.
2. **Armar el Gantt** — línea de tiempo e hitos por fase, con **fechas reales** hasta el deadline.
3. **Dividir tareas** — quién toma cada **rol** y sus features. Acordamos responsables y arrancamos.

Las propuestas de las siguientes secciones son una **base para comparar**, no algo cerrado.

> 🗒️ Marco de la reunión: cada quien propone; decidimos juntos producto, Gantt y tareas.

---

## 7. Decisiones a tomar

| # | Decisión | Opciones | Propuesta |
|---|---|---|---|
| 1 | Rubro y tamaño | Todo tech / subconjunto curado | **~40 empresas tech × 5 años** |
| 2 | Fuente de datos | S3 AnyoneAI / SEC EDGAR / híbrido | **S3 ahora, EDGAR como mejora** |
| 3 | Persona | Analista / inversionista minorista | **Analista** |
| 4 | Base vectorial | Pinecone / ElasticSearch | **Pinecone free** |
| 5 | Evaluación del RAG | RAGAS formal / manual | **Manual + 20 preguntas** |
| 6 | Métricas compuestas | MVP / stretch | **Stretch** |

> 🗒️ Estas seis decisiones destraban el resto del proyecto.

---

## 8. Equipo — Reparto por roles (7)

| # | Rol | Responsable | Área |
|---|---|---|---|
| 1 | Lead / Integración & DevOps | **Manuel** ([@mfigueroa-dev](https://github.com/mfigueroa-dev)) | docker-compose, CI, revisión de PRs, contrato de interfaz |
| 2 | Ingesta — Extracción & EDA | **Todos** | descarga de S3, extracción · camino crítico |
| 3 | Ingesta — Limpieza & Chunking | **Juan Pablo** ([@JuanPabloS1610](https://github.com/JuanPabloS1610)) | limpieza y fragmentación · camino crítico |
| 4 | Indexado & Vector DB | **Albano** ([@Albanog](https://github.com/Albanog)) | embeddings, carga al vector store, retriever |
| 5 | Pipeline RAG & Prompting | **Franccesco** ([@Franccesco1907](https://github.com/Franccesco1907)) **y César** ([@ingrevelo](https://github.com/ingrevelo)) | retriever + GPT, diseño del prompt, citas |
| 6 | API (FastAPI) | **Leo** ([@leomerlo](https://github.com/leomerlo)) | endpoints, sesión, validación |
| 7 | UI & Demo | **Darío** ([@dariovillar1902](https://github.com/dariovillar1902)) | interfaz de chat, panel de fuentes, demo |

**Evaluación en base a métricas y documentación — Todos.** La ingesta es el camino crítico y arranca primero.

> 🗒️ Un rol = un área; cada rol produce varios features.

---

## 9. Armar el Gantt — Cronograma (propuesta base)

| Fase | Cronología | Responsable(s) |
|---|---|---|
| F0 · Planificación | Sem 1 | Todos |
| F1 · EDA 🔴 | Sem 1 | Todos |
| F2 · Ingesta | Sem 1–2 | Roles 2–4 |
| F3 · RAG + Evaluación | Sem 2 | Roles 5–6 |
| F4 · API + UI | Sem 2–3 | Roles 1·6·7 |
| F5 · Stretch + Demo | Sem 3 | Todos |

**Fechas tentativas (~3–4 semanas).** Las fases se solapan a propósito para no dejar a nadie ocioso.

> 🗒️ Gantt base para armar juntos: fijar el deadline real, mantener el solape entre fases. F1 (EDA) es de todos.

---

## 10. Próximos pasos — Semana 2

1. Cerrar producto, Gantt y división de tareas
2. Construir el filtro por sector e iniciar la ingesta

_Financial Advisor Chatbot · Proyecto final AnyoneAI_

> 🗒️ Cierre: dejar claras las decisiones y quién hace qué.
