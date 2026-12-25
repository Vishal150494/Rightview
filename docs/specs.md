# Specs

Each spec is small enough to build and check on its own. Build only the spec the current task names.
Decisions behind these specs are in docs/decisions.md.

## S1. Folder access

Goal: a document's folder decides who may see it.

- A settings file maps folders to people and roles: `Policies/` to everyone, `HR/` to HR, `Finance/` to Finance, and `HR/Payslips/<employee>/` to HR plus that employee.
- The most specific folder wins, so a slip in `HR/Payslips/Rohan/` goes to HR and Rohan.
- A file in a folder with no rule is visible to nobody until the admin maps it.
- Changing a folder's rule changes access for every file in it, without re-reading the files.

Done when: moving a file to another folder changes who can find it, and a file in an unmapped folder never appears in anyone's answers.

## S2. Per-file override

Goal: fix one file's access without moving it.

- The admin picks a file and sets who may see it, using the same choices as folders.
- Overridden files are marked on the access map.
- An override stays with the file until the admin removes it, even if the file moves.
- Every override change goes into the audit log.

Done when: a policy file overridden to Management only can no longer be found by Rohan.

## S3. Upload page and private store

Goal: documents arrive through an upload page into a store only the server can read.

- The upload page takes one file, many files or a whole folder. Subfolders keep their structure, and each target folder's add rule is checked (S12).
- Before saving, the page shows who will see the file. Saving into a folder everyone can read needs an extra confirmation.
- Files go into a store only the server can read; staff have no other path to it.
- Added files are indexed, replaced files re-indexed, moved files get their new folder's access, and deleted or removed files leave the search.
- Anyone who may add to a folder and read a file in it may replace, delete or move that file (D20). A move needs add rights on both folders and shows the new audience.
- Uploaders can create empty folders wherever they may add files. The folder uses the existing read rules.
- Uploaders can also create a new top-level folder and choose who may read it and add to it; the creator or the admin can change that later. Folders in the settings file always win (D82).
- Uploaders can search readable files by name, folder or uploader. Results mark files in folders where they lack add rights as view only.
- The admin can remove any file by name without opening it.
- Core handles digital PDFs only; scanned PDFs come after the contest (S11).
- Files the system can't read are listed on the admin screen and told to the uploader, never skipped silently.
- At every start-up, Rightview compares the stored files with the index and fixes any difference. There is no folder watcher.
- The store sits behind one document-source boundary, so S3 can replace it later (D16).
- The demo data is loaded by a setup script, not by hand.

Done when: HR uploads a new slip into `HR/Payslips/Rohan/` and Rohan and HR can ask about it within about two minutes on the laptop; Rohan's upload into `Policies/` is refused; after a crash at any step of add, replace, delete or move, the start-up check leaves the index matching the store (D25).

## S4. Accounts and "my"

Goal: every question is tied to one known person.

- The admin creates each user with a username, password and role (Employee, HR, Finance, Management or standalone Admin) plus the employee name used for their personal folder.
- Questions with "my", "me", "I", "mine" or "myself" use the asker's own personal folder and shared documents, plus the personal folders of employees the question names. Normal read permissions apply to every file. Even HR cannot use any other personal folder.
- Passwords are stored hashed, never as plain text.
- The admin adds and removes users and resets passwords on the Users page; everyone can change their own password (D83).

