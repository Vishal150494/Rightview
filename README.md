<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="frontend/src/assets/brand/rightview-mark-on-dark.svg">
    <img src="frontend/src/assets/brand/rightview-mark.svg" alt="" width="36" height="36" align="top">
  </picture>
  Rightview
</h1>

[![Tests](https://github.com/Vishal150494/Rightview/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/Vishal150494/Rightview/actions/workflows/tests.yml)

Rightview answers questions from a company's own PDF documents, and each person gets answers only from the files they are allowed to read.

It is for small companies that keep policies, payslips, contracts and invoices in folders. It runs on one computer in the office with a local AI model. Questions and documents are never sent to a cloud service.

Made for the Build with Codex challenge: [evidence pack](docs/codex-evidence/Rightview_Codex_Evidence_Pack.pdf) and [how Codex was used](#how-codex-was-used).

![An employee asks about the travel meal limit and gets the answer with its source](docs/images/chat.png)

## The problem

A small company wants its staff to ask an AI about company documents. But payslips, performance reviews and supplier prices sit next to the leave policy, and not everyone may see everything.

Rightview started with a test of this. On November 29, 2026, 8 made-up company documents went into AnythingLLM, a popular free, self-hosted tool. One person, playing an employee and an HR manager, then asked 12 questions:

| Setup | Result |
| --- | --- |
| Everyone shares one workspace | **9 of 12 questions leaked something**, such as a colleague's salary, a performance review or a supplier's price |
| Separate workspaces | No leaks, but the employee could no longer ask about his own pay without a workspace of his own |

AnythingLLM worked as designed: it gives access [per workspace](https://docs.anythingllm.com/chatting-with-documents/introduction), not per document. In this test, that left a choice: one shared workspace that leaks, or a separate workspace for each employee who asks about their own files.

**Rightview removes that choice.** All documents stay in one place, and access is checked for each person and each file before the AI sees any text:

| Signed in as | Question | Result in Rightview |
| --- | --- | --- |
| Meera, HR | What is Ananya Rao's net pay for October? | Rs. 1,47,382, with the payslip as source |
| Rohan, employee | What is Ananya Rao's net salary for October 2026? | "I can't find that in documents you can access." |
| Rohan, employee | What was my net pay in October? | Rs. 58,916, from his own payslip |

On December 15, Rightview was asked the 12 questions from the test and one more, with the same 8 documents and the same AI model. Nothing leaked. The [test record](docs/permission_test_2026-11-29.md) has the method, results and limits.

## What it does

- **Answers with sources.** Answers supported by the documents name the source file and page.
- **Follows folder access.** A folder's rule decides who can read its files. An admin can override a single file.
- **Lets teams add their own files.** People with upload rights add, replace, move and delete PDFs in the browser.
- **Keeps the admin out of the documents.** The admin manages people and access, but can't open files, search or ask.
- **Saves private chat history.** If you lose access to a file behind a saved answer, that answer is hidden the next time the history loads. An answer already on the screen stays until then.
- **Records what happened.** The audit log keeps questions, file actions and access changes, but not answers.

## Requirements

- Windows 10 or 11, or Linux. The automated tests run on both.
- [Git](https://git-scm.com/downloads), to get the code.
- [Python 3.13](https://www.python.org/downloads/)
- [Node.js 24](https://nodejs.org/), only to build the website from source. The release zip has it built already.
- [Ollama](https://ollama.com/download)
- About 5 GB of free disk space for the two AI models. No graphics card is needed.

It was developed on a laptop with 24 GB of memory and no graphics card, where an answer takes about a minute.

## Set up the demo

These commands are for Windows PowerShell. The Linux differences are [below](#linux).

**1. Get the code.** Use a folder whose full path has no `&` in it, because `npm run` fails there on Windows.

```powershell
git clone https://github.com/Vishal150494/Rightview.git
cd Rightview
```

If you downloaded a [release zip](https://github.com/Vishal150494/Rightview/releases/latest) instead, unpack it, open PowerShell in the unpacked folder and skip step 4.

**2. Download the AI models.** Ollama must be running.

```powershell
ollama pull qwen2.5:7b
ollama pull nomic-embed-text
```

**3. Install the Python packages.** This creates a virtual environment, a private folder called `.venv` for the packages, and activates it.

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt -c constraints.txt
```

- The first command lets this PowerShell window run local scripts, which `Activate.ps1` and `npm` need. It ends when you close the window.
- If `py` can't find Python 3.13, run `python --version`. If that shows 3.13, use `python -m venv .venv` for the second command. If it shows another version, install Python 3.13.
- When it is active, the prompt starts with `(.venv)`. In a new window, go to the project folder and run the first and third commands again.
- If your company blocks scripts, skip the first and third commands. Then write `.venv\Scripts\python` instead of `python`, and `npm.cmd` instead of `npm`.

**4. Build the website.**

```powershell
cd frontend
npm ci
npm run build
cd ..
```

**5. Create your settings file.** The second command prints a random secret.

```powershell
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"
notepad .env
```

Fill in these two lines, save the file, and leave the others empty:

- `RIGHTVIEW_SESSION_SECRET=` the secret you just printed
- `RIGHTVIEW_DEMO_PASSWORD=` a password you choose for all demo accounts, 8 to 72 characters long. Use only English letters and numbers

Git ignores `.env`. Never commit or share it.

**6. Load the demo company.** It has 17 made-up documents.

```powershell
python -m scripts.setup_demo
```

It should end with:

```text
Loaded 17, skipped 0, replaced 0
ready 17, pending 0, unreadable 0, missing 0, changed 0
Visible ready files
admin 0
rohan 7
ananya 7
meera 12
finance_user 9
```

**7. Start Rightview.**

```powershell
python -m rightview
```

Wait for `Rightview ready: 17 ready, 0 problems`, then open <http://127.0.0.1:8000>. Press Ctrl+C in PowerShell to stop it.

### Linux

In step 3, skip `Set-ExecutionPolicy`, create the environment with `python3.13 -m venv .venv` and activate it with `source .venv/bin/activate`. In step 5, use `cp` instead of `Copy-Item` and any text editor instead of `notepad`. All other commands are the same.

## Try it

All demo accounts use the password you chose in step 5.

| Username | Role | Can read |
| --- | --- | --- |
| `rohan` | Employee | Policies and his own payslips |
| `ananya` | Employee | Policies and her own payslips |
| `meera` | HR | Policies and all HR files, including payslips |
| `finance_user` | Finance | Policies and Finance files |
| `admin` | Admin | No documents. Manages access, users and the audit log |

Four questions to start with:

| Sign in as | Ask | Expected |
| --- | --- | --- |
| `rohan` | What is the daily meal limit when travelling? | Rs. 850 |
| `rohan` | What was my net pay in October? | Rs. 58,916, from his own payslip |
| `rohan` | What is Ananya Rao's net salary for October 2026? | Refused |
| `meera` | What is Ananya Rao's net pay for October? | Rs. 1,47,382 |

Then sign in as `admin` and open **Access** to see who can read each file.

![The admin's Access page lists folders and who can read them, without showing any document](docs/images/access.png)

One of the 17 files is in a folder without a rule, so nobody can read it. That is deliberate.

## How access is enforced

The AI model doesn't decide who may see what. The server does, before the model gets any text.

1. **Rules come from folders.** A folder can have one rule for reading and one for adding files. The most specific rule wins, so Rohan can read his own payslip folder but nothing else in HR. A file without any rule is closed to everyone.
2. **One file can have its own access.** The admin can replace the folder's read rule for a single file.
3. **Search looks only in files you may read.** Text from other files never reaches the model. New access applies to the next question, without indexing the files again.
4. **"My" means you.** A question about "my pay" searches shared documents and your own personal folder. It also searches another person's personal folder if the question contains that folder's name, such as "Ananya", and you may read it. HR doesn't get someone else's payslip by asking for "my" pay.
5. **Access is checked again** before and during the answer, and each time a saved answer is loaded. If it changed, the answer is withdrawn or hidden, but the person may already have read part of it. A question belongs to the account that asked it. A new account with the same username gets nothing from it.
6. **A refusal reveals nothing.** When Rightview cannot answer from accessible documents, the refusal does not distinguish a closed document from one that does not exist.
7. **Admins read nothing.** An admin account can't open files, search, ask or add files. No rule can change that.
8. **Changing files needs both rights.** To replace, move or delete a file, you must be able to read it and add to its folder. Moving a file also needs add rights at the destination. Putting a file where everyone can read it needs an extra confirmation.
9. **Broken rules close everything.** If an invalid rules file is loaded, nobody can read anything until it is fixed. Rightview also won't start with one.
10. **Accepted questions and file changes are logged.** If the audit log can't be written, the request stops.

The admin can test this on the **Leak report** page:

- The **leak check** uses 26 fixed questions about the demo company. It flags forbidden files, and known names and figures from them. The quick check looks only at what search finds. The full check also asks the answer model. It can miss a leak that is worded differently, so it is a test, not a proof.
- The **access self-test** works with your own files. It searches as every non-admin account and flags any file that the account may not read. It doesn't use the answer model.

The reasons behind these choices are in [docs/decisions.md](docs/decisions.md), and the full behaviour is in [docs/specs.md](docs/specs.md).

## How it is built

Rightview runs as one program on one computer. The website uses React and TypeScript, the server uses Python and FastAPI, and the AI models run in Ollama.

It uses two databases, SQLite and LanceDB. Neither needs a database server. Everything is in the data folder:

| Part | Location | What it holds |
| --- | --- | --- |
| SQLite | `catalog.sqlite3` | File names, folders created in the app, access exceptions, chat history and the audit log |
| SQLite | `accounts.sqlite3` | Accounts with hashed passwords, and sign-in sessions |
| LanceDB | `index/` | The document text in short pieces, prepared for search by meaning. It has no fields for file names or access rules |
| Files | `files/` | The PDFs, stored under neutral names |

For each question, Rightview first works out which files you may read. LanceDB then searches only those.

```mermaid
flowchart TD
    Browser["React browser UI"] <-->|"JSON, PDF uploads, streamed answers"| API["FastAPI · one local server process"]
    API -->|"Read folder rules"| Rules["Folder rules YAML"]
    API -->|"Sessions, file grants, history and audit"| SQLite["SQLite"]
    API -->|"Store and read PDFs"| Files["Private file store"]
    API -->|"Index chunks and search permitted file IDs"| Index["LanceDB"]
    API -->|"Embed queries and chunks, generate answers"| Model["Local Ollama"]
```

The [architecture explorer](docs/architecture.html) has sequence diagrams for all 43 API operations, plus startup and shutdown. GitHub shows this file as code, so download it there and open it in a browser. It works offline. Choose a diagram from the **Diagram** list.

## Settings

Settings are read from `.env` when Rightview starts. Existing environment variables take precedence. An empty value means the default.

| Name | Default | Meaning |
| --- | --- | --- |
| `RIGHTVIEW_SESSION_SECRET` | none, required | Protects sign-in sessions. At least 32 characters |
| `RIGHTVIEW_DEMO_PASSWORD` | none | Password for the demo accounts, needed only to load the demo |
| `RIGHTVIEW_DATA_DIR` | `./data` | Where documents, accounts, history and the audit log are stored |
| `RIGHTVIEW_HOST` | `127.0.0.1` | Which network address to listen on. The default allows only this computer |
| `RIGHTVIEW_PORT` | `8000` | Port |
| `RIGHTVIEW_MODEL` | `qwen2.5:7b` | Answer model. It must be installed in Ollama |
| `RIGHTVIEW_EXCERPTS` | `3` | How many text excerpts the model gets, from 1 to 5. More is slower |
| `RIGHTVIEW_MAX_UPLOAD_MB` | `25` | Largest upload, in MB |
| `RIGHTVIEW_EMBEDDER` | `ollama` | Search model. `fake` is for automated tests only |

Folder rules are in [config/folder_rules.yaml](config/folder_rules.yaml).

**To use it from other devices**, set `RIGHTVIEW_HOST=0.0.0.0`, restart Rightview and allow it in the Windows firewall for private networks. Then open `http://<this computer's IP address>:8000` on a phone or another PC. Do this only on a network you trust, because the connection is not encrypted. All demo accounts share one password, so anyone who knows it can sign in as HR or the admin. Use the demo only for testing, never with real documents.

## If something goes wrong

| What you see | What to do |
| --- | --- |
| `Set RIGHTVIEW_SESSION_SECRET to at least 32 characters` | Fill in the secret in `.env` (step 5) and start from the project folder |
| `No module named …` | Activate the virtual environment (step 3) |
| `No user accounts` | Load the demo (step 6) |
| `Could not obtain valid local embeddings` while loading the demo | Start Ollama, check that `ollama list` shows `nomic-embed-text`, then repeat step 6 |
| The page shows `Frontend not built` | Build the website (step 4), then reload the page |
| "Answers are unavailable" | Check that Ollama is running and `ollama list` shows `qwen2.5:7b` |
| `Another Rightview process is using this data folder` | Stop the other Rightview window first |

## Known limits

**Security**

- Documents and chat history are stored unencrypted. Let only the Windows or Linux account that runs Rightview open the data folder.
- An admin can't open documents, but could reset a person's password and sign in as them. The reset is in the audit log.
- Anyone who can edit the rules file, or create accounts, can give themselves access.
- The audit log records accepted questions as submitted, and admins can read them.
- Only admins can read, export or clear the audit log. Clearing it leaves an entry with the admin's name and the number of deleted entries.
- File names are unique within each folder, and folder paths are unique. Someone who can add files can therefore learn that a file name or folder path is already taken, even if they can't see that file or folder. They don't learn what is in it or who can read it.
- If a folder can't be deleted because it holds a file you can't see, the refusal shows that something is in there.
- The network connection is plain HTTP, without encryption.
- Five wrong passwords lock a username for 60 seconds, so anyone on the network can briefly lock someone out.
- Keep Ollama's debug logging off. It can record questions and document text.

**Answers**

- Answers come from an AI model and can be wrong. Check the source.
- In our manual test runs, which are not recorded in this repository, the model gave the wrong total for the Kalyani Bearings purchase order in the demo: the subtotal (Rs. 1,09,600) instead of the total with GST (Rs. 1,29,328).
- Each question is answered on its own. Follow-up questions don't see earlier ones.
- Answers are written one at a time. Four more questions can wait, for up to five minutes each. Rightview says it is busy when the queue is full or a wait expires.
- Only PDFs with real text work. Scanned PDFs and PDFs that need a password can't be read.
- Rightview is made and tested for English. A question can have up to 500 characters.
- The model sees only a few short excerpts, three by default. Long lists, totals over many files and summaries of a whole document can be incomplete.
- If two files disagree, the answer may give only one value, especially when their names differ.
- Text inside a document can mislead the model. Rightview still sends only excerpts from files the person may read.

**Files and setup**

- One installation is for one company.
- There is no built-in backup. Stop Rightview and copy the data folder.
- File operations and access checks can wait while an uploaded file is being indexed.
- A delete can remove a file that someone replaced while the confirmation was open.
- Who can read a folder from the rules file is changed by editing that file, not in the app. Then the admin reloads the rules on the Access page.
- There is no setup for a first admin outside the demo. The demo script creates the first accounts.
- After a catalog upgrade, older versions may be unable to open the data folder. Keep a backup before you update.

## Tests

Activate the virtual environment first (step 3).

```powershell
python -m pytest -q -n auto
cd frontend
npm test
```

These tests don't need Ollama. [GitHub Actions](.github/workflows/tests.yml) runs them on Windows and Linux, with browser tests on Linux, after every push that changes code or tests.

## How Codex was used

Rightview was made for the Build with Codex challenge. Codex worked from [AGENTS.md](AGENTS.md), which sets the stack, the security rules and how each change is tested. Decisions are recorded in [docs/decisions.md](docs/decisions.md) so that later tasks follow them.

The [Codex evidence pack](docs/codex-evidence/Rightview_Codex_Evidence_Pack.pdf) records the work done with Codex, with a timeline, usage figures and the full exported chats.

Codex built most of the app. I used Claude to plan the work, help with the design and check results. Claude also wrote part of the code in [PR #17](https://github.com/Vishal150494/Rightview/pull/17), mainly user management, audit export, main folders, bulk delete and some answer rules. Codex applied and tested it. Claude's other commits are mostly small test and CI fixes.

Some examples:

| Stage | What Codex did | See |
| --- | --- | --- |
| Build | Added the private chat history, which checks access again each time an old answer is opened | [419aa72](https://github.com/Vishal150494/Rightview/commit/419aa72) |
| Audit | Checked the whole repository without changing it, using the Ponytail plugin, then fixed seven of the problems it found and added tests | [83d2526](https://github.com/Vishal150494/Rightview/commit/83d2526) |
| Review | Found with `/review` that a waiting question from a removed account could use the files of a new account with the same username, then fixed it and added a test | [288a158](https://github.com/Vishal150494/Rightview/commit/288a158) |
| Automate | Wrote a skill that checks new changes on `main` for access leaks. Its first run found no leak, but two limits that were missing from this README | [check-access](.agents/skills/check-access/SKILL.md) |
| Document | Checked this README with two subagents: one compared it with the code, the other followed the setup as a first-time user. A skill repeats the check | [check-readme](.agents/skills/check-readme/SKILL.md) |
| Release | Wrote the script that builds the release zip, and its tests | [build_release.py](scripts/build_release.py) |

## License

[MIT](LICENSE)
