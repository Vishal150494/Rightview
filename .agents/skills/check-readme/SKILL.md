---
name: check-readme
description: Check Rightview's README against the code; not for writing other documents.
---

# Check Rightview's README

Make no changes to files. Never open the repository's own `.env` or data folder, and never print a password or secret.

1. List every command, setting, default, path, username, number, error text and statement about behaviour in `README.md`.
2. Find proof for each in code, config, tests or `docs/`, with `file:line` references. An older README sentence is not proof.
3. Check relative links and images exist, and compare the settings table with `.env.example` and `rightview/settings.py`.
4. Compare known limits with `docs/decisions.md` and identify important missing limits.
5. Run the documented setup in a new temporary folder outside the repository, using only that folder's own settings and data.
6. Report only wrong, unproven or missing items, each with a suggested correction.
