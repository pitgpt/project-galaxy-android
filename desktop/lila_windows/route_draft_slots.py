"""Staged prototype: draft ownership only; not an app, network client, or permission."""
from dataclasses import dataclass, replace

@dataclass(frozen=True)
class Scope:
    connection_epoch: int
    chat: str

@dataclass(frozen=True)
class Draft:
    text: str
    report: str | None = None
    lesson: str | None = None

    @property
    def empty(self):
        return not self.text and self.report is None and self.lesson is None

@dataclass(frozen=True)
class Attempt:
    scope: Scope
    key: str
    route: tuple[str, str]
    draft: Draft

@dataclass(frozen=True)
class Slots:
    pending: Attempt | None = None
    rejected: Attempt | None = None

    def submitted(self, attempt: Attempt):
        if self.pending is not None or self.rejected is not None:
            raise ValueError("An existing attempt or held draft must be resolved first")
        return replace(self,pending=attempt)

    def _matches(self, scope: Scope, key: str):
        return self.pending is not None and (scope,key)==(self.pending.scope,self.pending.key)

    def reject_before_dispatch(self, scope: Scope, key: str):
        if not self._matches(scope,key):
            return self
        return replace(self,rejected=self.pending,pending=None)

    def unknown(self, scope: Scope, key: str):
        # A transport failure and a late callback never authorize a new request.
        return self

    def completed(self, scope: Scope, key: str):
        if not self._matches(scope,key):
            return self
        return replace(self,pending=None)

    def restore_into_empty_editor(self, scope: Scope, editor: Draft):
        if self.rejected is None or self.rejected.scope!=scope or not editor.empty:
            return self,editor
        return replace(self,rejected=None),self.rejected.draft
