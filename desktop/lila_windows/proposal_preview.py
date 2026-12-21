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
