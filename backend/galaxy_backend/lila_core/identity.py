"""Model-independent identity records owned by Lila Core."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


IdentityText = Annotated[str, Field(min_length=1, max_length=240)]


class IdentityAttributes(BaseModel):
    """Stable attributes, writable through the authenticated owner boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    characteristics: tuple[IdentityText, ...] = Field(default=(), max_length=12)
    interaction_preferences: tuple[IdentityText, ...] = Field(default=(), max_length=12)
    behavioral_principles: tuple[IdentityText, ...] = Field(default=(), max_length=12)
    communication_style: tuple[IdentityText, ...] = Field(default=(), max_length=8)
    relationship_context: tuple[IdentityText, ...] = Field(default=(), max_length=8)
    dispositions: tuple[IdentityText, ...] = Field(default=(), max_length=8)


class IdentityRevision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    identity_id: UUID
    revision: int = Field(ge=1)
    recorded_at_ms: int = Field(ge=0)
    source: Literal["core_initialization", "owner"]
    attributes: IdentityAttributes
    restored_from_revision: int | None = Field(default=None, ge=1)
    applied_proposal_id: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def check_rollback_reference(self):
        if self.restored_from_revision is not None and (
            self.source != "owner" or self.restored_from_revision >= self.revision
        ):
            raise ValueError("Invalid identity rollback reference")
        if self.applied_proposal_id is not None and (
            self.source != "owner" or self.restored_from_revision is not None
        ):
            raise ValueError("Invalid identity proposal reference")
        return self


class IdentityEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    attributes: IdentityAttributes


class IdentityRollback(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    restore_revision: int = Field(ge=1, le=2**63 - 1)


class IdentityVersionConflict(RuntimeError):
    """An identity update was based on a stale revision."""


class IdentityRevisionNotFound(LookupError):
    """The requested revision does not exist for this owner."""
