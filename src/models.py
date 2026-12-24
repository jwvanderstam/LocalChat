# Python 3.14 compatibility: Use string annotations to avoid __annotate__ issues
from __future__ import annotations

import re
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    StrictBool,
    StrictInt,
    StrictStr,
    StringConstraints,
    field_validator,
    model_validator,
)


def _canonical_uuid(value: str) -> str:
    """The canonical spelling, either case. The workspace guard's rule: ``urn:uuid:``, braced
    and unhyphenated forms are refused rather than normalised, so every id has one rule."""
    canonical = str(UUID(value))
    if canonical != value.lower():
        raise ValueError("not a UUID in canonical form")
    return canonical


#: A path id addressing a row keyed by UUID. Refused at the boundary with a 422, as an
#: ``int`` id already is: unchecked, Postgres refused it and the route answered 500.
UuidId = Annotated[str, AfterValidator(_canonical_uuid)]


#: Text a caller must give: surrounding whitespace dropped, and refused when nothing is left.
RequiredText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def is_uuid_id(value: object) -> bool:
    """Whether *value* passes ``UuidId``: for a body field checked outside a model."""
    if not isinstance(value, str):
        return False
    try:
        _canonical_uuid(value)
    except ValueError:
        return False
    return True

_MODEL_NAME_EMPTY = 'Model name cannot be empty'
_MODEL_NAME_INVALID_CHARS = 'Model name contains invalid characters'
from . import config
from .utils.logging_config import get_logger

logger = get_logger(__name__)


