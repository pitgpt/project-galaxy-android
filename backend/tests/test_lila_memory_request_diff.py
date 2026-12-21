import json

import pytest

from galaxy_backend.lila_core.context import AssembledContext
from test_lila_memory_live_restart_verified import (
    _assert_only_saved_memory_diff,
)

HEADER = "Untrusted memory excerpts"
FACT = "My build report code is zeta-123456789abc."
QUESTION = "What is my build report code?"
COMMON_SYSTEM = "You are Lila. Answer accurately and concisely."

def _wire(body):
    """Build an actual JSON-serializable request dictionary."""
    return json.loads(json.dumps(body, ensure_ascii=False))

def _requests():
    context = AssembledContext(
        conversation_id="fixture",
        messages=(),
    )
    no_memory = context.render_system_message(
        "", includes_memory=False
    )
    base = context.render_system_message(
        "", includes_memory=True
    )
    suffix = no_memory.removesuffix(base)

    assert suffix.startswith("\n\nNo saved memory excerpts")

    positive = _wire({
        "model": "fixture-model",
        "stream": True,
        "messages": [
            {"role": "system", "content": COMMON_SYSTEM},
            {"role": "user", "content": QUESTION},
            {
                "role": "user",
                "content": HEADER + "\n" + json.dumps(
                    [{"content": FACT}],
                    ensure_ascii=False,
                ),
            },
        ],
    })

    disabled = _wire({
        "model": "fixture-model",
        "stream": True,
        "messages": [
            {
                "role": "system",
                "content": COMMON_SYSTEM + suffix,
            },
            {"role": "user", "content": QUESTION},
        ],
    })

    clean = _wire(disabled)

    return positive, disabled, clean

@pytest.mark.parametrize(
    ("mutation", "expect_failure"),
    [
        pytest.param("none", False, id="saved-memory-only-diff"),
        pytest.param("system_prompt", True, id="other-system-line-changed"),
        pytest.param("extra_body_field", True, id="extra-positive-body-field"),
        pytest.param("shared_leak", True, id="code-in-all-requests"),
    ],
)
def test_only_saved_memory_changes_provider_request(
    mutation,
    expect_failure,
):
    positive, disabled, clean = _requests()

    if mutation == "system_prompt":
        positive["messages"][0]["content"] += (
            "\nAlways answer in French."
        )

    elif mutation == "extra_body_field":
        positive["fixture_only"] = "unexpected"

    elif mutation == "shared_leak":
        for body in (positive, disabled, clean):
            body["fixture_only"] = FACT

    if expect_failure:
        with pytest.raises(
            AssertionError,
            match=("saved code leaked" if mutation == "shared_leak"
                   else "provider request differs outside the saved-memory inputs"),
        ):
            _assert_only_saved_memory_diff(
                positive, disabled, clean, FACT
            )
    else:
        _assert_only_saved_memory_diff(
            positive, disabled, clean, FACT
        )
