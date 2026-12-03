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

## Confirmed rules (were defaults in the specs)

- S1: a file in an unmapped folder is visible to nobody until mapped.
- S2: an override stays with the file when it moves.
- S4: "my" questions never use another employee's personal folder, even for HR.
- S5: the Admin role gets answers under the same rules; admin is not automatically HR.
- S6: the audit log keeps questions and file names, not answer text.
- S6: log entries stay until the admin clears them.
- S7: folder rules are edited in a settings file for the MVP.
- S8: the leak report runs on demo data; customer test questions come later.
- S9: cloud models are off by default, and embeddings always stay local.

## Known limits (accepted for the contest)

- Many people asking at once on a CPU-only machine (D21).
- IT staff with access to the server's disk can open stored files. Encrypting stored files comes after the contest.
