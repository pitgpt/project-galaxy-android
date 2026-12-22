"""Desktop can inspect proposed duplicates without changing memory."""
import json
import pytest
from desktop.lila_windows.client import ConnectionSettings,LilaClient,AuthSession,LilaApiError
from desktop.lila_windows.tests.test_client import FakeResponse

def fixture():
    item={"first_memory_id":"a","second_memory_id":"b","kind":"fact","layer":"semantic",
          "similarity":1.0,"reason":"exact_text_duplicate","requires_review":True,"mutation_applied":False}
    return {"candidate_count":2,"proposals":[item],"truncated":False}

def client_for(value):
    calls=[]
    def opener(request,timeout):
        calls.append(request)
        return FakeResponse(json.dumps(value).encode())
    client=LilaClient(ConnectionSettings("http://127.0.0.1:8000"),opener=opener)
    client.session=AuthSession("test-token","owner-a")
    return client,calls

def test_consolidation_review_and_record_inspection_are_read_only():
    item=fixture()
    client,calls=client_for(item)
    assert client.list_memory_consolidation_proposals()==item
    assert calls[0].method=="GET" and calls[0].selector=="/v1/lila/memory/consolidation/proposals"
    record={"memory_id":"a","content":"fixture","state":"active"}
    client,calls=client_for(record)
    assert client.get_memory_record("a")==record
    assert calls[0].method=="GET" and calls[0].selector=="/v1/lila/memories/a"

@pytest.mark.parametrize("mod",[
    {"mutation_applied":True},{"requires_review":False},{"second_memory_id":"a"},{"similarity":2},{"content":"secret"}
])
def test_rejects_mutation_or_malformed_review(mod):
    value=fixture();value["proposals"][0].update(mod)
    client,_=client_for(value)
    with pytest.raises(LilaApiError):client.list_memory_consolidation_proposals()
