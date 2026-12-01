"""SQLAlchemy models. Importing this package registers every table on `Base.metadata`."""

from app.models import reference  # noqa: F401 - registers the reference tables
