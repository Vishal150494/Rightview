from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

from rightview import __main__


def test_main_bounds_graceful_shutdown(monkeypatch):
    app = SimpleNamespace(state=SimpleNamespace(startup=lambda config: nullcontext()))
    monkeypatch.setattr(__main__.settings, "load_settings", lambda: SimpleNamespace(embedder="fake"))
    monkeypatch.setattr(__main__, "create_app", lambda *args: app)
    monkeypatch.setenv("RIGHTVIEW_PORT", "8000")
    run = Mock()
    monkeypatch.setattr(__main__.uvicorn, "run", run)

    __main__.main()

    run.assert_called_once()
    assert run.call_args.kwargs["timeout_graceful_shutdown"] == 5
