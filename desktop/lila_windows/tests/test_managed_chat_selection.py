"""Owner-managed Desktop chats restore Core's own selection without writing it."""
import json,queue
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from desktop.lila_windows.app import LilaDesktopApp
from desktop.lila_windows.client import ConnectionSettings,LilaClient,AuthSession
from desktop.lila_windows.tests.test_client import FakeResponse

class Variable:
    def __init__(self,value=""):self.value=value
    def get(self):return self.value
    def set(self,value):self.value=value

class ImmediateThread:
    def __init__(self,*,target,daemon):self.target=target
    def start(self):self.target()

def app_fixture(selected, catalog):
    requests=[]
    def opener(request,timeout):
        path=request.selector
        requests.append((request.method,path))
        if path.endswith("/messages?limit=20"):
            value={"conversation_id":"main","messages":[{"role":"assistant","content":"Saved answer"}]}
        elif path.endswith("/providers"):
            value={"providers":catalog}
        elif path.endswith("/model"):
            value=selected
        else:raise AssertionError(path)
        return FakeResponse(json.dumps(value).encode())
    client=LilaClient(ConnectionSettings("http://127.0.0.1:8000"),opener=opener)
    client.session=AuthSession("test-token","owner-a")
    app=object.__new__(LilaDesktopApp)
    app.client=client;app.navigation_generation=1;app.conversation_id="other";app.main_conversation_id="main"
    app._managed_local_catalog=True;app.operation_busy=False
    app.model_choice=Variable("other-provider — cloud — other-model")
    app.providers=[]
    app.events=queue.Queue();app.root=SimpleNamespace(after=lambda *args:None)
    app._navigation_allowed=lambda:True
    app._clear_images=lambda:None
    app._sync_task_window_chat=lambda:None
    app._reset_conversation=lambda history:setattr(app,"history",history)
    app._render_history=lambda history:setattr(app,"history",history)
    app._busy=lambda *args:None
    return app,requests

def provider(enabled=True):
    return {"provider_id":"cloud-fixture","provider_type":"cloud","model_id":"configured-default",
            "capabilities":["chat"],"timeout_seconds":30.0,"enabled":enabled,"has_api_key":False}

def test_reopening_chat_restores_exact_saved_discovered_model_without_overwrite():
    selection={"conversation_id":"main","selected":True,"provider_id":"cloud-fixture","model_id":"saved-model"}
    app,requests=app_fixture(selection,[provider()])
    with patch("desktop.lila_windows.app.threading.Thread",ImmediateThread):
        app._switch_chat("main",new=False)
    app._drain_events()
    assert app.history==[{"role":"assistant","content":"Saved answer"}]
    assert app.model_choice.get()=="cloud-fixture — cloud — saved-model"
    assert app._selected_provider()["model_id"]=="saved-model"
    assert all(method=="GET" for method,_ in requests)
    assert any(path.endswith("/model") for _,path in requests)

@pytest.mark.parametrize("selection,catalog",[
    ({"conversation_id":"main","selected":False,"provider_id":None,"model_id":None},[provider()]),
    ({"conversation_id":"main","selected":True,"provider_id":"cloud-fixture","model_id":"saved-model"},[provider(False)]),
    ({"conversation_id":"different-chat","selected":True,"provider_id":"cloud-fixture","model_id":"saved-model"},[provider()]),
])
def test_unconfirmed_or_disabled_route_leaves_history_readable_and_model_unselected(selection,catalog):
    app,requests=app_fixture(selection,catalog)
    with patch("desktop.lila_windows.app.threading.Thread",ImmediateThread):
        app._switch_chat("main",new=False)
    app._drain_events()
    assert app.history[0]["content"]=="Saved answer"
    assert app._selected_provider() is None
    assert all(method=="GET" for method,_ in requests)
