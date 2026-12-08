import json
import os
import subprocess
import sys
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "export_openapi.py"


def test_exports_schema_without_starting_app_or_creating_data(tmp_path):
    output = tmp_path / "schema.json"
    env = {key: value for key, value in os.environ.items() if not key.startswith("RIGHTVIEW_")}
    subprocess.run([sys.executable, str(SCRIPT), str(output)], cwd=tmp_path, env=env,
                   check=True, capture_output=True, text=True)

    schema = json.loads(output.read_text(encoding="utf-8"))
    assert "/api/ask/stream" in schema["paths"]
    assert "/api/login" in schema["paths"]
    assert output.read_bytes().endswith(b"\n")
    assert not (tmp_path / "data").exists()
