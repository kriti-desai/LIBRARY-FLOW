"""Flask blueprints package for LIBRARY FLOW."""

from routes.api_books import books_bp
from routes.api_operations import operations_bp
from routes.api_simulation import simulation_bp
from routes.api_students import students_bp
from routes.helpers import register_error_handlers
from routes.pages import pages_bp

__all__ = [
    "pages_bp",
    "books_bp",
    "students_bp",
    "operations_bp",
    "simulation_bp",
    "register_error_handlers",
]
