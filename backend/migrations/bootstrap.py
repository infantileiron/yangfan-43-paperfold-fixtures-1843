"""Initial schema for a fresh Compose volume."""
from sqlalchemy import inspect, text

from src.models.account import Account
from src.models.audit import Event
from src.models.dataset import Dataset
from src.models.family import (
    MeasuredPair,
    ModelVersion,
    PaperBatch,
    SelectionJob,
    SelectionScore,
)
from src.models.review import Review
from src.models.run import Run

SCHEMA = (
    Account,
    Dataset,
    Run,
    Review,
    Event,
    PaperBatch,
    MeasuredPair,
    SelectionJob,
    SelectionScore,
    ModelVersion,
)

# Columns added after the first deployment; kept idempotent for existing volumes.
ADDED_COLUMNS = (
    ("runs", "model_version_id", "VARCHAR(36)"),
)


def migrate(engine):
    tables = [model.__table__ for model in SCHEMA]
    Account.metadata.create_all(engine, tables=tables)
    inspected = {
        table: {column["name"] for column in inspect(engine).get_columns(table)}
        for table in {name for name, _, _ in ADDED_COLUMNS}
    }
    with engine.begin() as connection:
        for table, column, kind in ADDED_COLUMNS:
            if column not in inspected.get(table, set()):
                connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {kind}"))
