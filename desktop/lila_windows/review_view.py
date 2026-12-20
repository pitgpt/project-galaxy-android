"""Presentation model for a separately staged identity review window."""
from dataclasses import dataclass
import unicodedata

_FIELDS={
    "characteristics":"Характеристики",
    "interaction_preferences":"Предпочтения взаимодействия",
    "behavioral_principles":"Принципы поведения",
    "communication_style":"Стиль общения",
    "relationship_context":"Контекст отношений",
    "dispositions":"Установки",
}

@dataclass(frozen=True)
class ReviewView:
    details:str
    changes:tuple
    accept:bool
    reject:bool

def _safe(value):
    return "".join((f"\\u{ord(c):04x}" if unicodedata.category(c) in {"Cf","Cc"} else c) for c in value)

def _values(mapping,k):
    values=mapping.get(k,())
    if not isinstance(values,(list,tuple)) or not all(isinstance(v,str) for v in values):
        raise ValueError("Core не подтвердил структуру полей.")
    return tuple(values)

def review_view(ticket):
    identity=ticket.preview["identity"];value=ticket.preview["record"]["value"]
    former=identity["attributes"];proposed=value["attributes"]
    if not isinstance(former,dict) or not isinstance(proposed,dict) or (set(former)|set(proposed))-set(_FIELDS):
        raise ValueError("Core вернул неизвестные поля. Просмотр отменён.")
    changes=tuple((key,before,after) for key in _FIELDS
                  if (before:=_values(former,key))!=(after:=_values(proposed,key)))
    origin={"owner":"Владелец","model_hypothesis":"Гипотеза модели"}.get(value["origin"],"Неизвестный источник")
    lines=[f"Предложение {ticket.record_id} · редакция {ticket.revision}",
           f"Текущая редакция идентичности: {identity['revision']}",f"Источник: {origin}",
           f"Обоснование: {_safe(value['rationale'])}","Постоянное" if ticket.persistent else "Временное"]
    if ticket.stale: lines.append("Исходная редакция устарела. Сохранить это изменение нельзя.")
    if not ticket.pending: lines.append("Решение по предложению уже вынесено.")
    for key,before,after in changes:
        def listing(items):return "; ".join(_safe(v) for v in items) if items else "—"
        lines.extend(("",_FIELDS[key],"Было: "+listing(before),"Предлагается: "+listing(after)))
    return ReviewView("\n".join(lines),changes,
                      bool(changes and ticket.pending and ticket.persistent and not ticket.stale),
                      bool(ticket.pending))
