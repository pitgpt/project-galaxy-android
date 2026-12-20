"""Offline M04: deleting active memory keeps source history across a cold restart."""
import subprocess
import sys
from pathlib import Path


def _worker():
    import asyncio, io, json, os, sys
    from pathlib import Path
    from uuid import uuid4

    # A fresh Python process does not inherit pytest.ini's import search path.
    test_file = Path(__file__).resolve()
    sys.path[:0] = [str(test_file.parents[1]), str(test_file.parents[2])]

    import httpx
    from fastapi.testclient import TestClient
    from test_lila_core_api import FakeAuthenticator, FakeHttpClient, make_settings
    from test_lila_memory_live_restart_verified import _open_db, BASE, MODEL, HEADER, OWNER
    from desktop.lila_windows.client import AuthSession, ConnectionSettings, LilaClient
    from galaxy_backend.lila_core.context import ContextAssembler
    from galaxy_backend.lila_core.openai_compatible import OpenAICompatibleConfig, OpenAICompatibleModelAdapter
    from galaxy_backend.lila_core.service import CoreTurnService
    from galaxy_backend.main import create_app

    phase, path = sys.argv[1:3]
    a,b = "My build report code for Orion is ORION731.", "My build report code for Vega is VEGA942."
    prefix = "\u0417\u0430\u043f\u043e\u043c\u043d\u0438: "
    question = "What are my saved build report codes for Orion and Vega?"
    posts = []
    def fake(req):
        assert req.method == "POST" and str(req.url) == BASE + "/chat/completions"
        posts.append(json.loads(req.content))
        frames = [{"choices":[{"delta":{"content":"OK"}}]}, {"choices":[{"delta":{},"finish_reason":"stop"}]}]
        return httpx.Response(200,headers={"content-type":"text/event-stream"},text="".join("data: "+json.dumps(f)+"\n\n" for f in frames)+"data: [DONE]\n\n")
    def check_body(expect_a):
        body = posts[-1]
        messages = body["messages"]
        assert messages[-1]["role"] == "user" and messages[-1]["content"] == question
        index, = [i for i, m in enumerate(messages)
                  if m["role"] == "user" and m["content"].startswith(HEADER + " ")]
        contents = [m["content"] for m in json.loads(messages[index]["content"].split("\n", 1)[1])]
        assert sorted(contents) == sorted([a, b] if expect_a else [b]), contents
        remainder = json.dumps({**body, "messages": messages[:index] + messages[index + 1:]})
        assert "ORION731" not in remainder and "VEGA942" not in remainder
    store = _open_db(Path(path))
    upstream = httpx.AsyncClient(transport=httpx.MockTransport(fake),trust_env=False,follow_redirects=False)
    config = OpenAICompatibleConfig(provider_id="m04-local",base_url=BASE,model_id=MODEL,reasoning_off_model_id=MODEL)
    svc=CoreTurnService(ContextAssembler(store,store,memory_limit=8),OpenAICompatibleModelAdapter(upstream,config),store)
    app=create_app(settings=make_settings(),http_client=FakeHttpClient(),authenticator=FakeAuthenticator(),lila_core_service=svc,lila_memory_reader=store,lila_memory_writer=store,lila_history_reader=store)
    try:
        with TestClient(app) as api:
            def opener(req,timeout):
                result=api.request(req.get_method(),req.selector,headers=dict(req.header_items()),content=req.data)
                assert result.status_code==200,(result.status_code,result.text)
                return io.BytesIO(result.content)
            cli=LilaClient(ConnectionSettings("http://127.0.0.1:18766"),opener=opener)
            cli.session=AuthSession("user-a-token",OWNER)
            def send(chat,msg):
                assert cli.get_history(chat)==[]
                cli.stream_turn(chat,msg,str(uuid4()),lambda _:None)
            def find(code,fact):
                return [x for x in cli.search_memories(code,state="active") if x["content"]==fact]
            if phase=="a":
                send("m04-orion",prefix+a)
                send("m04-vega",prefix+b)
                ha,hb=cli.get_history("m04-orion"),cli.get_history("m04-vega")
                x,=find("ORION731",a); y,=find("VEGA942",b)
                aid,bid=x["memory_id"],y["memory_id"]
                assert aid!=bid
                assert any(row["conversation_id"]=="m04-orion" and row["message"]["content"]==prefix+a for row in cli.get_memory_evidence(aid))
                send("m04-baseline",question); check_body(True)
                assert cli.delete_memory(aid) is True and cli.delete_memory(aid) is False
                assert not find("ORION731",a)
                kept,=find("VEGA942",b)
                assert kept["memory_id"]==bid
                assert cli.get_history("m04-orion")==ha and cli.get_history("m04-vega")==hb
                print(bid)
            else:
                assert not find("ORION731",a)
                kept,=find("VEGA942",b)
                assert kept["memory_id"]==sys.argv[3]
                send("m04-after-restart",question); check_body(False)
                assert any(m["role"]=="user" and m["content"]==prefix+a for m in cli.get_history("m04-orion"))
                print("B: retained fact in memory block; deleted fact absent from request; source history intact")
    finally:
        asyncio.run(upstream.aclose())


def test_deleted_memory_stays_out_of_model_context_after_restart(tmp_path):
    path = tmp_path / "synthetic.sqlite3"

    def run(phase, *args):
        process = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve()), phase, str(path), *args],
            capture_output=True, text=True, encoding="utf-8", timeout=45,
        )
        assert process.returncode == 0, process.stdout + process.stderr
        return process.stdout.strip()

    keep_id = run("a").splitlines()[-1]
    result = run("b", keep_id)
    assert "deleted fact absent from request; source history intact" in result


if __name__ == "__main__":
    _worker()

