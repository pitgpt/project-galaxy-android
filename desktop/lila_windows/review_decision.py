"""Isolated decision transport prototype. Not connected to a product widget."""
from dataclasses import dataclass,field
from threading import Lock
from .proposal_preview import read_proposal_preview,LilaApiError

@dataclass
class ReviewTicket:
    client:object=field(repr=False)
    session:object=field(repr=False)
    record_id:str
    revision:int
    pending:bool
    persistent:bool
    stale:bool
    preview:dict=field(repr=False)
    _used:bool=field(default=False,init=False,repr=False)
    _guard:object=field(default_factory=Lock,init=False,repr=False)

def inspect_for_review(client,record_id):
    session=client.session
    preview=read_proposal_preview(client,record_id)
    if client.session is not session:
        raise LilaApiError(409,"Подключение изменилось. Открой предложение заново.")
    record=preview["record"];value=record["value"]
    return ReviewTicket(client,session,record_id,record["revision"],value["status"]=="pending",
                        value["lifetime"]=="persistent",preview["stale"],preview)

def send_decision(client,ticket,*,accept):
    if type(accept) is not bool:
        raise TypeError("Требуется явное решение.")
    with ticket._guard:
        if ticket._used or client is not ticket.client or client.session is not ticket.session or not ticket.pending:
            raise LilaApiError(409,"Открой предложение заново.")
        if accept and (ticket.stale or not ticket.persistent):
            raise LilaApiError(409,"Это предложение нельзя применить.")
        ticket._used=True
    request=client._api_request("POST",f"/v1/lila/identity/proposals/{ticket.record_id}/review",{"accept":accept})
    if client.session is not ticket.session:
        raise LilaApiError(409,"Подключение изменилось. Открой предложение заново.")
    response=client._read_json(request)
    if client.session is not ticket.session:
        raise LilaApiError(409,"Подключение изменилось. Открой предложение заново.")
    value=response.get("value")
    if (response.get("record_id")!=ticket.record_id or type(response.get("revision")) is not int
            or response["revision"]!=ticket.revision+1 or not isinstance(value,dict)
            or value.get("kind")!="identity_proposal"
            or value.get("status")!=("accepted" if accept else "rejected")):
        raise LilaApiError(None,"Core не подтвердил точный результат. Открой предложение заново.")
    return response
