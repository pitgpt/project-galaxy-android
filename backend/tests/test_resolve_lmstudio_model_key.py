import pytest

from scripts.resolve_lmstudio_model_key import resolve_model_key


EXPECTED_PATH = (
    "lmstudio-community/Qwen2.5-0.5B-Instruct-GGUF/"
    "Qwen2.5-0.5B-Instruct-Q4_K_M.gguf"
)


def model(**overrides):
    return {
        "type": "llm",
        "modelKey": "qwen2.5-0.5b-instruct",
        "path": EXPECTED_PATH,
        **overrides,
    }


def test_resolves_local_model_key_from_exact_imported_path():
    payload = [
        {"type": "embedding", "modelKey": "embedding", "path": EXPECTED_PATH},
        model(),
        model(modelKey="unrelated", path="other/model/file.gguf"),
    ]

    assert resolve_model_key(payload, EXPECTED_PATH) == "qwen2.5-0.5b-instruct"


def test_accepts_wrapped_listing_and_absolute_model_path():
    payload = {
        "models": [
            model(
                path="/home/runner/.lmstudio/models/"
                + EXPECTED_PATH.replace("/", "\\\\")
            )
        ]
    }

    assert resolve_model_key(payload, EXPECTED_PATH) == "qwen2.5-0.5b-instruct"


def test_rejects_missing_model_without_guessing():
    with pytest.raises(ValueError, match="found 0"):
        resolve_model_key([model(path="other/model.gguf")], EXPECTED_PATH)


def test_rejects_ambiguous_duplicate_paths():
    with pytest.raises(ValueError, match="found 2"):
        resolve_model_key([model(), model(modelKey="duplicate")], EXPECTED_PATH)


def test_rejects_matching_entry_without_key():
    with pytest.raises(ValueError, match="no model key"):
        resolve_model_key([model(modelKey="")], EXPECTED_PATH)


def test_rejects_parent_relative_expected_path():
    with pytest.raises(ValueError, match="relative path"):
        resolve_model_key([model()], "../outside/model.gguf")


def test_resolves_current_lmstudio_listing_when_model_key_holds_import_path():
    payload = {
        "models": [
            {
                "type": "llm",
                "modelKey": EXPECTED_PATH,
                "sizeBytes": 515000000,
                "architecture": "qwen2",
            }
        ]
    }

    assert resolve_model_key(payload, EXPECTED_PATH) == EXPECTED_PATH


def test_does_not_match_short_alias_to_avoid_ambiguous_model_selection():
    payload = [{"type": "llm", "modelKey": "qwen2.5-0.5b-instruct"}]

    with pytest.raises(ValueError, match="found 0"):
        resolve_model_key(payload, EXPECTED_PATH)


def test_resolves_lmstudio_normalized_lowercase_gguf_filename():
    # The current llmster listing returns a lowercase model key and may
    # normalize the imported GGUF filename while preserving full path identity.
    normalized_path = (
        "lmstudio-community/Qwen2.5-0.5B-Instruct-GGUF/"
        "qwen2.5-0.5b-instruct-q4_k_m.gguf"
    )
    payload = {
        "models": [
            {
                "type": "llm",
                "modelKey": "qwen2.5-0.5b-instruct",
                "path": normalized_path,
                "sizeBytes": 515000000,
                "architecture": "qwen2",
            }
        ]
    }

    assert resolve_model_key(payload, EXPECTED_PATH) == "qwen2.5-0.5b-instruct"
