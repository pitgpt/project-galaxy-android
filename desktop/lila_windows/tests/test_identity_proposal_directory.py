import json
import pytest
from desktop.lila_windows.client import ConnectionSettings,LilaClient,AuthSession,LilaApiError
from desktop.lila_windows.tests.test_client import FakeResponse
from desktop.lila_windows.proposal_preview import read_proposal_directory

RID="proposal-"+"a"*32

def payload():
    return {"proposals":[{"record_id":RID,"revision":1,"value":{"kind":"identity_proposal",
        "status":"pending","origin":"owner","rationale":"Fixture proposal"}}],"next_after":None}

def client_for(value,change_session=False):
    calls=[]
    def opener(request,timeout):
        calls.append(request)
        if change_session:client.session=AuthSession("other-token","owner-b")
        return FakeResponse(json.dumps(value).encode())
    client=LilaClient(ConnectionSettings("http://127.0.0.1:8000"),opener=opener)
    client.session=AuthSession("test-token","owner-a")
    return client,calls

def test_read_only_directory_preserves_exact_id_and_can_page():
    client,calls=client_for(payload())
    got=read_proposal_directory(client,after="old-record")
    assert got["proposals"][0]["id"]==RID
    assert got["next_after"] is None
    assert calls[0].method=="GET"
    assert calls[0].selector=="/v1/lila/identity/proposals?limit=25&after=old-record"

def test_rejects_nonproposal_and_session_switch():
    bad=payload();bad["proposals"][0]["value"]["kind"]="goal"
    client,_=client_for(bad)
    with pytest.raises(LilaApiError):read_proposal_directory(client)
    client,_=client_for(payload(),change_session=True)
    with pytest.raises(LilaApiError):read_proposal_directory(client)
