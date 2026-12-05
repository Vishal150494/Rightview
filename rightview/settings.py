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
