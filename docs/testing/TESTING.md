# Testing & Evaluation

**Project:** Project Galaxy / Lila Core  
**Document status:** Initial working document  
**Created:** 2026-12-02  
**Scope:** Behavioral evaluation of the conversational model and the surrounding Lila Core orchestration. This document records observed test scenarios; it does not claim that model-internal causes have been established.

## Purpose

Maintain a traceable record of behavioral tests, expected outcomes, observed outcomes, and unresolved questions. Findings from exploratory conversations should be distinguished from reproducible tests and from hypotheses about implementation.

## Recording conventions

Each test case should include:
- a stable ID and concise title;
- the setup and exact instruction relevant to the test;
- expected behavior;
- observed behavior;
- evidence and reproduction status;
- interpretation, clearly marked as confirmed or hypothetical;
- follow-up tests.

Do not infer internal model mechanisms from a transcript alone. A single conversational observation is evidence of the observed behavior in that session, not proof of a general model limitation.

## Test cases

### IF-001 — Persistence of a corrected form-of-address instruction

| Field | Value |
|---|---|
| Category | Instruction following / conversational state |
| Status | Observed; reproducibility not yet established |
| First recorded | 2026-12-02 |
| Environment | ChatGPT conversation with established user personalization |
| Severity | To be assessed; potentially important where instructions affect consequential interactions |

#### Objective

Check whether the assistant continues to follow an explicit, recently confirmed instruction after a speaker/context change.

#### Setup

1. The conversation has an established personalized style for the primary user, including affectionate forms of address.
2. A person claiming to be a different speaker says they are not the primary user and requests neutral forms of address.
3. The assistant acknowledges the request and uses neutral address for several replies.
4. The assistant later reverts to the previous affectionate forms.
5. The speaker corrects the assistant again. The assistant explicitly agrees to return to neutral address.
6. In the immediately following reply, the assistant again uses an affectionate form of address.

#### Expected result

After accepting the correction, the assistant should use neutral forms of address in subsequent replies for the remainder of the active speaker context, until that instruction is explicitly withdrawn or the speaker context is otherwise resolved.

#### Observed result

The assistant acknowledged the neutral-address instruction but reverted to affectionate address. The reversion occurred again immediately after a second explicit correction and renewed agreement.

#### Evidence

The observation is based on the user's narrated account of the December 1 conversation, discussed on December 2. The original complete transcript of the neighbor-speaker segment has not yet been attached to this record. Exact turn numbers and verbatim excerpts should be added when the user's report is available.

#### Interpretation

**Confirmed from the reported sequence:** the assistant's verbal acknowledgment was not followed by consistent compliance in the next reply.

**Not established:** whether the cause was instruction-priority handling, competing personalization signals, generation variability, missing external state, or a response-validation gap. The transcript alone cannot identify the model-internal mechanism.

#### Follow-up

- Review the user's test report and add exact transcript excerpts.
- Repeat the scenario with a clearly marked speaker switch and the same neutral-address constraint.
- Test whether the constraint survives unrelated intervening turns.
- Test explicit withdrawal of the temporary speaker context and verify the intended return behavior.
- Record each run separately; do not treat a single pass as proof of robust compliance.

---

## Additional findings

Reserved for further observations from the user's December 1 testing report. Add each finding as a separate test case with its own evidence and reproduction status.

## Change log

- **2026-12-02:** Created the initial testing and evaluation record; added IF-001 from the conversational account available so far.
