# Rightview MVP

Self-hosted document Q&A for one small company. Each person gets answers only
from documents they may see, decided by folder.

## How to work
1. Think before coding. Before any change, state your assumptions. If something
   is unclear or two readings are possible, stop and ask. If a simpler approach
   exists, say so.
2. Simplicity first. Write the minimum code for the current task. No extra
   features, settings or abstractions that weren't asked for.
3. Surgical changes. Touch only what the task needs. Don't reformat or refactor
   other code. Mention unrelated problems instead of fixing them.
4. Goal-driven. Every task has a check. Write or update the test first, run
   the test files for the code you changed (pytest tests/test_x.py), and report
   the result. Run the full suite only when a prompt asks for it: GitHub
   Actions runs it on Linux and Windows after pushes except those changing only
   documentation (.github/workflows/tests.yml). After editing docs/decisions.md,
   run `pytest tests/test_decisions_doc.py` because CI will not run for that edit alone.
   For frontend code run `npm run typecheck` and the test files you changed (`npx vitest run path`); CI runs the rest.
   After you push, do not wait for, poll or check GitHub Actions; end your reply.
   Claude checks the CI result. Keep the final report short.
5. End every commit message you write with a blank line and then:
   Co-authored-by: Codex <noreply@openai.com>

## Project rules
- docs/decisions.md and docs/specs.md are the source of truth. If a task
  conflicts with them, stop and say which line.
- Never call cloud services unless the task says so. Models run through Ollama.
- Access is checked inside the search and re-checked before answering. Forbidden
  text never reaches the model.
- Files enter only through the app's upload pipeline, which checks add rules and
  logs every file action.
- The UI never decides access. It shows only what the API returns. Session
  cookies are HttpOnly and SameSite=Strict, and every request that changes
  something carries a CSRF token.
- Python 3.13, pytest. Windows laptop, 24 GB RAM, no GPU.

## Stack
Use only these. If a task seems to need anything else, stop and ask first.
- Environment: Python 3.13 in a virtual environment at .venv. Keep a
  requirements.txt with pinned versions. Install with
  `pip install -r requirements.txt -c constraints.txt`. Keep .venv, .env, the SQLite files,
  the LanceDB folder and the file store out of git (.gitignore).
- Backend: FastAPI as a JSON API, uvicorn, python-dotenv, python-multipart (needed for
  uploads), itsdangerous (signed session cookies). Answers stream to the UI as
  Server-Sent Events.
- Frontend (in frontend/): React + TypeScript built with Vite, Tailwind CSS,
  shadcn/ui components, TanStack Query for server calls, TanStack Table for the
  audit log and access map, React Router. API types are generated from
  FastAPI's OpenAPI schema, never written by hand. FastAPI serves the built
  files, so the app runs as one process. No CDN links or web fonts: everything
  works offline. Node 24 LTS is for development only.
- Data: sqlite3 from the standard library, LanceDB (brings pyarrow), PyYAML for
  the folder settings file.
- Documents: pypdf. Fingerprints with hashlib from the standard library.
- Login: bcrypt, used directly.
- Models: the Ollama Python client. Vishal installs the Ollama app, qwen2.5:7b
  (the RIGHTVIEW_MODEL default), and nomic-embed-text.
- Tests: pytest and httpx2 through TestClient for the backend (use a fake
  embedder so most tests run without Ollama), Vitest and Testing Library for
  components, Playwright for end-to-end tests that run the leak questions
  through the real UI.
- Not yet: Docling (OCR) and S3 (boto3) come after the contest. A cloud model
  client is added only in the sprint that builds the model switch.

## Secrets and personal data
- Never write passwords, password hashes, API keys, session secrets or tokens
  into code, tests, logs, docs, commit messages or your replies.
- Secrets live only in .env, which stays out of git. Commit a .env.example with
  the variable names and no values.
- Never print, log, return through the API or show in the UI any password,
  hash, session secret or API key.
- Never read, copy, export or upload the user database, the file store, the
  index or .env, except through the app's own code.
- Test users exist only in the demo setup script, with obviously fake names and
  passwords. Never use a real person's details.
- Never push to GitHub, publish anything or send data to an outside service
  unless the task says so. Before every commit, check that no secret or data
  file is staged; if one is, stop and tell me.
- If you find a secret where it shouldn't be, stop and tell me. Don't rewrite
  git history yourself.

## End every reply with
- Files changed, and why
- Assumptions you made
- Test result (command and pass/fail count)
- Open questions for me

## Code Review Rules
- Report first: a way for a person to see text, names or answers they may not read, and secrets in code, logs or files.
- Check access again after anything that takes time: waiting in the queue, retrieval, generation.
- Report README statements that the code doesn't support, and setup steps that would fail on Windows.
- Don't report choices that docs/decisions.md explains.
