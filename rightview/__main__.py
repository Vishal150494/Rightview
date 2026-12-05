import os
import sys
from pathlib import Path

import uvicorn

from .embeddings import FakeEmbedder, OllamaEmbedder
from .server import create_app
from .settings import load_settings, session_secret


def main():
    if not Path(".env").is_file():
        print(".env was not found. Run from the project folder.", file=sys.stderr)
    try:
        settings = load_settings()
        session_secret()
        port = int(os.environ.get("RIGHTVIEW_PORT") or "8000")
        if not 1 <= port <= 65535:
            raise ValueError("RIGHTVIEW_PORT must be between 1 and 65535")
    except ValueError as error:
        raise SystemExit(str(error)) from None

    embedder = FakeEmbedder() if settings.embedder == "fake" else OllamaEmbedder()
    app = create_app(embedder, Path("config/folder_rules.yaml"))
    uvicorn.run(app, host=os.environ.get("RIGHTVIEW_HOST") or "127.0.0.1", port=port, workers=1)


if __name__ == "__main__":
    main()
