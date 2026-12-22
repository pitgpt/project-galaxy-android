"""A client can discover only its configured execution option names, not host paths."""
import json
from dataclasses import replace
from fastapi.testclient import TestClient
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from galaxy_backend.main import create_app
from test_lila_core_api import FakeAuthenticator,FakeHttpClient,make_settings

def test_owner_execution_options_names_and_supported_checks(tmp_path):
    workspace=tmp_path/"workspace";workspace.mkdir()
    other=tmp_path/"other";other.mkdir()
    settings=replace(make_settings(),lila_agent_workspaces_json=json.dumps({"user-a":{"fixture":str(workspace)},"user-b":{"other":str(other)}}))
    app=create_app(settings=settings,authenticator=FakeAuthenticator(),http_client=FakeHttpClient(),lila_store=SqliteLilaStore(tmp_path/"core.sqlite3",b"w"*32))
    with TestClient(app) as client:
        route="/v1/lila/tasks/execution-options"
        assert client.get(route).status_code==401
        result=client.get(route,headers={"Authorization":"Bearer user-a-token"})
        assert result.status_code==200 and result.headers["cache-control"]=="no-store"
        assert result.json()["workspaces"]==["fixture"]
        assert set(result.json()["checks"])=={"directory","regular_file","sha256","git_head","git_status","git_diff"}
        assert str(workspace) not in result.text and str(other) not in result.text
        assert client.get(route,headers={"Authorization":"Bearer user-b-token"}).json()["workspaces"]==["other"]
        a2=client.get(route,params={"autonomy":"A2"},headers={"Authorization":"Bearer user-a-token"})
        assert a2.status_code==200
        assert set(a2.json()["checks"])=={"directory","regular_file","sha256","git_head","git_status","git_diff","created_empty_file","exit_zero"}
        assert a2.json()["workspaces"]==["fixture"]
        assert client.get(route,params={"autonomy":"A0"},headers={"Authorization":"Bearer user-a-token"}).status_code==422
