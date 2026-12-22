"""Non-destructive, owner-scoped consolidation review (adapted from #147).

Only the existing encrypted records and same-profile cached vectors are used.
A proposal is not an assertion that the memories are logically equivalent.
"""
from __future__ import annotations

import math
from itertools import combinations
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .memory import MemoryKind, MemoryLayer, MemorySnippet
from .memory_extraction import normalize_memory_content


class MemoryConsolidationProposal(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    first_memory_id:str=Field(min_length=1,max_length=128)
    second_memory_id:str=Field(min_length=1,max_length=128)
    kind:MemoryKind
    layer:MemoryLayer|None=None
    similarity:float=Field(ge=-1,le=1)
    reason:Literal["exact_text_duplicate","semantic_overlap"]
    requires_review:Literal[True]=True
    mutation_applied:Literal[False]=False

    @model_validator(mode="after")
    def canonical(self):
        if self.first_memory_id>=self.second_memory_id:
            raise ValueError("Invalid memory pair")
        return self


class MemoryConsolidationPlan(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    candidate_count:int=Field(ge=0,le=128)
    proposals:tuple[MemoryConsolidationProposal,...]=Field(default=(),max_length=32)
    truncated:bool=False


def compatible(left:MemorySnippet,right:MemorySnippet)->bool:
    a,b=left.metadata,right.metadata
    if a is None or b is None or a.origin=="core_verified_task" or b.origin=="core_verified_task":
        return False
    if (a.kind,a.layer,a.origin,normalize_memory_content(a.subject)) != (
        b.kind,b.layer,b.origin,normalize_memory_content(b.subject)):
        return False
    if left.memory_id in (right.related_memory_ids or ()) or right.memory_id in (left.related_memory_ids or ()):
        return False
    # Active-at-time filtering also prevents comparing disjoint historical/future windows.
    return True


def cosine(left:tuple[float,...]|None,right:tuple[float,...]|None)->float|None:
    if left is None or right is None or len(left)!=len(right) or not left:
        return None
    a,b=math.hypot(*left),math.hypot(*right)
    if not a or not b:return None
    return max(-1.,min(1.,math.fsum(x/a*(y/b) for x,y in zip(left,right,strict=True))))


def plan_consolidation(
    rows:list[tuple[MemorySnippet,tuple[float,...]|None]],*,now_ms:int,
    min_similarity:float,source_truncated:bool,
)->MemoryConsolidationPlan:
    if not math.isfinite(min_similarity) or not .95<=min_similarity<=1:
        raise ValueError("Invalid consolidation threshold")
    candidates=[(record,vector,normalize_memory_content(record.content)) for record,vector in rows
                if record.is_searchable_at("active",now_ms) and record.metadata is not None
                and record.metadata.origin!="core_verified_task"]
    proposals=[]
    for (left,lv,lt),(right,rv,rt) in combinations(candidates,2):
        if not lt or not rt or not compatible(left,right):continue
        if lt==rt:
            reason,score="exact_text_duplicate",1.
        else:
            # Semantic overlap of instructions, preferences and hypotheses may
            # invert the meaning; only exact duplicates of those are suggested.
            if left.metadata.kind not in ("fact","observation"):continue
            score=cosine(lv,rv)
            if score is None or score<min_similarity:continue
            reason="semantic_overlap"
        first,second=sorted((left.memory_id,right.memory_id))
        proposals.append(MemoryConsolidationProposal(first_memory_id=first,second_memory_id=second,
            kind=left.metadata.kind,layer=left.metadata.layer,similarity=score,reason=reason))
    proposals.sort(key=lambda pair:(pair.reason!="exact_text_duplicate",-pair.similarity,pair.first_memory_id,pair.second_memory_id))
    return MemoryConsolidationPlan(candidate_count=len(candidates),proposals=tuple(proposals[:32]),
                                   truncated=source_truncated or len(proposals)>32)
