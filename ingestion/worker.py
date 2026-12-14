"""Eventarc worker for Cloud Storage object-finalized events (spec §11.3).

Receives CloudEvents in binary content mode on `POST /events`. Only
`ingest/<run>/manifest.json` in the configured bucket starts a run; every
other object is acknowledged and ignored. The run happens inside the request,
so a 2xx is only returned once its outcome is recorded:

    uv run python -m ingestion.worker
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import FastAPI, Header, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ingestion.load import Settings, manifest_run
from ingestion.process import process
from ingestion.runs import ObjectRef
from observability import log_event, setup_logging

logger = logging.getLogger("civic.ingest")

FINALIZED = "google.cloud.storage.object.v1.finalized"


class StorageObjectData(BaseModel):
    model_config = ConfigDict(extra="ignore")

    bucket: Annotated[str, Field(min_length=3, max_length=222)]
    name: Annotated[str, Field(min_length=1, max_length=1024)]
    generation: Annotated[str, Field(pattern=r"^[0-9]{1,20}$")]


def create_app(settings=None, clients=None, db=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if app.state.settings is None:
            from google.cloud import firestore

            from ingestion.load import cloud_clients

            app.state.settings = Settings.from_env()
            app.state.clients = cloud_clients(app.state.settings)
            app.state.db = firestore.Client(
                project=app.state.settings.project,
                database=os.environ.get("INGESTION_DB", "ingestion"),
            )
        yield

    app = FastAPI(
        title="civic-ingest-worker",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.settings, app.state.clients, app.state.db = settings, clients, db

    @app.post("/events")
    async def events(
        request: Request,
        ce_type: Annotated[str | None, Header()] = None,
        ce_id: Annotated[str | None, Header()] = None,
    ):
        state = request.app.state
        if ce_type != FINALIZED:
            return {"status": "ignored", "reason": "event_type"}
        try:
            data = StorageObjectData.model_validate_json(await request.body())
        except ValidationError:
            log_event(
                logger, "ingest_event_rejected", logging.WARNING, error_code="malformed"
            )
            return {"status": "ignored", "reason": "malformed_event"}
        ref = ObjectRef(data.bucket, data.name, data.generation)
        if manifest_run(state.settings, ref) is None:
            return {"status": "ignored", "reason": "not_a_manifest"}
        status, result = await run_in_threadpool(
            process,
            state.db,
            state.clients,
            state.settings,
            ref,
            source=f"eventarc:{ce_id}",
        )
        return JSONResponse(result, status_code=status)

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    setup_logging()
    uvicorn.run(
        app,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8080")),
        log_config=None,
    )