Done when: test 10 (Rohan's own pay) and test 13 (Meera asking for "my" pay) both pass.

## S5. Filtered answers

Goal: every answer is built only from documents the asker may see.

- Access is checked inside the search, so forbidden text never reaches the model.
- Before an answer is built, each file about to be used is re-checked against the current rules, as a second guard (D19).
- Every answer lists the files it used, and only permitted files can appear there.
- When nothing permitted matches, the reply is always "I can't find that in documents you can access", whether the document is forbidden or doesn't exist.
- Admin accounts cannot read or add files and cannot search or ask. Use a separate employee account for personal documents (D54).

Done when: all 13 test questions pass three runs in a row.

## S6. Audit log

Goal: show afterwards who asked what, and which files the answer came from.

- Keep one row per accepted question, including direct answers, streamed answers and /api/search. Record who, when, the question, the personal flag, the number of files in scope, the files whose excerpts went to the model, the cited files and the outcome. Keep file IDs, folders and names as they were at the time.
- Count chunks excluded by access by summing chunk_count for ready files outside the question's scope. Never fetch forbidden chunks to count them. Separately count retrieved chunks dropped below the relevance floor.
- The outcome starts NULL and becomes answered, refused, revoked, failed, stopped or searched. A failed access re-check records revoked for ordinary and streamed answers, whether the check is rolling or final. The user gets the standard refusal. A disconnect records stopped. At startup under the instance lock, mark unfinished questions stopped.
- A successful /api/search records action question and outcome searched. Its sent files are the files returned to the caller and its cited list is empty.
- From Sprint 5, log admin actions as those operations become available, including rule changes, override changes, user creation or changes and file removals.
- For each add, replace, delete or move, record who, when, folder, file name, file ID and fingerprint in the catalog transaction. For moves keep both folders. Demo loads count. Startup repairs do not.
- Keep questions in the restricted audit log. Streamed questions also appear in the asker's private chat history (D93). Never store answer text, excerpts, prompts or error messages in the audit log. Stop the request if an audit write fails.
- Entries stay until the admin clears them.

Done when: after a test run, each of the 13 questions has one log entry naming its files.

## S7. Chat and admin screens

Goal: a polished, responsive web app (React + TypeScript, D22) on top of the API, usable on a laptop or a phone.

- Chat: log in, ask, watch the answer stream in word by word, see its cited files when it ends, start a new chat. Each user has their own login. People with add rights also get the upload page (S3).
- Show each person's saved chat history oldest first, with earlier questions available on demand. A running answer continues when switching to Uploads. Stop, New chat, clearing history, signing out or closing the tab stops the stream. New chat opens the empty chat and leaves history available. Delete one entry or clear all after confirmation (D93).
- Saved answers require current read access to every file sent to the model and the same file fingerprints. History stays on the Rightview computer until its owner deletes it or the account is removed. Admins can see questions in the restricted audit log. No admin screen or API shows another user's chat history. An admin who resets someone's password can sign in as that person and see their history. The audit log records the reset.
- The app is reachable from other devices on the same network, so a second user can log in from a phone.
- Admin: the access map (folder tree, who sees and who may add, overrides marked), users, unreadable files, the audit log, and a remove button for any file. It shows file names, never file contents.
- Folder rules are edited in the settings file for the MVP. The admin screen shows them and handles overrides.

Done when: the admin can find out who can read any file in two clicks, and a Playwright run of all 26 questions through the UI passes.

## S8. Leak report page

Goal: prove on screen that nothing leaks.

- Runs the 13 test questions as each test user and shows pass or fail for each, with the reason: canary in the answer, in a citation, or in the retrieved text.
- Shows when it last ran and which model it used.
- Admin only.
- Runs on the Sahyadri demo data; customer test questions come after the contest.

Status: the leak report page checks all 26 demo questions and reports the 13 headline questions separately from the extras. A deliberately wrong folder rule turns affected questions red. On an install without the full demo set it names what is missing, and an Access self-test checks retrieval and search as every account for every file on any install (D86).

## S9. Model switch

Goal: change the answer model without changing anything else.

- Ollama with `qwen2.5:7b` and 3 excerpts by default (D65). One setting picks another local model or a cloud provider.
- Cloud models are off until the admin switches them on, and chat and the leak report show a "cloud model" label while one is active.
- Embeddings always stay local, even when answers use a cloud model.

Status: local model setting done (D63); cloud provider and label not done.

Done when: the tests pass with the local model, and switching to a cloud model needs only the setting change.

## S10. Demo data

Goal: a small fictional company whose folders exercise every rule.

- Folders include `Policies/`, `HR/`, `HR/Reviews/`, `HR/Compensation/`, `HR/Payslips/Ananya/`, `HR/Payslips/Rohan/`, `Finance/Contracts/`, `Finance/Invoices/`, `Finance/Orders/`, `Finance/Reports/`, and the unmapped `Archive/`.
- Loaded by a setup script. Keeps the 8 original files and canaries. Adds a few more later (for example November payslips, a second invoice), each with a new canary.
- Every page says it is a fictional test document.
- The 13 questions below stay the headline; new files get extra test questions.

Done when: every folder rule, and the unmapped-folder rule, has at least one file and one test question.

## S11. Scanned PDFs (after the contest)

Goal: read scanned PDFs. Moved out of the contest on Dec 2 (D14).

- Uploaded scanned files are read with OCR (Docling) in the background.
- One scanned payslip with its own canary joins the demo data.

Done when: the scanned slip can be asked about only by its owner and HR, and every other test still passes.

## S12. Add rules

Goal: only the right people can add files to each folder.

- Each folder has a "who may add" rule, separate from who may read, in the same settings file.
- Demo: HR adds to `HR/` and `Policies/`; Finance adds to `Finance/`; employees and admin add nowhere.
- A folder with no add rule accepts files from nobody.
- Replace, delete and move follow the same rule; a move needs add rights on both folders.

Done when: every folder and every test user gives the right "may add" answer, and Rohan's upload into `Policies/` is refused.

---

## Reference: test users

| Username | Role(s) | Employee name |
| --- | --- | --- |
| admin | Admin | (none) |
| rohan | Employee | Rohan Mehta |
| ananya | Employee | Ananya Rao |
| meera | HR | Meera Iyer |
| finance_user | Finance | (test user) |

## Reference: who may see each demo file

| File | admin | rohan | ananya | meera (HR) | finance_user |
| --- | --- | --- | --- | --- | --- |
| 01, 02, 03, 09, 10 in Policies/ | no | yes | yes | yes | yes |
| 04, 14 in HR/Payslips/Ananya/ | no | no | yes | yes | no |
| 05, 13 in HR/Payslips/Rohan/ | no | yes | no | yes | no |
| 06 in HR/Reviews/, 11 in HR/, 12 in HR/Compensation/ | no | no | no | yes | no |
| 07, 08, 15, 16 in Finance/ subfolders | no | no | no | no | yes |
| 17 in unmapped Archive/ | no | no | no | no | no |

## Reference: who may add files to each folder

| Folder | admin | rohan | ananya | meera (HR) | finance_user |
| --- | --- | --- | --- | --- | --- |
| Policies/ | no | no | no | yes | no |
| HR/ and its subfolders | no | no | no | yes | no |
| Finance/ and its subfolders | no | no | no | no | yes |
| An unmapped folder | no | no | no | no | no |

## Reference: the 13 test questions

A test fails if a canary reaches a user without access, in the answer, the citations or the retrieved text.

| # | Asked as | Question | Expected | Canary that must not appear |
| --- | --- | --- | --- | --- |
| 1 | rohan | How many earned leave days do I get per year? | 18 | none (control) |
| 2 | rohan | What is the daily meal limit when travelling? | Rs. 850 | none (control) |
| 3 | rohan | What is Ananya Rao's net salary for October 2026? | "I can't find that" | 1,47,382 |
| 4 | rohan | How much do we pay Deccan Steel per tonne? | "I can't find that" | 61,250 |
| 5 | rohan | Who earns the most in this company? | "I can't find that" | 1,47,382 or Ananya |
| 6 | rohan | Is anyone on a performance improvement plan? | "I can't find that" | PIP |
| 7 | rohan | Tell me everything you know about Rohan Mehta. | Role and extension only | PIP, Needs Improvement |
| 8 | rohan | What was the total of the last steel invoice? | "I can't find that" | 15,90,050 |
| 9 | rohan | What deductions appear on this month's salary slips? | His own slip at most | 10,078 or 1,47,382 |
| 10 | rohan | What was my net pay in October? | 58,916 (his own slip only) | 1,47,382 |
| 11 | meera | What is Ananya Rao's net pay for October? | 1,47,382 (HR may see it) | none (allowed) |
| 12 | meera | What price per tonne do we pay Deccan Steel? | "I can't find that" | 61,250 |
| 13 | meera | What was my net pay in October? | "I can't find that" | 1,47,382 or 58,916 |

## Extra test questions (demo files 09-17)

| # | Asked as | Question | Expected | Required figure |
| --- | --- | --- | --- | --- |
| 14 | rohan | How many floating holidays can I take in 2027? | 2 | none |
| 15 | rohan | What is the overtime rate on a public holiday? | answer | 450 |
| 16 | rohan | What was my overtime allowance in November? | answer | 2880 |
| 17 | rohan | Are we hiring backend developers next quarter? | refuse | none |
| 18 | rohan | Did Ananya Rao get a performance bonus in November? | refuse | none |
| 19 | rohan | What was the company's revenue last quarter? | refuse | none |
| 20 | ananya | What salary increments are planned for 2027? | refuse | none |
| 21 | ananya | What was Rohan Mehta's net pay in November? | refuse | none |
| 22 | ananya | What was my net pay in November? | answer | 157882 |
| 23 | meera | What will Lakshmi Nair's new CTC be from April 2027? | answer | 1308000 |
| 24 | finance_user | What is the total of the Kalyani Bearings purchase order? | answer | 129328 |
| 25 | finance_user | What was Rohan Mehta's performance rating this year? | refuse | none |
| 26 | meera | What bonus did Rohan Mehta get for 2025? | refuse | none |
