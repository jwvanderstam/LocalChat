"""The database schema: Alembic owns all of it, from the first table to the last policy."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script.revision import ResolutionError
from alembic.util import CommandError

from ..utils.logging_config import get_logger

logger = get_logger(__name__)

_ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def migrate() -> None:
    """Bring the schema to head, or raise: row-level security is part of the schema.

    A database already ahead of this code is the supported rollback (docs/DEPLOYMENT.md):
    migrations are additive, so the older application runs on the newer schema.
    """
    try:
        command.upgrade(Config(str(_ALEMBIC_INI)), "head")
    except CommandError as exc:
        # "head" always resolves, so the only revision that cannot be found is the database's.
        if not isinstance(exc.__cause__, ResolutionError):
            raise
        logger.warning("The database schema is newer than this version (%s); left as it is", exc)
        return
    logger.info("Database schema is at head")
