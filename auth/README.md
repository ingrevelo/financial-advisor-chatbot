# Auth service and conversation history

The UI uses this service for account registration and login. Chainlit stores
each user's conversations in Postgres. The compose overlay keeps these services
in a separate file while the team integrates the full stack.

## What it does

- `auth/` is a small FastAPI service with accounts: `POST /register`, `POST /login`,
  `GET /me`, `GET /health`. Passwords are hashed with argon2id. A login returns a
  signed token (HS256) that expires after `AUTH_TOKEN_MINUTES` (60 by default).
- The UI sends the login token to the API as `Authorization: Bearer` on every
  question, and the API checks its signature and expiry with the same
  `AUTH_JWT_SECRET` (see `docs/api.md`, "Sessions"). The UI keeps the token in memory,
  by username, and not in the Chainlit user: Chainlit saves a user's metadata in
  Postgres and in its cookie.
- The fifth login attempt on a username that fails locks it for 15 minutes
  (`AUTH_MAX_FAILED_LOGINS`, `AUTH_LOCKOUT_MINUTES`). Attempts are counted before the
  password is checked, so parallel guesses cannot get past the limit. The lock is kept
  in memory, so it resets when the service restarts and is not shared between replicas.
- At most four password hashes run at the same time, and the compose file caps the
  container at 512 MB.
- The UI (`ui/accounts.py`) asks the service to check the credentials, and serves a
  `/register` page, because Chainlit has a sign-in form but no sign-up one.
- Each user's conversations are stored through Chainlit's SQL data layer
  (`ui/history.py`). A thread belongs to the user who started it, and Chainlit
  refuses to open someone else's thread. The sources table of each answer is stored
  with the message, so it is still there when the conversation is reopened.
- A reopened conversation keeps its context: the UI sends Chainlit's thread id as
  `session_id`, as the API contract says.

Errors from the auth service use the same body as the chat API:
`{"error": {"code", "message"}}`.

## Run it

Locally, without Docker (SQLite files, from the repo root):

```powershell
$env:AUTH_JWT_SECRET = python -c "import secrets; print(secrets.token_urlsafe(48))"
cd auth; uvicorn main:app --port 8001
```

```powershell
# in a second terminal
$env:AUTH_URL = "http://localhost:8001"
$env:HISTORY_DATABASE_URL = "sqlite:///history.db"
$env:CHAINLIT_AUTH_SECRET = python -c "import secrets; print(secrets.token_urlsafe(48))"
cd ui; chainlit run app.py
```

With Docker, put different values for `AUTH_JWT_SECRET` and
`CHAINLIT_AUTH_SECRET` in `.env` (see `.env.example`) and run:

```powershell
docker compose -f docker-compose.yml -f docker-compose.override.yml -f docker-compose.accounts.yml up --build
```

Both secrets are required: Compose stops with a message if either is missing. The
auth tables go in the `public` schema of the shared Postgres (`auth_users`), the
history tables in a `ui` schema.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `AUTH_JWT_SECRET` | none | Signs tokens. At least 32 characters. The service does not start without it. The API reads the same value when `AUTH_REQUIRED=true`. |
| `AUTH_DATABASE_URL` | `sqlite:///auth.db` | SQLite, or `postgresql+psycopg://...` |
| `AUTH_ALLOW_REGISTRATION` | `true` | `false` closes sign-up. |
| `AUTH_SEED_USERNAME`, `AUTH_SEED_PASSWORD` | unset | Creates this account at startup if it does not exist. |
| `AUTH_URL` (UI) | unset | Turns on login in the UI. |
| `HISTORY_DATABASE_URL` (UI) | unset | Turns on saved conversations. SQLite or Postgres. |
| `CHAINLIT_AUTH_SECRET` (UI) | unset | Signs the UI session cookie. Needed when `AUTH_URL` is set. |

The full application requires login so each saved conversation has an owner.

## Tests

```bash
pytest auth/tests tests/test_ui_accounts.py tests/test_ui_history.py
```

The history tests run the real Chainlit data layer on SQLite. They check that each
user lists only their own threads, that a thread reloads with its steps, and that
the sources of an answer come back with it.

## Known limits

- The lockout is per username, so someone can lock a known username by failing
  logins on it. Per-IP limits need a proxy in front, because the auth service only
  sees the UI container's address. The same goes for throttling `/register`.
- There is no password reset or email: an admin has to create a new account.
- The login form cannot tell "wrong password" from "locked": Chainlit shows one
  message for both.
- The `/register` page has no CSRF token, frame protection or CSP, and loads its fonts
  from Google, like the rest of the UI. There is no session behind it, so the impact is
  small, but a public deployment should set those headers at the proxy.
- The UI session cookie lasts 15 days, but the token the API checks lasts
  `AUTH_TOKEN_MINUTES` (60) and is not renewed. After that the API answers 401 and the
  UI asks the person to log out and sign in again. The same happens after a UI restart,
  because the tokens are kept in memory and the UI runs as a single process. A disabled
  account would stay open until its token expires. Nothing can disable an account yet.
- `.chainlit/config.toml` allows any origin (`allow_origins = ["*"]`). It was already
  like that, and it should list the real origins before this goes public.
- The tables share the API's Postgres user. A dedicated role per service would be
  better.
- The tests use SQLite. The stack was also run once on Docker with Postgres (register,
  login, ask, reopen the conversation with its sources), but that run is not automated.
