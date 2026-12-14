# Decisions (confirmed Dec 1-2, 2026)

Source of truth for scope. If a task conflicts with a line here, stop and say which line.

| # | Decision | What we chose | Why |
| --- | --- | --- | --- |
| D1 | Main job of the MVP | Win the contest first, a first sellable version second, a portfolio piece as a side benefit | The contest deadline comes first. Revisit right after the contest |
| D2 | Product direction | General core first (answers that respect access); pick an industry after customer talks | Don't commit to an audience without evidence |
| D3 | Companies per install | One company only | Faster pilot; client separation comes later |
| D4 | First buyer | Unknown; find out after the contest | Time goes to the contest |
| D5 | Where it runs | Installed on-site; cloud later, and the customer picks the delivery model | Confidential data stays in the office |
| D6 | Who sees a document | The folder decides; the admin can override one file; a screen shows what each folder grants | Matches how small companies already store files |
| D7 | How documents arrive | An upload page into a store only the server can read (changed Dec 2; was a watched folder) | Staff can't open stored files directly, and every add is checked and logged |
| D8 | User accounts | The admin creates each user with a role and an employee name | Simplest for a pilot |
| D9 | Screens | Chat, admin, and a leak report page | The leak report shows judges the tests passing |
| D10 | Demo data | The Sahyadri pack, extended with more files per folder | Direct before/after comparison with the AnythingLLM test |
| D11 | Answer model | Ollama by default; a cloud model by config switch, fake documents only | Works whatever the contest rules say |
| D12 | Language | English only | Matches the test pack |
| D13 | Left out | Connectors (Drive, Tally), cloud hosting, several companies per install, knowledge graph | Keeps the month achievable |
| D14 | Stretch goal | None for the contest. Scanned PDFs (OCR) move to after the contest (changed Dec 2) | Slow on a CPU-only laptop, and the time goes to the upload page |
| D15 | Who puts documents in | Owners add files through the upload page, one at a time or in bulk; the admin sees file names and access, never contents, and never loads files for others | If the admin adds files, the admin sees every document before any access rule applies |
| D16 | S3 storage | Private store for the contest, behind one "document source" boundary; S3 (on-site or AWS) after the contest | Not visible to judges, costs about a sprint, customer storage unknown |
| D17 | Product name | Rightview (repo: rightview) | Says what sets it apart: each person sees only the right records |
| D18 | Who may add files | Each folder has its own add rule, separate from who may read. Demo: HR adds to HR/ and Policies/, Finance to Finance/, employees and admin nowhere. The upload page always shows who will see a file; a folder everyone can read needs an extra confirmation | Stops planted or misfiled files; employees adding nowhere also keeps scanned forms, and so OCR, out |
| D19 | Keeping files and index in step | No folder watcher. At every start-up, stored files are compared with the index and differences fixed. Before each answer, every file about to be used is re-checked against the current rules | A half-finished move can never show a file to its old audience; costs seconds at start-up, milliseconds per answer |
| D20 | Changing files | Anyone who may add to a folder may replace, delete or move files in it; a move needs add rights on both folders and shows the new audience. The admin can remove any file by name without opening it. Every file action is logged with who, when, folder, file name and fingerprint | Every change is traceable, and a leak can be stopped fast |
| D21 | Many users on a CPU | Accepted for the contest; recorded in the README as a known limit | Judges use one or two accounts; the cloud model switch (S9) covers scale later |
| D22 | UI stack | React + TypeScript app (Vite, Tailwind, shadcn/ui, TanStack Query and Table), served by FastAPI as built files; answers stream word by word; Playwright runs the leak questions through the UI | A polished app for judges while customers still run one process; streaming makes the CPU wait feel shorter |
| D23 | Store layout | Stored files have opaque names. Each file's folder and name live only in the SQLite catalog, with a stable integer id that is never reused. A move is one catalog update | No half-finished move on disk; staff can't browse the store by folder |
| D24 | Search filter | Search works out the allowed file ids from the catalog and the current rules at query time, and filters the index with integers only. The index holds no paths, names or access lists | Rule changes and moves apply without re-indexing; a crafted file name can't widen the filter (tested Dec 3) |
| D25 | Crash safety | Only a ready catalog row makes its chunks searchable. After a crash at any step of add, replace, delete or move, the start-up check makes the index match the store, and no step shows a file or its old text outside its audience. Files whose stored bytes changed outside the app, or went missing, stay hidden with status "changed" or "missing" | Moves are one update, so the check covers every operation instead of "the middle of a move" |
| D26 | Sprint 2 deferrals | File-action logging waits for the audit log (Sprint 4), admin remove for the admin screen (Sprint 5), "my" questions for S4 (Sprint 3). Store functions already take the acting username | Keeps Sprint 2 to the store, pipeline and search |
| D27 | Data folder setting | RIGHTVIEW_DATA_DIR from the environment, default ./data. See D28 for .env loading | Keeps the store independent of how settings are loaded |
| D28 | Settings loading | At start-up python-dotenv reads .env without overriding environment variables. RIGHTVIEW_DATA_DIR defaults to ./data, RIGHTVIEW_EMBEDDER accepts ollama (default) or fake, and RIGHTVIEW_SESSION_SECRET is used from Prompt 10. Commit only empty settings in .env.example | Local defaults stay private and the environment takes precedence |
| D29 | Relevance | Drop chunks scoring below 0.45. Answer supported parts of a question. Rankings, comparisons and totals require complete coverage. Use the standard refusal when evidence is insufficient | At 0.50 the right file for Q10 cleared the floor by only 0.02. Scores alone cannot decide when to refuse |
| D30 | "My" questions | Match I, me, my, mine or myself as whole words, ignoring case. Such a question searches the asker's own personal folder, the personal folders of employees the question names, and shared documents. Every file still needs read access under the normal rules. No other personal folder is used, even for HR | An ordinary word such as "Will" counts as a name if it matches an employee folder. This can widen an HR search within existing read permissions |
| D31 | Sprint 3 split | 3a covers server start-up, accounts and "my" (Prompts 9–11). 3b covers answers, the answer-time access check and ops reporting (Prompts 12–13) | Establish identity and search scope before generating answers |
| D32 | Accounts and sessions | Keep accounts and revocable sessions in data/accounts.sqlite3, separate from the document catalog. See the rules below | A signed cookie identifies a server-side session. Logout invalidates copied cookies immediately |
| D33 | Search route | POST /api/search accepts a question from a signed-in user with CSRF protection and returns permitted chunks and the personal flag | Sending the question in the JSON body keeps it out of URLs and uvicorn access logs. Keep questions and results out of operational logs. Record the search in the restricted audit log (D41) |
| D34 | Answer route | POST /api/ask returns the whole answer as JSON. Like search, require login, CSRF and only a question string of 1 to 500 characters. Take the username from the session and apply D30 | Streaming comes in Sprint 4a (D40) |
| D35 | Citations | Number the excerpts. The model returns a string answer and integer source numbers in JSON. Keep only sent numbers and build unique citations in excerpt order from the catalog and indexed page. Refuse if none are valid | The model cannot supply citation metadata |
| D36 | Answer-time check (D19) | Hold the shared lock for scoped retrieval and re-checking, release it for generation, then check every sent file under the lock again. Refuse the whole answer if any file is no longer ready, has a different fingerprint or fails current read or scope rules | Even an uncited excerpt can influence the answer |
| D37 | Floor tuning | Set the floor to 0.45 from the [December 6 Ollama run](score_run_2026-12-06.md). Measure again in Sprint 7 with the extra demo files | New files can change which excerpts rank in the top five |
| D38 | Ops status and logs | Only Admin may call GET /api/admin/status. Return startup repair counts, including embedding failures, current file counts and the ID, folder, name and status of each file that is not ready. Load rules at startup and stop if they are invalid | Admin needs file names for repairs, as in S6. Exclude document text, catalog errors, fingerprints and storage names. Sprint 5 adds rule reload and its report to the admin screen |
| D39 | Sprint 4 split | 4a covers the audit log (S6), streamed answers and safe errors for streams. 4b covers the React app foundation, chat screen and phone login over Wi-Fi | The backend contract settles before the UI is built on it |
| D40 | Streamed answers | POST /api/ask/stream sends SSE with the same login, CSRF, question rules, retrieval, floor, prompt and JSON schema as POST /api/ask, which stays available. Decode the answer string incrementally. Release buffered text at most once every 0.5 s. Before each release and the final event, re-check every sent file under the D36 lock. Release the lock before yielding. A failed check stops the model and ends with the standard refusal. Generation has a 180 s deadline | Streaming makes the CPU wait feel shorter. Rolling checks aim to limit exposure after revocation to under 1 s. A final refusal replaces provisional text, but the user may already have read it |
| D41 | Audit log | Use the audit table in catalog.sqlite3. Write file actions in the same transaction as their catalog change. Insert one row per accepted question for answers, streamed answers and /api/search. Update that row with its outcome. Any failed access re-check records revoked for both ordinary and streamed answers, whether the check is rolling or final. At startup under the instance lock, mark unfinished questions (NULL outcome) stopped. An audit write failure stops the request. Never store answer text, excerpts, prompts or error messages. Skip startup repairs. Reading and clearing the log come in Sprint 5 | A file change cannot happen without its entry, and one place holds every question |
| D42 | Safe errors for streams | Pure ASGI middleware replaces safe_errors. Before the response starts, return 500 "Internal error". After it starts, log only the exception class and route path and close. The stream generator catches its own errors and sends a safe error event when possible | BaseHTTPMiddleware let an exception raised mid-stream reach uvicorn with its message (checked Dec 7) |
| D43 | Frontend layout | frontend/ holds the React app; `npm run build` writes frontend/dist (not in git); FastAPI serves it in Prompt 22. Vite proxies /api to 127.0.0.1:8000 with changeOrigin false | Preserving Host keeps cookies, CSRF and the login Origin check consistent with production |
| D44 | Conversation | Every question is answered on its own; earlier questions appear on the page only; New chat clears the page; the restricted audit log stores each question under S6/D41 but no answer or conversation history. The chat screen says so | No server-side conversation history |
| D45 | API types | Generate a committed schema file from /openapi.json with openapi-typescript; CI fails on regeneration drift. The stream final payload uses the generated Answer type; delta {text} and error {detail} are handwritten in one file with a D40 comment | Keep the frontend contract tied to the backend while typing the SSE events absent from OpenAPI |
| D46 | Chat stream | POST with fetch and AbortController; deltas are provisional and final replaces them, including refusals; Stop closes the connection and the audit records stopped | Users can stop generation and final access checks determine the displayed answer |
| D47 | Sprint 5 split | 5a: per-file overrides, admin remove, rules reload with report, reading and clearing the audit log, and admin-action audit entries. 5b: admin screens | As D39, the backend contract settles before the UI |
| D48 | Per-file overrides | An override is a read-grant list for one file in folder syntax and replaces its folder read rule. It does not change add rights. An empty list hides the file from everyone. Store it by file ID in catalog.sqlite3 through moves and replaces; delete it with the file. Only Admin changes overrides without opening the file. Overrides work in unmapped folders. D30 personal scope still applies. See D54 | An empty override stops a leak fast |
| D49 | Catalog v2 | Audit actions add remove, override_set, override_remove, rules_reload and audit_clear; admin actions have JSON details with grant lists and folder names, never document text. Upgrade existing catalogs once at startup under the instance lock in one transaction, preserving rows, IDs and the AUTOINCREMENT counter. PRAGMA user_version is 2 | SQLite cannot alter a CHECK constraint |
| D50 | Admin remove | Admin removes any file by ID in any status without the folder add right or reading its bytes. Remove catalog row, override, stored bytes and chunks; audit action remove | Stops a leak fast |
| D51 | Rules reload | POST /api/admin/rules/reload reads and validates the whole settings file. Success replaces the rules. On any failure nobody may read or add until a valid file loads; the report shows the error and every attempt is audited. Startup still stops on invalid rules | The intent of an invalid file is unknown, so guessing could expose a file |
| D52 | User accounts | Sprint 5 shows a read-only list of usernames, roles and employee folders. Admin creation and editing, users changing their own passwords, and admin password reset are required before the first customer pilot. Until then setup_demo creates users | The demo does not need account management yet, but a real company does |
| D53 | Audit read and clear | Only Admin reads the audit log, newest first, in pages. Clearing deletes entries up to an ID the admin has seen, never unfinished questions, and writes an audit_clear entry with the count in the same transaction. Fingerprints stay in the table but are not returned. Responses have Cache-Control: no-store | S6 keeps entries until Admin clears them; clearing stays traceable while questions in flight keep their rows |

