"""docs/decisions.md keeps one table row per decision."""
import re
from pathlib import Path


def test_every_decision_is_its_own_table_row():
    lines = (Path(__file__).resolve().parents[1] / "docs" / "decisions.md").read_text(encoding="utf-8").splitlines()
    rows = [line for line in lines if re.match(r"\| D\d+ \|", line)]
    numbers = [int(re.match(r"\| D(\d+) \|", line).group(1)) for line in rows]
    # Increasing and unique (D57 was never used), with every new decision present.
    assert numbers == sorted(set(numbers)) and set(range(82, 88)) <= set(numbers)
    for line in rows:
        assert "|| D" not in line, line[:12]
        assert line.endswith(" |") and line.count("|") == 5, line[:12]
