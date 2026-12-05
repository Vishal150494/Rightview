from contextlib import ExitStack, asynccontextmanager

from fastapi import FastAPI

from . import access, index
from .instance import instance_lock
from .lock import shared_lock
from .reconcile import reconcile
from .settings import load_settings


def create_app(users, embedder, rules_path):
    @asynccontextmanager
    async def lifespan(app):
        with ExitStack() as lifetime:
            with shared_lock:
                settings = load_settings()
                lifetime.enter_context(instance_lock(settings.data_dir))
                access.load_rules(rules_path, users)
                index.check_dimension(embedder.dimension)
                app.state.reconcile_report = reconcile(embedder)
            yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    return app