Each D40 event carries JSON. Append the `text` from each `delta` provisionally.
The terminal `final` replaces it with the complete D35 result (`answer`, `refused`,
`sources`). A terminal `error` carries only safe `detail`. Discard provisional text
on error or an incomplete stream.

Operational logs must never contain questions, answers, excerpts, passwords,
session IDs, cookies, CSRF tokens, the session secret or model messages. This
also applies to exception messages and tracebacks. Log startup counts only.
For unexpected route failures, log only the exception class and route path.
The restricted audit log in S6 is separate and comes in Sprint 4.

## Account and session rules (D32)

- Store the username, bcrypt password hash, roles, employee folder and creation time. Accept passwords of 8 to 72 UTF-8 bytes and reject longer inputs without truncation.
- Unknown users and wrong passwords get the same 401 response. Check unknown users against a fixed dummy bcrypt hash. After five failures, block that username for 60 seconds. Forget failures after 15 minutes without another failure or on restart.
- Anyone can lock a username out for 60 seconds by entering five wrong passwords. This limit is acceptable on the office LAN. Document it in the README in Sprint 8.
- Require RIGHTVIEW_SESSION_SECRET at start-up with at least 32 characters. Use itsdangerous to sign a random session ID. Store only its SHA-256 digest, username, CSRF token and expiry 12 hours after login. Delete the row on logout.
- Set rv_session with HttpOnly, SameSite=Strict and Path=/. The office LAN demo uses plain HTTP, so Secure is off. Document this in the README in Sprint 8.
- Login requires JSON and rejects a supplied Origin that differs from the server origin. Every other POST, PUT, PATCH or DELETE requires X-CSRF-Token matching the session token via hmac.compare_digest. Always take the authenticated username from the session. Ignore identity claims in bodies, queries and headers.

