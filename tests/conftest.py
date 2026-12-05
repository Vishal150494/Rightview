import pytest


def pytest_addoption(parser):
    parser.addoption("--ollama", action="store_true", help="Run tests using local Ollama")


def pytest_configure(config):
    config.addinivalue_line("markers", "ollama: requires local Ollama and nomic-embed-text")


def pytest_runtest_setup(item):
    if item.get_closest_marker("ollama") and not item.config.getoption("--ollama"):
        pytest.skip("Pass --ollama to run the local model test")
