import json
import httpx
import pytest
from galaxy_backend.lila_core.memory_model_extraction import LocalModelMemoryExtractor
from galaxy_backend.lila_core.openai_compatible import OpenAICompatibleConfig

@pytest.mark.asyncio
async def test_only_opt_in_requests_a_schema_and_keeps_verbatim_validation():
    source = "I use the cobalt stencil for the lantern register."
    config = OpenAICompatibleConfig(provider_id="test",base_url="http://127.0.0.1:1234/v1",model_id="fixture")
    wire = []
    reply = {"quote": source}
    async def handler(request):
        wire.append(json.loads(request.content))
        return httpx.Response(200,json={"choices":[{"message":{"content":json.dumps(reply)}}]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        standard = LocalModelMemoryExtractor(client,config)
        assert await standard.extract(source) is not None
        assert "response_format" not in wire[-1]
        constrained = LocalModelMemoryExtractor(client,config,structured_output=True)
        assert await constrained.extract(source) is not None
        sent = wire[-1]["response_format"]
        assert sent["type"]=="json_schema"
        schema = sent["json_schema"]["schema"]
        assert schema["required"]==["quote"] and schema["additionalProperties"] is False
        for suspect in ({"quote":"I use an invented violet pen."},{"quote":source,"extra":True},{"quote":None}):
            reply = suspect
            assert await constrained.extract(source) is None
