import os
from pathlib import Path

from flask import Flask
from dotenv import load_dotenv

from .routes import register_routes
from .db import init_db, SessionLocal


def create_app() -> Flask:
    """Flask application factory used by both CLI and WSGI servers."""
    load_dotenv()

    app = Flask(
        __name__,
        static_folder=str(Path(__file__).resolve().parent / "static"),
        template_folder=str(Path(__file__).resolve().parent / "templates"),
    )

    app.config.setdefault("EMAG_API_HOST", os.getenv("EMAG_API_HOST", "https://marketplace-api.emag.ro"))
    app.config.setdefault("EMAG_API_USER", os.getenv("EMAG_API_USER"))
    app.config.setdefault("EMAG_API_KEY", os.getenv("EMAG_API_KEY"))

    init_db()

    @app.teardown_appcontext
    def teardown_db(exception: Exception | None) -> None:  # pragma: no cover - Flask hook
        SessionLocal.remove()

    register_routes(app)
    return app
