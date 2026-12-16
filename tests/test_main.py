import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from rightview import __main__
from rightview.answer_queue import AnswerQueue


@pytest.mark.parametrize("interrupt", [False, True])
def test_main_bounds_graceful_shutdown(monkeypatch, interrupt):
    app = SimpleNamespace(state=SimpleNamespace(startup=lambda config: nullcontext()))
    monkeypatch.setattr(__main__.settings, "load_settings", lambda: SimpleNamespace(embedder="fake"))
    monkeypatch.setattr(__main__, "create_app", lambda *args: app)
    monkeypatch.setenv("RIGHTVIEW_PORT", "8000")
    def run(server):
        assert server.config.timeout_graceful_shutdown == 5
        assert server.config.lifespan == "off"
        server.started = True
        if interrupt:
            raise KeyboardInterrupt

    run_server = Mock(side_effect=run)
    monkeypatch.setattr(__main__._Server, "run", lambda server: run_server(server))

    __main__.main()

    run_server.assert_called_once()


def test_server_signals_queue_before_uvicorn_shutdown(monkeypatch, caplog):
    queue = AnswerQueue()
    checks = SimpleNamespace(stop_running=AsyncMock())
    app = SimpleNamespace(state=SimpleNamespace(answer_queue=queue, leak_checks=checks))
    server = __main__._Server(__main__.uvicorn.Config(app))
    parent_shutdown = Mock()

    async def shutdown(parent, sockets=None):
        assert parent is server and sockets == []
        assert queue.closed
        checks.stop_running.assert_awaited_once()
        parent_shutdown(parent, sockets=sockets)

    monkeypatch.setattr(__main__.uvicorn.Server, "shutdown", shutdown)
    with caplog.at_level("INFO", logger="rightview"):
        asyncio.run(server.shutdown(sockets=[]))
    parent_shutdown.assert_called_once_with(server, sockets=[])
    assert [record.message for record in caplog.records] == ["Stopping: ended 0 open questions"]
