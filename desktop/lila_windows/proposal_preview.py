"""Cloud prototype: read only one explicit identity proposal. No review or list API."""
import re
from .client import LilaApiError

def read_proposal_preview(client,record_id):
    if not isinstance(record_id,str) or not re.fullmatch(r"proposal-[a-f0-9]{32}",record_id):
        raise ValueError("Нужен точный идентификатор предложения.")
    session=client.session
    if session is None:
        raise LilaApiError(401,"Сначала войди в аккаунт Galaxy.")
    def still_current():
        if client.session is not session:
            raise LilaApiError(409,"Подключение изменилось. Открой предложение заново.")
    def get(path):
        still_current()
        request=client._api_request("GET",path)
        still_current()
        try:
            return client._read_json(request)
        finally:
            still_current()
    record=get(f"/v1/lila/continuity/state/{record_id}")
    value=record.get("value")
    if (record.get("record_id")!=record_id or type(record.get("revision")) is not int
            or record["revision"]<1 or not isinstance(value,dict)
            or value.get("kind")!="identity_proposal"
            or value.get("status") not in {"pending","accepted","rejected"}
            or value.get("lifetime") not in {"temporary","persistent"}
            or type(value.get("expected_identity_revision")) is not int
            or value["expected_identity_revision"]<1):
        raise LilaApiError(None,"Core не подтвердил точное предложение.")
    identity=get("/v1/lila/identity")
    if type(identity.get("revision")) is not int or identity["revision"]<1:
        raise LilaApiError(None,"Core не подтвердил текущую редакцию.")
    return {"record":record,"identity":identity,
            "stale":value["expected_identity_revision"]!=identity["revision"]}


def read_proposal_directory(client,after=None):
    """Bounded owner-only proposal list. No automatic selection or mutation."""
    from urllib.parse import quote
    if after is not None and (not isinstance(after,str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,80}",after)):
        raise ValueError("Недопустимый указатель страницы.")
    session=client.session
    if session is None:raise LilaApiError(401,"Сначала войди в аккаунт Galaxy.")
    path="/v1/lila/identity/proposals?limit=25"
    if after is not None:path+="&after="+quote(after,safe="")
    if client.session is not session:raise LilaApiError(409,"Подключение изменилось.")
    response=client._read_json(client._api_request("GET",path))
    if client.session is not session:raise LilaApiError(409,"Подключение изменилось.")
    if not isinstance(response,dict) or set(response)!={"proposals","next_after"}:
        raise LilaApiError(None,"Core не подтвердил список предложений.")
    rows=response["proposals"];next_after=response["next_after"]
    if (not isinstance(rows,list) or len(rows)>25 or (next_after is not None and (
        not isinstance(next_after,str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,80}",next_after) or next_after==after))):
        raise LilaApiError(None,"Core не подтвердил страницу предложений.")
    result=[];seen=set()
    for row in rows:
        if not isinstance(row,dict):raise LilaApiError(None,"Некорректное предложение.")
        rid=row.get("record_id");revision=row.get("revision");value=row.get("value")
        if (not isinstance(rid,str) or not re.fullmatch(r"proposal-[a-f0-9]{32}",rid)
            or rid in seen or type(revision) is not int or revision<1 or not isinstance(value,dict)
            or value.get("kind")!="identity_proposal" or value.get("status") not in {"pending","accepted","rejected"}
            or value.get("origin") not in {"owner","model_hypothesis"} or not isinstance(value.get("rationale"),str)
            or not 1<=len(value["rationale"])<=1000):
            raise LilaApiError(None,"Core не подтвердил предложение в списке.")
        seen.add(rid)
        result.append({"id":rid,"revision":revision,"status":value["status"],"origin":value["origin"],
                       "rationale":value["rationale"]})
    return {"proposals":result,"next_after":next_after}