## Confirmed rules (were defaults in the specs)

- S1: a file in an unmapped folder is visible to nobody until mapped.
- S2: an override stays with the file when it moves.
- S4: "my" questions use permitted shared documents, the asker's own personal folder and readable personal folders of employees named in the question. Even HR cannot use any other personal folder.
- S5: see D54.
- S6: the audit log keeps questions and file names, not answer text.
- S6: log entries stay until the admin clears them.
- S7: folder rules are edited in a settings file for the MVP.
- S8: the leak report runs on demo data; customer test questions come later.
- S9: cloud models are off by default, and embeddings always stay local.

## Known limits (accepted for the contest)

- Many people asking at once on a CPU-only machine (D21).
- IT staff with access to the server's disk can open stored files. Encrypting stored files comes after the contest.
- Anyone who can edit the rules file on the server, or create accounts, can give themselves access. Rule reloads, overrides and file actions are audited. Someone other than the admin should review the audit log.

| D54 | Admin accounts read nothing | Admin accounts cannot read files, add to folders, search or ask. Admin stands alone as a role. Everyone excludes Admin. Rules and overrides cannot grant access to Admin. Use a separate employee account for personal documents | D15 and the admin must never see document contents |
| D55 | Admin screens | Admin accounts see only the admin area (chat and upload redirect to /admin). Other accounts see chat, plus the upload page when they may add files to at least one folder (S3, S7). /admin and /upload show only names, folders and grants, never document content. | S7, S3, D15 and D54 |
| D56 | Access map | Build the tree from /api/admin/access-map. One click expands a folder, and a second click selects its file to show readers. Mark overrides on the file row, in the tree and in detail. Edit overrides with checkboxes for everyone, Employee, HR, Finance, Management and each non-Admin user, never free text; the server validates | S7's two clicks and D48 |
| D58 | One file per upload request | `pipeline.add` and `pipeline.replace` index the file before the API responds. The page sends bulk and folder uploads as a queue of single-file requests | Each file has its own result |
| D59 | Duplicate file names | A file with the same name in the same folder returns 409 and directs the uploader to Replace. Upload never overwrites | Replacing a file is an explicit action |
| D60 | Confirm everyone-readable folders | Saving a new file or moving a file into a folder that everyone can read requires `confirm_everyone=true`. The server checks the confirmation | Prevents accidental disclosure even when the API is called directly |
| D61 | Replace renames | Replace takes the uploaded file's name. A name already used by another file in the folder returns 409 and changes nothing. The rename is part of the same catalog transaction; the audit keeps the previous name | A file's name should describe its current content and citations should show it |
| D62 | Citation check | After the model answers, keep every cited excerpt that holds at least half of the answer's content words and, when the answer has numbers, at least one of them. Also keep every cited excerpt containing an answer number that none of those strong matches contain. If nothing is kept, cite the sent strong match with the highest coverage, breaking ties by excerpt order, or keep the model's list if none qualifies. Applies to /api/ask and the stream | The 3B model lists excerpts it did not use or the wrong page (Dec 14 acceptance steps 9 and 15). Every sent excerpt already passed the access checks, so re-pointing a citation cannot expose anything |
| D63 | Local answer model | The answer model is the setting RIGHTVIEW_MODEL, a local Ollama model, default llama3.2:3b. Embeddings stay nomic-embed-text and are not switchable here. Cloud providers and the 'cloud model' label from S9 are not built yet; nothing in this change sends data off the machine. | The 3B model picks wrong excerpts and is slow; we need to compare larger models without code changes. |
