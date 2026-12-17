import logging
import os
import sys
import traceback
from contextlib import ExitStack
from pathlib import Path

import uvicorn

from . import access, accounts, index, settings, store
from .embeddings import EmbeddingError, FakeEmbedder, OllamaEmbedder
from .instance import InstanceBusy
from .models import FakeModel, OllamaModel, quote_first
from .server import create_app


class _Server(uvicorn.Server):
    async def shutdown(self, sockets=None):
        queue = self.config.app.state.answer_queue
        if not queue.closed:
            count = queue.close()
            logging.getLogger("rightview").info("Stopping: ended %d open questions", count)
        try:
            await self.config.app.state.leak_checks.stop_running()
        except store.AuditError:
            logging.getLogger("rightview").error(store.AUDIT_FAILURE)
        await super().shutdown(sockets=sockets)


def _path_only(record):
    # Uvicorn includes the query string in the third access log argument.
    if not isinstance(record.args, tuple) or len(record.args) != 5:
        return True
    client, method, target, version, status = record.args
    record.args = (client, method, target.partition("?")[0], version, status)
    return True


def _stop(message):
    print(f"Rightview did not start: {message}", file=sys.stderr)
    raise SystemExit(1)


def _settings_hint(error):
    if str(error).startswith("RIGHTVIEW_SESSION_SECRET"):
        return "Set RIGHTVIEW_SESSION_SECRET to at least 32 characters in .env in the project folder."
    if str(error).startswith("RIGHTVIEW_EMBEDDER"):
        return "Set RIGHTVIEW_EMBEDDER to ollama or fake in .env."
    if str(error).startswith("RIGHTVIEW_MAX_UPLOAD_MB"):
        return str(error)
    if str(error).startswith("No user accounts"):
        return "No user accounts. For the demo only, run python -m scripts.setup_demo."
    return "Check config/folder_rules.yaml and the accounts. Run from the project folder containing .env."


def main():
    logging.basicConfig(format="%(message)s")
    logging.getLogger("rightview").setLevel(logging.INFO)
    for name in ("httpx", "httpcore", "ollama"):
        logging.getLogger(name).setLevel(logging.WARNING)
    # Parser diagnostics can contain raw document bytes.
    logging.getLogger("pypdf").setLevel(logging.CRITICAL + 1)
    logging.getLogger("uvicorn.access").addFilter(_path_only)

    with ExitStack() as lifetime:
        try:
            config = settings.load_settings()
            try:
                port = int(os.environ.get("RIGHTVIEW_PORT") or "8000")
            except ValueError:
                port = 0
            if not 1 <= port <= 65535:
                _stop("Set RIGHTVIEW_PORT to a number between 1 and 65535.")

            if config.embedder == "fake":
                embedder, model = FakeEmbedder(), FakeModel(quote_first, record=False)
            else:
                embedder, model = OllamaEmbedder(), OllamaModel(model=config.model)
            app = create_app(embedder, Path("config/folder_rules.yaml"), model)
            lifetime.enter_context(app.state.startup(config))
        except (access.SettingsError, settings.SettingsError) as error:
            _stop(_settings_hint(error))
        except (store.StoreError, accounts.AccountsError) as error:
            if str(error) in ("Catalog could not be opened", "Accounts database could not be opened"):
                _stop(f"{error}. Check that the data folder exists and isn't locked by another "
                      "program such as backup or antivirus software, then start again. "
                      "Don't restore from a backup for this.")
            if str(error) in ("Invalid accounts database", "Invalid Rightview catalog", "Missing Rightview catalog"):
                _stop(f"{error}. Restore data/ from a backup or ask support.")
            _stop("Database operation failed. Ask support.")
        except index.DimensionMismatch:
            _stop("The index uses a different embedding size. For demo data only, delete the data "
                  "folder and run python -m scripts.setup_demo again. For a real store, rebuild "
                  "the index without deleting the data folder.")
        except EmbeddingError:
            _stop("Check that Ollama is running and nomic-embed-text is installed.")
        except InstanceBusy:
            _stop("Another Rightview process is using this data folder. Stop it before starting again.")
        except Exception as error:
            # Keep stack locations for debugging without source lines, locals or exception text.
            print("Traceback (most recent call last):", file=sys.stderr)
            for frame, line in traceback.walk_tb(error.__traceback__):
                print(f'  File "{frame.f_code.co_filename}", line {line}, in {frame.f_code.co_name}', file=sys.stderr)
            print(type(error).__name__, file=sys.stderr)
            raise SystemExit(1) from None

        # A Windows proactor socket reset can leave wait_closed() stuck.
        server = _Server(uvicorn.Config(app, host=os.environ.get("RIGHTVIEW_HOST") or "127.0.0.1",
                                       port=port, workers=1, lifespan="off", timeout_graceful_shutdown=5))
        try:
            server.run()
        except KeyboardInterrupt:
            pass  # Uvicorn replays Ctrl+C after its shutdown finishes.
        if not server.started:
            raise SystemExit(uvicorn.config.STARTUP_FAILURE)


if __name__ == "__main__":
    main()
