---
name: check-access
description: Check new changes on Rightview's main for access leaks. This is not a general code review.
---

# Check Rightview's access rules

Report only. Change no repository files, and never commit, push, open issues or fix anything. `git fetch origin` is allowed. Keep any test data outside the repository.
Never open the repository's `.env` or data folder, and never print a password or secret. If code contains a secret, give only its `file:line`.

1. Find what is new.
   - Run `git fetch origin`. If it fails, use the local `origin/main` and disclose the failed fetch. Resolve `origin/main` to a full commit ID and use that snapshot throughout.
   - Choose the first available starting commit in order:
     1. The commit in the request, as in `$check-access since 25b1dd8`.
     2. The commit in the last `Checked up to:` line in this chat.
     3. The newest `v*` release tag reachable from `origin/main`.
   - Skip missing or unresolvable candidates. If a candidate is outside `origin/main`'s history, report it and try the next one. If no candidate is usable, ask for a starting commit and mark all checks as not run. Never guess a date or number of days.
   - Cover the whole range after the starting commit through the target, including commits outside pull requests. If there are no new commits, say so, skip steps 2–4, and report the target as checked up to.

2. Look for leaks.
   - Read the range diff and inspect changed paths and their callers at the pinned commit, using Git objects instead of the working folder. Account for all commits in the range, including changes hidden by the final diff.
   - Check who can see text, file or folder names, counts, people or answers. Cover at least:
     - Folder rules, single-file access, “my” questions, and users removed and recreated with the same username.
     - Search, citations, streamed answers and saved history, including access changes while waiting or answering.
     - Uploads, moves and file search.
     - Error messages, logs and refusals that distinguish forbidden items from missing ones.
     - Admin accounts, which may never read file contents.
   - Read `docs/decisions.md` and `docs/specs.md` at the pinned commit. Report code that breaks them and omit choices they explain.
   - Check suspected leaks with defensive access-control tests using made-up data in a temporary folder outside the repository. Otherwise mark the finding “read, not reproduced”.

3. Run the tests.
   - First run `git diff --stat origin/main -- . ":(exclude).agents"`. If it prints anything or fails, or if `origin/main` no longer matches the pinned commit, mark the tests as not run. Never switch branches.
   - Run the full suite with `python -m pytest -q -n auto` using the project virtual environment. On Windows run `.\.venv\Scripts\python.exe -m pytest -q -n auto` from the repository root.
   - If `frontend/` changed in the range, run `npm test` in `frontend` with Node 24. If Windows breaks the npm launcher on `&` in the checkout path and the test script is `vitest run`, run `node .\node_modules\vitest\vitest.mjs run` there.
   - Run the suites one after the other, never at the same time. If a frontend test fails on a time limit, run that file once more on its own and report both results.
   - Record the result and counts for each suite that ran. Mark tests the sandbox blocked as “not run”. Count neither a pass nor a Rightview problem for them.

4. If `README.md` changed since the starting commit, run `$check-readme` for the pinned version and add its findings. If it cannot check that version, report the check as not run.

5. Report.
   - List problems only, worst first. Give each finding's `file:line`, who could see what, how it was confirmed, and a suggested fix.
   - If the review was complete and found nothing, say “No problems found” with the checked range and test counts.
   - Always list everything that was not run or not checked, with reasons. Say “None” if everything was covered.
   - End with `Checked up to: <full commit id>`. Use the pinned target only if step 2 covered the whole range or there were no new commits. Otherwise repeat the resolved starting commit. If none was usable, end with `Checked up to: unavailable`.
