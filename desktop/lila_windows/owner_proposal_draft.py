"""Owner-authored proposal draft, never a direct identity update."""
from dataclasses import dataclass,field
import re
from threading import Lock
from .client import LilaApiError
_FIELDS={
    "characteristics":12,"interaction_preferences":12,"behavioral_principles":12,
    "communication_style":8,"relationship_context":8,"dispositions":8,
}
@dataclass
class Draft:
    client:object=field(repr=False)
    session:object=field(repr=False)
    revision:int
    attributes:tuple=field(repr=False)
    _used:bool=field(default=False,init=False,repr=False)
    _guard:object=field(default_factory=Lock,init=False,repr=False)

def open_draft(client):
    if not client.settings.is_local or client.session is None:
        raise LilaApiError(401,"Нужно активное локальное подключение к Core.")
    session=client.session
    request=client._api_request("GET","/v1/lila/identity")
    if client.session is not session:
        raise LilaApiError(409,"Подключение изменилось.")
    data=client._read_json(request)
    if client.session is not session:
        raise LilaApiError(409,"Подключение изменилось.")
    attrs=data.get("attributes");rev=data.get("revision")
    if type(rev) is not int or rev<1 or not isinstance(attrs,dict) or set(attrs)!=set(_FIELDS):
        raise LilaApiError(None,"Core не подтвердил точную редакцию идентичности.")
    if any(not isinstance(attrs[k],list) or len(attrs[k])>limit or
           not all(isinstance(line,str) and 1<=len(line)<=240 for line in attrs[k]) for k,limit in _FIELDS.items()):
        raise LilaApiError(None,"Core вернул неожиданную структуру полей.")
    return Draft(client,session,rev,tuple((k,tuple(attrs[k])) for k in _FIELDS))

def save_draft(client,draft,text,*,confirmed):
    if confirmed is not True:raise TypeError("Нужно явно создать предложение.")
    if not isinstance(text,str) or not 1<=len(text.strip())<=240 or not text.strip().isprintable():
        raise ValueError("Добавь одну строку длиной от 1 до 240 знаков.")
    line=text.strip(); attrs={k:list(values) for k,values in draft.attributes}
    styles=attrs["communication_style"]
    if line in styles:raise ValueError("Эта строка уже есть в текущей редакции.")
    if len(styles)>=_FIELDS["communication_style"]:raise ValueError("В текущем черновике некуда добавить строку.")
    styles.append(line)
    body={"expected_identity_revision":draft.revision,"attributes":attrs,"origin":"owner",
          "rationale":"Предложение владельца из Desktop","significance":"minor","lifetime":"persistent","evidence":[]}
    with draft._guard:
        if draft._used or client is not draft.client or client.session is not draft.session:
            raise LilaApiError(409,"Открой новый черновик.")
        draft._used=True
    request=client._api_request("POST","/v1/lila/identity/proposals",body)
    if client.session is not draft.session:raise LilaApiError(409,"Подключение изменилось.")
    response=client._read_json(request)
    if client.session is not draft.session:raise LilaApiError(409,"Подключение изменилось.")
    rid=response.get("record_id"); value=response.get("value")
    if (not isinstance(rid,str) or not re.fullmatch(r"proposal-[a-f0-9]{32}",rid)
        or type(response.get("revision")) is not int or response["revision"]!=1
        or not isinstance(value,dict) or value.get("kind")!="identity_proposal" or value.get("status")!="pending"
        or any(value.get(k)!=v for k,v in body.items())):
        raise LilaApiError(None,"Core не подтвердил создание точного предложения. Не отправляю повторно.")
    return rid
