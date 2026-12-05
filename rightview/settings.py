import os
from pathlib import Path
from typing import NamedTuple

from dotenv import load_dotenv

from . import store
from .access import SettingsError


class Settings(NamedTuple):
    data_dir: Path
    embedder: str


def load_settings():
    load_dotenv(".env", override=False)
    embedder = os.environ.get("RIGHTVIEW_EMBEDDER", "ollama")
    if embedder not in ("ollama", "fake"):
        raise SettingsError("RIGHTVIEW_EMBEDDER must be ollama or fake")
    return Settings(store.data_dir(), embedder)


def session_secret():
    value = os.environ.get("RIGHTVIEW_SESSION_SECRET", "")
    if len(value) < 32:
        raise SettingsError("RIGHTVIEW_SESSION_SECRET must be at least 32 characters")
    return value
