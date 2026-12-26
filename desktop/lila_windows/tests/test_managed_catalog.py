import json
import unittest
from desktop.lila_windows.client import ConnectionSettings, LilaClient


class Response:
    def __init__(self, value):
        self.value = json.dumps(value).encode()
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass
    def read(self, size):
        return self.value[:size]


class ManagedCatalogTests(unittest.TestCase):
    def test_only_local_providers_are_probed_and_models_are_managed(self):
        calls = []
        def opener(request, timeout):
            calls.append((request.method, request.full_url))
            if request.full_url.endswith("/providers"):
                return Response({"providers": [
                    {"enabled": True, "provider_id": "local", "provider_type": "local", "model_id": "a"},
                    {"enabled": True, "provider_id": "remote", "provider_type": "cloud", "model_id": "b"}]})
            if request.full_url.endswith("/local/probe"):
                return Response({"model_discovery_supported": True, "model_ids": ["a", "qwen"]})
            raise AssertionError(request.full_url)
        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=opener)
        client.connect_local("lila_" + "A" * 43)
        models = client.list_desktop_models()
        self.assertEqual([x["model_id"] for x in models], ["a", "qwen"])
        self.assertTrue(all(x["managed"] for x in models))
        self.assertFalse(any("remote" in url for _, url in calls))

    def test_operator_fallback_without_registered_providers(self):
        def opener(request, timeout):
            if request.full_url.endswith("/providers"):
                return Response({"providers": []})
            if request.full_url.endswith("/models"):
                return Response({"provider_id": "operator", "models": [{"id": "qwen"}]})
            raise AssertionError(request.full_url)
        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=opener)
        client.connect_local("lila_" + "A" * 43)
        self.assertFalse(client.list_desktop_models()[0]["managed"])

    def test_disabled_or_cloud_registry_never_falls_back_to_operator(self):
        for provider in ({"enabled": False, "provider_type": "local"},
                         {"enabled": True, "provider_type": "cloud"}):
            def opener(request, timeout):
                if request.full_url.endswith("/providers"):
                    return Response({"providers": [provider]})
                raise AssertionError(request.full_url)
            client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=opener)
            client.connect_local("lila_" + "A" * 43)
            self.assertEqual(client.list_desktop_models(), [])
