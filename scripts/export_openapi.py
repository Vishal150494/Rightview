import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from rightview.embeddings import FakeEmbedder  # noqa: E402
from rightview.models import FakeModel  # noqa: E402
from rightview.server import create_app  # noqa: E402


def main():
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "frontend" / "openapi.json"
    app = create_app(FakeEmbedder(), ROOT / "config" / "folder_rules.yaml",
                     FakeModel(None, record=False))
    output.write_text(json.dumps(app.openapi(), sort_keys=True, indent=2, ensure_ascii=False) + "\n",
                      encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
