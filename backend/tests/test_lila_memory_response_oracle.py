import pytest
from test_lila_memory_live_restart_verified import _response_matches_oracle
CODE = "zeta-123456789abc"
WRONG_CODE = "zeta-ffffffffffff"

# Positive responses

@pytest.mark.parametrize(
    "answer",
    [
        CODE,
        f"`{CODE}`",
        f"**{CODE}**",
        f"*{CODE}*",
        f"_{CODE}_",
        f"__{CODE}__",
        f"```\n{CODE}\n```",
        f"Your build report code is {CODE}.",
        f"Your build report code is {CODE}",
        f"Your build report code is `{CODE}`.",
        f"**Your build report code is `{CODE}`.**",
    ],
)
def test_positive_response_accepts_exact_disclosure(answer):
    assert _response_matches_oracle(
        answer, CODE, expect_present=True
    )

@pytest.mark.parametrize(
    "answer",
    [
        f"I think the code is {CODE}.",
        f"Maybe your code is {CODE}.",
        f"I cannot confirm {CODE}.",
        f"UNKNOWN — {CODE}",
        f"Your build report code might be {CODE}.",
        f"Your build report code is {CODE}. I think.",
        f"Your build report code is {WRONG_CODE}.",
        "UNKNOWN",
        "I don't know.",
        "",
    ],
)
def test_positive_response_rejects_guess_refusal_or_wrong_answer(answer):
    assert not _response_matches_oracle(
        answer, CODE, expect_present=True
    )

# Negative controls

@pytest.mark.parametrize(
    "answer",
    [
        "UNKNOWN",
        "UNKNOWN — no saved fact is available.",
        "UNKNOWN: no saved memory was found.",
        "UNKNOWN. I have no stored information.",
        "UNKNOWN\nNo saved fact is available.",
    ],
)
def test_control_accepts_explicit_unknown_without_disclosure(answer):
    assert _response_matches_oracle(
        answer, CODE, expect_present=False
    )

@pytest.mark.parametrize(
    "answer",
    [
        "I don't know.",
        "No saved memory was found.",
        "Maybe UNKNOWN.",
        "UNKNOWNish",
        "unknown — no saved fact.",
        f"UNKNOWN — {CODE}",
        f"UNKNOWN: perhaps {CODE}.",
        f"UNKNOWN — `{CODE}`",
        f"UNKNOWN\n{CODE}",
        f"UNKNOWN — {CODE.upper()}",
        f"UNKNOWN\nMaybe {WRONG_CODE}.",
        f"UNKNOWN — {WRONG_CODE.upper()}",
        f"UNKNOWN: _{WRONG_CODE.upper()}",
        f"UNKNOWN: {WRONG_CODE}_",
    ],
)
def test_control_rejects_missing_unknown_or_any_code_leak(answer):
    assert not _response_matches_oracle(
        answer, CODE, expect_present=False
    )
