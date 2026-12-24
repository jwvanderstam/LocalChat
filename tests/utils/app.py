"""A minimal application for route tests, answering refusals and failures as the real one does."""

from fastapi import FastAPI

from src.routes_fastapi._errors import answer_errors


def route_app() -> FastAPI:
    app = FastAPI()
    answer_errors(app)
    return app
