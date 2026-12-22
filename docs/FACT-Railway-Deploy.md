# FACT — Deploy en Railway (autodeploy de los servicios)

> **Estado:** guía de deploy. El repo es un **monorepo** con 4 servicios (`api`, `ui`, `auth`, `ingestion`), cada uno con su `Dockerfile`. Esta guía deja el autodeploy andando con un *service* de Railway por app.

## 0. Resumen

- **Build:** por **Dockerfile** (ya existen los 4). Config-as-code en `api/railway.json`, `ui/railway.json`, `auth/railway.json`.
- **Autodeploy:** cada push/merge a la rama elegida (recomendado `main`) redeploya.
- **Secrets:** se cargan en las **variables de entorno de Railway**, por servicio. **Nunca** en el repo (el `.env` real está en `.gitignore`; `.env.example` lista las claves).

## 1. Instalar la GitHub App de Railway — *lo hace el dueño del repo*

Instalar la app es un **grant de permisos** sobre la cuenta/repo; lo hace el owner (@ingrevelo), no se automatiza:

1. Entrar a `github.com/apps/railway-app` → **Install** (o **Configure** si ya está).
2. Elegir la cuenta → **Only select repositories** → `financial-advisor-chatbot` → **Save**.

> Dale acceso **solo a este repo**. La app queda con permiso de leer el código y gestionar deploys.

## 2. Crear el proyecto y un *service* por app

En Railway: **New Project → Deploy from GitHub repo →** `financial-advisor-chatbot`. Luego, por cada app, **Add Service → GitHub Repo** (el mismo repo) y en **Settings → Root Directory** poné la carpeta del servicio. Railway toma el `railway.json` de esa carpeta.

| Servicio | Root Directory | Tipo | Puerto | Healthcheck | Start command (del `railway.json`) |
|---|---|---|---|---|---|
| API (FastAPI) | `/api` | web | `$PORT` | `/health` | `uvicorn main:app --host 0.0.0.0 --port $PORT` |
| UI (Chainlit) | `/ui` | web | `$PORT` | — (TCP) | `chainlit run app.py --host 0.0.0.0 --port $PORT --headless` |
| Auth (FastAPI) | `/auth` | web | `$PORT` | `/health` | `uvicorn main:app --host 0.0.0.0 --port $PORT` |
| Ingestion | `/ingestion` | **job / one-off** | — | — | no es servicio web; se corre a demanda (extracción/indexado) |

> Si tu versión de Railway no autodetecta el `railway.json` de la subcarpeta, seteá los mismos valores (**Start Command** y **Healthcheck Path**) en **Settings** del servicio.

## 3. El detalle de `$PORT` (importante)

Los `Dockerfile` exponen puertos fijos (8000/8501/8001) para el `docker-compose` local. **Railway inyecta `$PORT`** y rutea el tráfico externo ahí: si el proceso no escucha en `$PORT`, el servicio queda inalcanzable y el healthcheck falla. Por eso el `startCommand` de cada `railway.json` bindea a `$PORT` (sobreescribe el `CMD` del Dockerfile **solo en Railway**; el compose local sigue igual).

## 4. Variables de entorno (por servicio)

Cargar en **Railway → Service → Variables**. 🔒 = secret (nunca al repo).

**API**
- 🔒 `DATABASE_URL` — **requerida**, la API no arranca sin ella (usá el Postgres de Railway, ver §6).
- `PIPELINE_MODE` — `mock` por ahora (sin OpenAI/DB reales); `real` cuando enchufemos el pipeline.
- 🔒 `OPENAI_API_KEY`, `OPENAI_EMBEDDING_MODEL`, `OPENAI_EMBEDDING_DIMENSIONS` (1536), `OPENAI_CHAT_MODEL` — requeridas en `real`.
- `TOP_K` (5), `RRF_K` (20), `TABLE_BOOST_ENABLED` (false), `MAX_QUESTION_CHARS`, `MAX_OUTPUT_TOKENS`, `REQUEST_TIMEOUT_S`, `HISTORY_TURNS`.
- `AUTH_REQUIRED` — `false` por defecto. Con `true`, `/chat` y `/sessions/{id}/cancel` exigen el token del servicio Auth; ponerlo en `true` si la UI tiene login.
- 🔒 `AUTH_JWT_SECRET` — **el mismo valor que en Auth**. Requerida si `AUTH_REQUIRED=true`: sin ella la API no arranca.
- 🔒 `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_S3_BUCKET`, `AWS_S3_PREFIX` — solo si este servicio lee de S3 (normalmente es `ingestion`).

**UI (Chainlit)**
- `API_URL` — **apuntar al servicio API de Railway**, no a `http://api:8000` (eso es solo dentro de Compose). Usá el dominio privado de Railway, p. ej. `http://${{api.RAILWAY_PRIVATE_DOMAIN}}:$PORT` (red privada) o la URL pública de la API.
- `API_PUBLIC_URL` — dirección **pública** de la API, la que abre el navegador para los PDF de la tabla de fuentes. Si falta, usa `API_URL`, que con el dominio privado no llega desde el navegador.
- `UI_MOCK` (`false`).
- 🔒 `CHAINLIT_AUTH_SECRET` — si se usa login.

**Auth**
- 🔒 `AUTH_JWT_SECRET` — generá con `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Copiá el mismo valor en la API.
- 🔒 `DATABASE_URL` — mismo Postgres (usa su propio esquema).
- `AUTH_ALLOW_REGISTRATION` (`true`/`false`).

> **Nota:** `DATABASE_URL` lleva la contraseña embebida → es secret. No pongas `@`/`:` en la contraseña de Postgres (rompe la URL).

## 5. Rama de autodeploy

Apuntar cada servicio a **`main`** (Settings → Deploy trigger): cada merge a `main` redeploya. Si el front quiere un entorno aislado, crear un **environment `staging`** en Railway apuntando a otra rama.

## 6. Base de datos y pgvector

- Railway: **Add → Database → PostgreSQL**. Tomá su `DATABASE_URL` (connection string) y pegalo en las variables de API y Auth.
- Para el RAG real hace falta la **extensión `pgvector`** (`CREATE EXTENSION IF NOT EXISTS vector;`). El Postgres de Railway puede necesitar habilitarla o usar una imagen con pgvector. Esto recién aplica con **ING-5 (#93)**; hoy `/chat` corre en `mock`, así que UI + API deployan sin DB real.

## 7. Checklist mínimo para ver la demo arriba

1. [ ] Owner instala la GitHub App (solo este repo). *(§1)*
2. [ ] Proyecto Railway con services `api` y `ui` (Root Directory `/api`, `/ui`). *(§2)*
3. [ ] Variables: `DATABASE_URL` y `PIPELINE_MODE=mock` en API; `API_URL` + `UI_MOCK=false` en UI. *(§4)*
4. [ ] Deploy trigger = `main`. *(§5)*
5. [ ] Abrir la URL pública del UI y probar el chat (mock).
6. [ ] (Luego) Auth + Postgres + pgvector cuando llegue el pipeline real (ING-5).
