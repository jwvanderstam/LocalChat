"""What the model side raises when it cannot answer. A refused request is a ``ServiceError``."""

from .utils.logging_config import get_logger, sanitize_log_value

logger = get_logger(__name__)


class LocalChatException(Exception):
    """Base class. ``message`` is safe to show, and is logged when the exception is made."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message
        logger.warning("%s: %s", type(self).__name__, sanitize_log_value(message))


class EmbeddingGenerationError(LocalChatException):
    """Text could not be turned into a vector."""


class InvalidModelError(LocalChatException):
    """Ollama does not have the requested model."""
