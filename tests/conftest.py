import secrets

import pytest


@pytest.fixture
def credentials(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RIGHTVIEW_DATA_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("RIGHTVIEW_SESSION_SECRET", secrets.token_urlsafe(32))
    monkeypatch.setenv("RIGHTVIEW_DEMO_PASSWORD", secrets.token_urlsafe())


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if report.failed and "credentials" in item.fixturenames and call.excinfo:
        # App frames can expose arguments even when the test only asserts a boolean.
        entry = call.excinfo.traceback[-1]
        report.longrepr = f"{entry.path}:{entry.lineno + 1} in {entry.name}\n{call.excinfo.typename}"
        report.sections.clear()
    return report


def pytest_addoption(parser):
    parser.addoption("--ollama", action="store_true", help="Run tests using local Ollama")


def pytest_configure(config):
    config.addinivalue_line("markers", "ollama: requires local Ollama and nomic-embed-text")


def pytest_runtest_setup(item):
    if item.get_closest_marker("ollama") and not item.config.getoption("--ollama"):
        pytest.skip("Pass --ollama to run the local model test")
