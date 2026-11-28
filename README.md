# Portfolio and AI Resume Editor

The portfolio remains a static HTML site, but admin login and resume publishing
now require the Python API in `app.py`. Deploy the site and API together on one
HTTPS origin; a static-only host cannot provide authenticated AI generation or
write a new resume PDF.

## Local setup

1. Install Python 3.10 or newer.
2. Install dependencies: `python -m pip install -r requirements.txt`.
3. In PowerShell, copy the template with `Copy-Item .env.example .env`.
   Open `.env` (not `.env.example`) and set a unique `ADMIN_USERNAME`, a long
   `ADMIN_PASSWORD`, a randomly generated `SESSION_SECRET` (generate one with
   `python -c "import secrets; print(secrets.token_urlsafe(48))"`), and an
   OpenRouter API key in `OPENROUTER_API_KEY`. Keep `.env` private. Do not name it
   `.env.txt`. The app loads `.env` beside `app.py` and reports missing setting
   names without logging their values.
   The AI provider uses OpenRouter's `openrouter/free` model route.
4. `RESUME_STORAGE_DIR` must point to a writable, persistent directory. The
   default is `./resume-data`; it is not served as a public static directory.
   Back up this directory along with the original `resume.pdf`.
5. From the project folder, run `python -m uvicorn app:app --host 127.0.0.1 --port 8000`. Open
   `http://127.0.0.1:8000/`. For local HTTP, `COOKIE_SECURE=false`; set it to
   `true` behind HTTPS in production.
6. To run workflow tests: `python -m unittest -v test_app`.

## Deployment

Use a Python-capable host or container with a persistent writable volume, and
start the service with `python -m uvicorn app:app --host 0.0.0.0 --port $PORT`.
Set `ADMIN_USERNAME`, `ADMIN_PASSWORD`, `SESSION_SECRET`, `OPENROUTER_API_KEY`,
`RESUME_STORAGE_DIR`, and `COOKIE_SECURE=true` as
server-side environment variables. Terminate HTTPS at the host/reverse proxy.
Do not put API keys or admin credentials in HTML, JavaScript, or public build
variables. `.env` and `.env.txt` are ignored by Git; `.env.example` contains
only blank placeholders. Keep the backend and website on the same origin; the API does not
enable cross-origin access. Run one application instance unless resume storage
and session handling are configured for shared use.

The homepage continues linking to `/resume.pdf`. The backend serves the
original `resume.pdf` until a version is confirmed, then serves the newest
published PDF. Each approved PDF is immutable under `RESUME_STORAGE_DIR` and
the manifest is switched atomically. Failed generation, cancellation, or
publishing leaves the currently published PDF untouched. Admins can view and
download previous versions from the editor.

The first resume is read from the text in the existing PDF. Scanned/image-only
PDFs cannot be AI-edited until replaced with a text-based PDF. AI drafts are
never published automatically: review the generated preview, edit factual
details as needed, then select **Confirm & Publish**. The model is instructed
not to invent facts and to request missing information, but admins must verify
the preview before publishing.

The old login password was embedded in the original public JavaScript. It has
been removed; configure a new server-side password and rotate the old one.
If real credentials or API keys were ever placed in `.env.example`, revoke or
rotate them before deployment; that example file may have been published.
