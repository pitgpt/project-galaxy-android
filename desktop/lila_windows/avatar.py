"""Renderer-independent Lila Desktop avatar event reducer."""

from collections import deque
from dataclasses import dataclass, replace
from uuid import UUID


EMOTIONS = frozenset({"neutral", "happy", "sad", "curious", "playful", "affectionate", "serious"})
MOTIONS = frozenset({"idle", "walk", "pose"})


@dataclass(frozen=True)
class AvatarState:
    emotion: str = "neutral"
    intensity: float = 0.0
    motion: str = "idle"
    pose_id: str | None = None
    revision: int = 0


class AvatarEngine:
    def __init__(self, *, poses: frozenset[str], motions: frozenset[str]):
        self.poses = poses
        self.motions = motions
        self.state = AvatarState()
        self._seen: set[UUID] = set()
        self._order: deque[UUID] = deque()

    def apply_core_event(self, event: object) -> str:
        if not isinstance(event, dict) or type(event.get("version")) is not int:
            return "invalid"
        if event["version"] != 1:
            return "unsupported"
        try:
            event_id = UUID(event["event_id"])
        except (KeyError, TypeError, ValueError, AttributeError):
            return "invalid"
        if event_id in self._seen:
            return "duplicate"

        payload = event.get("payload")
        if not isinstance(payload, dict):
            return "invalid"
        if event.get("type") == "avatar.emotion":
            emotion, intensity = payload.get("emotion"), payload.get("intensity")
            if (
                not isinstance(emotion, str) or emotion not in EMOTIONS
                or type(intensity) not in {int, float} or not 0 <= intensity <= 1
            ):
                return "invalid"
            changes = {"emotion": emotion, "intensity": float(intensity)}
        elif event.get("type") == "avatar.action":
            action, params = payload.get("action"), payload.get("parameters")
            if action not in ("pose.set", "motion.set"):
                return "unsupported"
            if not isinstance(params, dict):
                return "invalid"
            key = "pose_id" if action == "pose.set" else "motion"
            value = params.get(key)
            if set(params) != {key} or not isinstance(value, str):
                return "invalid"
            if key == "pose_id" and value not in self.poses:
                return "asset_unavailable"
            if key == "motion":
                if value not in MOTIONS:
                    return "invalid"
                if value not in self.motions or (value == "pose" and self.state.pose_id is None):
                    return "asset_unavailable"
            changes = {key: value}
        else:
            return "unsupported"

        self.state = replace(self.state, revision=self.state.revision + 1, **changes)
        if len(self._order) == 128:
            self._seen.remove(self._order.popleft())
        self._order.append(event_id)
        self._seen.add(event_id)
        return "applied"
