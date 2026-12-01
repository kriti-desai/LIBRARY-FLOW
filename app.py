"""
Flask Application Entry Point for LIBRARY FLOW – Smart Library Resource Allocation & Simulation System.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from flask import Flask

from persistence import DEFAULT_DATA_FILE
from routes import (
    books_bp,
    operations_bp,
    pages_bp,
    register_error_handlers,
    simulation_bp,
    students_bp,
)
from services import AnalyticsService, LibraryService, SimulationService


def create_app(test_config: Optional[dict[str, Any]] = None) -> Flask:
    """Create and configure the Flask application instance."""
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )

    app.config.from_mapping(
        SECRET_KEY="library-flow-dev-key",
        JSON_SORT_KEYS=False,
        STORE_PATH=str(DEFAULT_DATA_FILE),
        TESTING=False,
    )
    if test_config:
        app.config.update(test_config)

    store_path = Path(app.config["STORE_PATH"])
    library_service = LibraryService(store_path=store_path)
    simulation_service = SimulationService(library_service=library_service)
    analytics_service = AnalyticsService(library_service=library_service)

    app.extensions["library_service"] = library_service
    app.extensions["simulation_service"] = simulation_service
    app.extensions["analytics_service"] = analytics_service

    app.register_blueprint(pages_bp)
    app.register_blueprint(books_bp)
    app.register_blueprint(students_bp)
    app.register_blueprint(operations_bp)
    app.register_blueprint(simulation_bp)
    register_error_handlers(app)

    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
