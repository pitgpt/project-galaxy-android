"""Desktop can read the owner's bounded chat directory without changing Core state."""
import json
import pytest
from desktop.lila_windows.client import ConnectionSettings,LilaClient,AuthSession,LilaApiError
from desktop.lila_windows.tests.test_client import FakeResponse

def make_client(result):
    calls=[]
    def opener(request,timeout):
        calls.append(request)
        return FakeResponse(json.dumps(result).encode())
    client=LilaClient(ConnectionSettings("http://127.0.0.1:8000"),opener=opener)
    client.session=AuthSession("test-token","owner-a")
    return client,calls

def test_directory_uses_only_authenticated_read_and_returns_page():
    value={"conversations":[{"conversation_id":"chat-a","last_activity_epoch_millis":123}],"next_offset":1}
    client,calls=make_client(value)
    assert client.list_conversations(limit=1)==value
    assert len(calls)==1 and calls[0].method=="GET"
    assert calls[0].selector=="/v1/lila/conversations?limit=1&offset=0"
    assert calls[0].get_header("Authorization")=="Bearer test-token"

@pytest.mark.parametrize("value",[
    {"conversations":[{"conversation_id":"chat-a","last_activity_epoch_millis":123},{"conversation_id":"chat-a","last_activity_epoch_millis":124}],"next_offset":None},
    {"conversations":[{"conversation_id":"chat-a","last_activity_epoch_millis":-1}],"next_offset":None},
    {"conversations":[{"conversation_id":"chat-a","last_activity_epoch_millis":123,"content":"private"}],"next_offset":None},
    {"conversations":[{"conversation_id":"chat-a","last_activity_epoch_millis":123}],"next_offset":99},
])
def test_directory_rejects_malformed_page(value):
    client,_=make_client(value)
    with pytest.raises(LilaApiError):client.list_conversations(limit=2)


def test_image_directory_uses_separate_authenticated_read():
    value={"conversations":[{"conversation_id":"image-chat","last_activity_epoch_millis":321}],"next_offset":None}
    client,calls=make_client(value)
    assert client.list_conversations(image_chats=True)==value
    assert len(calls)==1 and calls[0].method=="GET"
    assert calls[0].selector=="/v1/lila/image-conversations?limit=30&offset=0"
    assert calls[0].get_header("Authorization")=="Bearer test-token"
