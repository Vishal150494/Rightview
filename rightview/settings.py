import os
from pathlib import Path
from typing import NamedTuple

from dotenv import load_dotenv

from . import store
from .access import SettingsError


class Settings(NamedTuple):
    data_dir: Path
    embedder: str
    max_upload_bytes: int
    model: str
    excerpts: int


def load_settings():
    load_dotenv(".env", override=False)
    model = os.environ.get("RIGHTVIEW_MODEL") or "qwen2.5:7b"
    if len(model) > 100 or any(char.isspace() or not char.isprintable() for char in model):
        raise SettingsError("RIGHTVIEW_MODEL must be an Ollama model name")
    embedder = os.environ.get("RIGHTVIEW_EMBEDDER") or "ollama"
    if embedder not in ("ollama", "fake"):
        raise SettingsError("RIGHTVIEW_EMBEDDER must be ollama or fake")
    try:
        max_upload_mb = int(os.environ.get("RIGHTVIEW_MAX_UPLOAD_MB") or "25")
    except ValueError:
        max_upload_mb = 0
    if max_upload_mb < 1:
        raise SettingsError("RIGHTVIEW_MAX_UPLOAD_MB must be a positive whole number")
    excerpts = os.environ.get("RIGHTVIEW_EXCERPTS") or "3"
    if excerpts not in {"1", "2", "3", "4", "5"}:
        raise SettingsError("RIGHTVIEW_EXCERPTS must be a whole number from 1 to 5")
    return Settings(store.data_dir(), embedder, max_upload_mb * 1024 * 1024, model, int(excerpts))


def session_secret():
    value = os.environ.get("RIGHTVIEW_SESSION_SECRET", "")
    if len(value) < 32:
        raise SettingsError("RIGHTVIEW_SESSION_SECRET must be at least 32 characters")
    return value
