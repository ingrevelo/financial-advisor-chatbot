"""Sign-in and sign-up against the auth service.

`login` backs Chainlit's password form. `build_router` adds a /register page,
because Chainlit has a sign-in form but no sign-up one.
"""

from dataclasses import dataclass
from html import escape

import httpx
from fastapi import APIRouter, Form
from fastapi.responses import HTMLResponse, RedirectResponse

TIMEOUT_SECONDS = 10
UNREACHABLE = "The account service is not answering. Try again in a moment."


MIN_SECRET_CHARS = 32


def require_strong_secret(secret: str) -> None:
    """Stop the UI at startup when the session cookie key is missing, short or copied from .env.example."""
    if len(secret) < MIN_SECRET_CHARS or secret.startswith("<") or "changeme" in secret.lower():
        raise RuntimeError(
            f"CHAINLIT_AUTH_SECRET must be a random string of at least {MIN_SECRET_CHARS} characters. "
            'Generate one with: python -c "import secrets; print(secrets.token_urlsafe(48))"'
        )


class AuthUnavailable(Exception):
    """The auth service could not be reached or sent back something unreadable."""


@dataclass(frozen=True)
class Account:
    id: str
    username: str
    display_name: str
    token: str = ""  # the auth service's JWT; the API checks it on every question


def login(username: str, password: str, auth_url: str, post=httpx.post) -> Account | None:
    """The account for these credentials, None when they are wrong or the user is locked out."""
    try:
        response = post(f"{auth_url}/login", json={"username": username, "password": password}, timeout=TIMEOUT_SECONDS)
    except httpx.HTTPError as error:
        raise AuthUnavailable(str(error)) from error
    if response.status_code in (401, 429):
        return None
    try:
        response.raise_for_status()
        body = response.json()
        user = body["user"]
        return Account(
            id=user["id"],
            username=user["username"],
            display_name=user["display_name"],
            token=body["access_token"],
        )
    except (httpx.HTTPStatusError, ValueError, KeyError, TypeError) as error:
        raise AuthUnavailable(f"unexpected answer from the auth service: {error}") from error


def register(username: str, password: str, display_name: str, auth_url: str, post=httpx.post) -> str | None:
    """None when the account was created, otherwise a sentence for the person to read."""
    body = {"username": username, "password": password}
    if display_name.strip():
        body["display_name"] = display_name.strip()
    try:
        response = post(f"{auth_url}/register", json=body, timeout=TIMEOUT_SECONDS)
    except httpx.HTTPError:
        return UNREACHABLE
    if response.status_code == 201:
        return None
    try:
        message = response.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return UNREACHABLE
    return message if isinstance(message, str) and message else UNREACHABLE


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Create an account | Financial Advisor</title>
<link rel="icon" href="/public/favicon.svg">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Montserrat:wght@400;500;600&family=Newsreader:opsz,wght@6..72,300;6..72,400&display=swap">
<style>  :root { --graphite: #484349; --paper: #f7f0f0; --cyan: #8af3ff; --teal: #18a999; --teal-ink: #0d776b; --rule: #ddd1d2; }
  * { box-sizing: border-box; }
  body { margin: 0; min-height: 100vh; background: var(--paper); color: var(--graphite);
         font-family: "Montserrat", "Segoe UI", sans-serif; }
  header { background: var(--graphite); border-bottom: 2px solid var(--teal); padding: 12px 24px; }
  header img { height: 32px; display: block; }
  main { max-width: 440px; margin: 0 auto; padding: 64px 24px; }
  h1 { font-family: "Newsreader", Georgia, serif; font-weight: 300; font-size: 40px; line-height: 1.1; margin: 0 0 12px;
       text-decoration: underline; text-decoration-color: var(--cyan); text-decoration-thickness: .2em;
       text-decoration-skip-ink: none; text-underline-offset: .06em; }
  p.lead { margin: 0 0 32px; line-height: 1.5; }
  label { display: block; margin: 20px 0 6px; font-size: 12px; font-weight: 600; letter-spacing: .12em; text-transform: uppercase; }
  input { width: 100%; padding: 12px; font: inherit; color: inherit; background: #fffbfb; border: 1px solid var(--rule); border-radius: 0; }
  input:focus-visible { outline: 2px solid var(--teal-ink); outline-offset: 0; border-color: var(--teal-ink); }
  small { display: block; margin-top: 6px; font-size: 12px; }
  button { margin-top: 28px; width: 100%; padding: 14px; font: inherit; font-weight: 600; letter-spacing: .12em;
           text-transform: uppercase; font-size: 12px; color: var(--paper); background: var(--graphite); border: 0; border-radius: 0; cursor: pointer; }
  button:hover { background: var(--cyan); color: var(--graphite); }
  button:focus-visible { outline: 2px solid var(--teal-ink); outline-offset: 2px; }
  .error { margin: 0 0 8px; padding: 12px; border: 1px solid #a4262c; background: #fffbfb; color: #7a1c20; }
  .back { margin-top: 24px; }
  a { color: var(--teal-ink); text-underline-offset: 3px; }
  @media (prefers-color-scheme: dark) {
    body { background: #1c191e; color: var(--paper); }
    header { background: #2c282f; }
    input { background: #262229; border-color: #3d383f; }
    input:focus-visible { outline-color: var(--cyan); border-color: var(--cyan); }
    button { background: var(--cyan); color: #1c191e; }
    button:hover { background: var(--paper); }
    button:focus-visible { outline-color: var(--cyan); }
    .error { background: #262229; border-color: #ff8a8f; color: #ff8a8f; }
    a { color: var(--cyan); }
  }
</style>
</head>
<body>
<header><img src="/public/logo_dark.svg" alt="Financial Advisor"></header>
<main>
  <h1>Create an account</h1>
  <p class="lead">Your conversations are saved to this account, so you can pick them up later.</p>
  __ERROR__
  <form method="post" action="/register">
    <label for="username">Username</label>
    <input id="username" name="username" value="__USERNAME__" required minlength="3" maxlength="32"
           pattern="[A-Za-z0-9_.\\-]+" autocomplete="username" autofocus>
    <small>3 to 32 letters, digits, dots, dashes or underscores.</small>
    <label for="display_name">Name (optional)</label>
    <input id="display_name" name="display_name" value="__DISPLAY_NAME__" maxlength="64" autocomplete="name">
    <label for="password">Password</label>
    <input id="password" name="password" type="password" required minlength="8" maxlength="128" autocomplete="new-password">
    <small>At least 8 characters.</small>
    <button type="submit">Create account</button>
  </form>
  <p class="back">Already have one? <a href="/login">Sign in</a></p>
</main>
</body>
</html>
"""


def render_page(username: str = "", display_name: str = "", error: str = "") -> str:
    """The sign-up page. Everything that came from the person or the service is escaped."""
    error_block = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    return (
        PAGE.replace("__ERROR__", error_block)
        .replace("__USERNAME__", escape(username, quote=True))
        .replace("__DISPLAY_NAME__", escape(display_name, quote=True))
    )


def build_router(auth_url: str, post=httpx.post) -> APIRouter:
    router = APIRouter()

    @router.get("/register", response_class=HTMLResponse)
    def show_form():
        return render_page()

    @router.post("/register", response_class=HTMLResponse)
    def submit(username: str = Form(""), password: str = Form(""), display_name: str = Form("")):
        error = register(username, password, display_name, auth_url, post=post)
        if error is None:
            return RedirectResponse("/login?created=1", status_code=303)
        return HTMLResponse(render_page(username, display_name, error), status_code=400)

    return router
