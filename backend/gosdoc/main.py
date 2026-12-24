"""Точка входа API: uvicorn gosdoc.main:app"""

from importlib.metadata import version

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from gosdoc.api import admin, auth, files, internal, status
from gosdoc.core.config import get_settings
from gosdoc.core.health import CRITICAL, check_dependencies
from gosdoc.core.logging import setup_logging
from gosdoc.docs_check import api as docs_check
from gosdoc.letters import api as letters
from gosdoc.rck import api as rck
from gosdoc.tables import api as tables


def create_app() -> FastAPI:
    s = get_settings()
    setup_logging(s.log_level)
    app = FastAPI(
        title="ГосДок Ассистент",
        version=version("gosdoc"),
        # Документация API — только вне прода; ресурсы Swagger UI грузятся с CDN.
        docs_url=None,
        redoc_url=None,
        openapi_url=None if s.environment == "prod" else "/api/openapi.json",
    )
    routers = (
        auth.router,
        admin.router,
        files.router,
        status.router,
        tables.router,
        letters.router,
        letters.blanks_router,
        docs_check.router,
        docs_check.npa_router,
        rck.router,
        internal.router,
    )
    for r in routers:
        app.include_router(r)

    @app.get("/health/live", include_in_schema=False)
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    def ready() -> JSONResponse:
        deps = check_dependencies(s)
        ok = all(deps[name] == "ok" for name in CRITICAL)
        return JSONResponse({"ready": ok, "dependencies": deps}, status_code=200 if ok else 503)

    return app


app = create_app()