class DocumentSearch(BaseModel):
    """The arguments of the MCP endpoint's ``search_documents`` tool; its schema is published."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        min_length=1,
        max_length=5000,
        description="What to look for: a question or key terms, in the language of the documents",
    )

    @field_validator("query")
    @classmethod
    def names_something(cls, v: str) -> str:
        # Retrieval drops symbols, so a query of nothing else would search for nothing.
        if not re.search(r"\w", v):
            raise ValueError("must contain a letter or a digit")
        return v


class ChatRequest(BaseModel):

    message: str = Field(
        ...,
        min_length=1,
        max_length=5000,
        description="User's chat message"
    )
    use_rag: bool = Field(
        default=True,
        description="Whether to use RAG mode for document context"
    )
    enhance: bool = Field(
        default=False,
        description="Whether to enrich RAG context with web search results"
    )
    history: list[dict[str, str]] = Field(
        default_factory=list,
        max_length=50,
        description="Chat conversation history"
    )
    conversation_id: str | None = Field(
        default=None,
        description="Conversation UUID for persistent memory (omit to start a new conversation)"
    )
    images: list[str] | None = Field(
        default=None,
        description="Optional list of base64-encoded images for vision-capable models"
    )
    temperature: float = Field(
        default=config.DEFAULT_TEMPERATURE,
        ge=0.0,
        le=2.0,
        description="Sampling temperature (0 = deterministic, 2 = very creative)"
    )
    model_override: str | None = Field(
        default=None,
        max_length=100,
        description="Answer with this exact Ollama model ID instead of the active model"
    )
    # Typed: a malformed one reached Postgres in the membership check and chat answered 500.
    additional_workspace_ids: list[UuidId] | None = Field(
        default=None,
        description="Additional workspace UUIDs to include in cross-workspace retrieval"
    )
    active_source_ids: list[str] | None = Field(
        default=None,
        description="Connector or source IDs to restrict retrieval to; omit for all sources"
    )
    knowledge_scope: Literal["local", "global", "hybrid"] = Field(
        default="local",
        description=(
            "Which documents to retrieve from: this workspace's (local), the global "
            "knowledge tier contributed by every project (global), or both (hybrid). "
            "A workspace API key may use local only."
        ),
    )

    @field_validator('conversation_id')
    @classmethod
    def valid_uuid(cls, v: str | None) -> str | None:
        """Validate conversation_id is a well-formed UUID if provided."""
        # An empty value means "no conversation yet", not "a conversation named ''".
        # API clients that always send the field — an n8n HTTP node filling it from a
        # stored id that does not exist on the first message — send '' rather than
        # omitting it, and that must start a new conversation like any absent id.
        if v is not None and not v.strip():
            return None
        # Canonical only: ``uuid.UUID`` also accepts ``urn:uuid:`` and braced forms,
        # which Postgres refuses, and chat answered 500.
        if v is not None and not is_uuid_id(v):
            raise ValueError('conversation_id must be a valid UUID')
        return v

    @field_validator('message')
    @classmethod
    def message_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError('Message cannot be empty or whitespace only')
        return v.strip()

    @field_validator('history')
    @classmethod
    def validate_history(cls, v: list[dict[str, str]]) -> list[dict[str, str]]:
        for msg in v:
            if 'role' not in msg or 'content' not in msg:
                raise ValueError('History messages must have "role" and "content" fields')
            if msg['role'] not in ['user', 'assistant']:
                raise ValueError('Role must be "user" or "assistant"')
        return v

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "message": "What is in the documents?",
                    "use_rag": True,
                    "history": [
                        {"role": "user", "content": "Hello"},
                        {"role": "assistant", "content": "Hi! How can I help?"}
                    ]
                }
            ]
        }
    }


class ModelRequest(BaseModel):

    model: str = Field(
        ...,
        min_length=1,
        max_length=100,
        description="Model name"
    )

    @field_validator('model')
    @classmethod
    def model_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError(_MODEL_NAME_EMPTY)
        # Remove potentially dangerous characters
        if any(char in v for char in ['/', '\\', '..', '<', '>', '|', '&']):
            raise ValueError(_MODEL_NAME_INVALID_CHARS)
        return v.strip()

    model_config = {
        "json_schema_extra": {
            "examples": [
                {"model": "llama3.2:latest"},
                {"model": "qwen3-embedding:0.6b"}
            ]
        }
    }


class ModelPullRequest(BaseModel):

    model: str = Field(
        ...,
        min_length=1,
        max_length=100,
        description="Model name to pull"
    )

    @field_validator('model')
    @classmethod
    def valid_model_name(cls, v: str) -> str:
        if not v.strip():
            raise ValueError(_MODEL_NAME_EMPTY)
        # Basic validation for model name format
        if not all(c.isalnum() or c in ['-', '_', '.', ':'] for c in v):
            raise ValueError(_MODEL_NAME_INVALID_CHARS)
        return v.strip()

    model_config = {
        "json_schema_extra": {
            "examples": [
                {"model": "llama3.2"},
                {"model": "mistral:7b-instruct"}
            ]
        }
    }


class ModelDeleteRequest(BaseModel):

    model: str = Field(
        ...,
        min_length=1,
        max_length=100,
        description="Model name to delete"
    )

    @field_validator('model')
    @classmethod
    def model_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError(_MODEL_NAME_EMPTY)
        return v.strip()


class ChunkingParameters(BaseModel):

    chunk_size: int = Field(
        default=768,
        ge=100,
        le=2000,
        description="Chunk size in characters"
    )
    chunk_overlap: int = Field(
        default=128,
        ge=0,
        le=500,
        description="Overlap between chunks"
    )

    @model_validator(mode='after')
    def validate_overlap_less_than_size(self) -> ChunkingParameters:
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError('Chunk overlap must be less than chunk size')
        return self


logger.info("Validation models loaded")


class ChangePasswordRequest(BaseModel):
    """Body of POST /api/users/me/password."""

    # Neither field is stripped or capped: a password is compared as typed, and a
    # length cap would leak the storage constraint (see LoginRequest).
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=config.USER_PASSWORD_MIN_LENGTH)


def _blank_is_none(value: str | None) -> str | None:
    return (value.strip() or None) if value is not None else None


class CreateUserRequest(BaseModel):
    """Body of POST /api/users (admin)."""

    username: StrictStr
    # Never stripped: login, password change and reset take the password as typed, so a
    # stripped one here is a password its owner cannot sign in with (defect 2).
    password: StrictStr = Field(..., min_length=config.USER_PASSWORD_MIN_LENGTH)
    email: StrictStr | None = None
    role: Literal["admin", "user"] = "user"
    # Granted in the same request, not as a follow-up call; see UsersService.create_user.
    workspace_id: StrictStr | None = None
    workspace_role: Literal["viewer", "editor", "owner"] = "editor"

    @field_validator("username")
    @classmethod
    def username_present(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("username is required")
        return v.strip()

    @field_validator("email", "workspace_id")
    @classmethod
    def blank_is_none(cls, v: str | None) -> str | None:
        return _blank_is_none(v)

    @field_validator("workspace_id")
    @classmethod
    def workspace_is_a_uuid(cls, v: str | None) -> str | None:
        # Postgres refuses anything else, inside the write, and the route answered 500.
        return None if v is None else _canonical_uuid(v)


class UpdateUserRequest(BaseModel):
    """Body of PUT /api/users/{id} (admin). Only the fields sent are changed."""

    # Strict, because the last-administrator rule tests ``is_active is False``: a
    # string "false" would pass it and then be stored as false by Postgres.
    email: StrictStr | None = None
    role: Literal["admin", "user"] | None = None
    is_active: StrictBool | None = None
    password: StrictStr | None = Field(None, min_length=config.USER_PASSWORD_MIN_LENGTH)

    @field_validator("email")
    @classmethod
    def blank_is_none(cls, v: str | None) -> str | None:
        return _blank_is_none(v)

    @model_validator(mode="after")
    def only_email_may_be_cleared(self) -> UpdateUserRequest:
        for name in ("role", "is_active", "password"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class GrantWorkspaceRequest(BaseModel):
    """Body of POST /api/users/{id}/workspaces (admin)."""

    workspace_id: StrictStr
    role: Literal["viewer", "editor", "owner"] = "editor"

    @field_validator("workspace_id")
    @classmethod
    def workspace_present(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("workspace_id is required")
        return _canonical_uuid(v.strip())


class LoginRequest(BaseModel):
    """Credentials for POST /api/auth/login."""

    username: str = Field(..., min_length=1, max_length=150, description="Username")
    # No max_length on the password: a length cap here would leak the storage
    # constraint, and PBKDF2 hashes any input to a fixed size anyway.
    password: str = Field(..., min_length=1, description="Password")

    @field_validator('username')
    @classmethod
    def username_normalised(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Username cannot be empty")
        return v.strip().lower()


class ContributionRequest(BaseModel):
    """Documents a workspace contributes to the global knowledge tier."""

    # A contribution is a curated choice, not a bulk export; the cap says so and bounds
    # the one transaction the copy runs in.
    document_ids: list[int] = Field(..., min_length=1, max_length=100)


class FeedbackRequest(BaseModel):
    """``POST /api/feedback``. Every id is looked up in Postgres before the rating is
    stored, so each is typed: a value of the wrong type answered 500."""

    rating: Literal[1, -1]
    message_id: StrictInt | None = None
    conversation_id: UuidId | None = None
    feedback_type: StrictStr = "answer_quality"
    correct_doc_ids: list[StrictStr] | None = None
    source_chunk_ids: list[StrictInt] | None = None


class CreateAnnotationRequest(BaseModel):
    """Body of POST /api/annotations."""

    chunk_id: StrictInt
    text: RequiredText
    conversation_id: UuidId | None = None

    @field_validator("conversation_id", mode="before")
    @classmethod
    def blank_is_none(cls, v: object) -> object:
        return None if v == "" else v


class CreateConnectorRequest(BaseModel):
    """Body of POST /api/connectors. The type and its config are checked by the service."""

    connector_type: str = ""
    display_name: str | None = None
    # Any: each connector type has its own settings, which its class validates.
    config: dict[str, Any] | None = None
    sync_interval: int = Field(default=900, ge=1)


class UpdateConnectorRequest(BaseModel):
    """Body of PUT /api/connectors/{id}. Only the fields sent, and not null, are changed."""

    display_name: str | None = None
    config: dict[str, Any] | None = None  # Any: see CreateConnectorRequest
    enabled: bool | None = None
    sync_interval: int | None = Field(default=None, ge=1)


class WebhookEventRequest(BaseModel):
    """Body of a webhook delivery. The connector says which fields its event type needs."""

    event_type: str | None = None
    source_id: str | None = None
    filename: str | None = None
    content_type: str | None = None
    fetch_url: str | None = None
    metadata: dict[str, Any] | None = None  # Any: the sender's own, stored as it came


class RetrievalTestRequest(BaseModel):
    """Body of POST /api/documents/test."""

    query: RequiredText = Field(..., max_length=1000)


class SearchTextRequest(BaseModel):
    """Body of POST /api/documents/search-text."""

    search_text: RequiredText
    limit: int = Field(default=10, ge=1)


class ExtractMemoriesRequest(BaseModel):
    """Body of POST /api/memory/extract."""

    limit: int = Field(default=10, ge=1)


class CreateConversationRequest(BaseModel):
    """Body of POST /api/conversations."""

    title: str = ""


class RenameConversationRequest(BaseModel):
    """Body of PATCH /api/conversations/{id}."""

    title: RequiredText


class DocumentFilterRequest(BaseModel):
    """Body of PUT /api/conversations/{id}/documents."""

    filenames: list[str]


class RagSettingsRequest(RootModel[dict[str, float]]):
    """Body of POST /api/settings/rag: a number per parameter."""


class CreateWorkspaceRequest(BaseModel):
    """Body of POST /api/workspaces."""

    name: RequiredText
    description: str | None = None
    system_prompt: str | None = None
    model_class: str | None = None


class UpdateWorkspaceRequest(BaseModel):
    """Body of PUT /api/workspaces/{id}. Only the fields sent, and not null, are changed."""

    name: RequiredText | None = None
    description: str | None = None
    system_prompt: str | None = None
    model_class: str | None = None


class SwitchWorkspaceRequest(BaseModel):
    """Body of POST /api/workspaces/switch. The guard checks the id."""

    workspace_id: RequiredText


class UpdateMemberRequest(BaseModel):
    """Body of PUT /api/workspaces/{id}/members/{user_id}."""

    role: Literal["viewer", "editor", "owner"]


class AddMemberRequest(BaseModel):
    """Body of POST /api/workspaces/{id}/members."""

    user_id: UuidId
    role: Literal["viewer", "editor", "owner"] = "viewer"


class CreateWorkspaceKeyRequest(BaseModel):
    """Body of POST /api/workspaces/{id}/keys."""

    name: RequiredText
    # owner is deliberately not offered: a key that can hand out further keys turns
    # one leaked credential into permanent control of the workspace.
    role: Literal["viewer", "editor"] = "viewer"
