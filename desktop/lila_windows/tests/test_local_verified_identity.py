"""Desktop must use the authenticated Core owner, not a local-owner constant."""
import io,json,urllib.error
import pytest
from desktop.lila_windows.client import ConnectionSettings,LilaApiError,LilaClient,stable_conversation_id
from desktop.lila_windows.tests.test_client import FakeResponse

def test_local_owner_and_main_conversation_come_from_core():
    calls=[]
    def opener(request,timeout):
        calls.append(request)
        if '/client-session?' in request.full_url:
            return FakeResponse(json.dumps({"owner_id":"owner-second","character_id":"galaxy.default",
                "conversation_id":stable_conversation_id("owner-second")}).encode())
        return FakeResponse(b'{"providers":[]}')
    client=LilaClient(ConnectionSettings("http://127.0.0.1:8000"),opener=opener)
    client.connect_local("lila_"+"X"*43)
    assert client.session.user_id=="owner-second"
    assert len(calls)==1 and '/client-session?' in calls[0].full_url

@pytest.mark.parametrize("kind",["wrong-chat","missing"])
def test_failed_owner_confirmation_clears_session_and_never_opens_history(kind):
    calls=[]
    def opener(request,timeout):
        calls.append(request)
        if '/client-session?' in request.full_url:
            if kind=="missing":
                raise urllib.error.HTTPError(request.full_url,404,"missing",{},io.BytesIO(b"{}"))
            return FakeResponse(json.dumps({"owner_id":"owner-second","character_id":"galaxy.default",
                "conversation_id":stable_conversation_id("local-owner")}).encode())
        return FakeResponse(b'{"providers":[]}')
    client=LilaClient(ConnectionSettings("http://127.0.0.1:8000"),opener=opener)
    with pytest.raises(LilaApiError):
        client.connect_local("lila_"+"X"*43)
    assert client.session is None
    assert len(calls)==1 and not any('/messages' in r.full_url for r in calls)
