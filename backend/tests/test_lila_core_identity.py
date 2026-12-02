import pytest
from pydantic import ValidationError

from galaxy_backend.lila_core.identity import (
    CanonicalIdentityRepository,
    IdentitySnapshot,
    PRIMARY_IDENTITY,
    render_provider_neutral_system_prompt,
)


def test_primary_identity_has_stable_versioned_digest_and_no_owner_preferences():
    snapshot = CanonicalIdentityRepository().get_primary_identity()

    assert snapshot.agent_id == "lila.primary"
    assert snapshot.schema_version == 1
    assert len(snapshot.identity_revision) == 64
    assert snapshot.identity_revision == PRIMARY_IDENTITY.identity_revision
    assert not hasattr(snapshot, "long_term_goals")
    assert not hasattr(snapshot, "decision_preferences")


def test_identity_digest_rejects_tampered_snapshot_and_unsupported_schema():
    payload = PRIMARY_IDENTITY.model_dump(mode="json")
    payload["persona"] = "Подменённая персона"
    with pytest.raises(ValidationError, match="canonical snapshot digest"):
        IdentitySnapshot.model_validate(payload)

    payload = PRIMARY_IDENTITY.model_dump(mode="json")
    payload["schema_version"] = 2
    with pytest.raises(ValidationError):
        IdentitySnapshot.model_validate(payload)

    tampered_instance = PRIMARY_IDENTITY.model_copy(update={"persona": "Подменённая персона"})
    with pytest.raises(ValidationError, match="canonical snapshot digest"):
        IdentitySnapshot.model_validate(tampered_instance)


def test_identity_is_immutable_and_provider_prompt_keeps_identity_after_runtime_overlay():
    with pytest.raises(ValidationError):
        PRIMARY_IDENTITY.display_name = "Другая личность"

    prompt = render_provider_neutral_system_prompt(
        PRIMARY_IDENTITY,
        "Дополнительные инструкции среды.",
    )
    assert "Дополнительные инструкции среды." in prompt
    assert PRIMARY_IDENTITY.persona in prompt
    assert PRIMARY_IDENTITY.identity_revision in prompt
    assert prompt.rfind("Каноническая идентичность:") > prompt.find("Дополнительные инструкции среды.")
