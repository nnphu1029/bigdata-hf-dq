import logging

from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from api.routers import (
    batches,
    pipelines,
    upload,
)

from api.services.airflow_client import (
    close_airflow_client,
)


logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("MedHarmoniQ API started")

    try:
        yield

    finally:
        await run_in_threadpool(
            close_airflow_client
        )

        logger.info(
            "MedHarmoniQ API resources released"
        )


app = FastAPI(
    title="MedHarmoniQ API",
    description="Data Quality and Harmonization Backend",
    version="0.1.0",
    lifespan=lifespan,
)

from api.middleware.cleanup_guard import CleanupGuardMiddleware
app.add_middleware(CleanupGuardMiddleware)


@app.get("/health", tags=["System"])
def health_check():
    return {
        "status": "healthy",
        "service": "medharmoniq-api",
        "version": "0.1.0",
    }


app.include_router(upload.router)
app.include_router(batches.router)
app.include_router(pipelines.router)


from api.routers import mapping_proposals

app.include_router(mapping_proposals.router)


from api.routers import harmonization
app.include_router(harmonization.router)


from api.routers import mapping_review
app.include_router(mapping_review.router)

from api.routers import data_quality
app.include_router(data_quality.router)


from api.routers import correction
app.include_router(correction.router)


from api.routers import correction_review
app.include_router(correction_review.router)

from api.routers import correction_lifecycle
app.include_router(correction_lifecycle.router)

from api.routers import gold

app.include_router(gold.router)


# Read-only DQ serving endpoints.
from api.routers.dq_serving import router as dq_serving_router

app.include_router(dq_serving_router)


from api.routers import system_monitor
app.include_router(system_monitor.router)
