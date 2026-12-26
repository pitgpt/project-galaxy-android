import json
from pathlib import Path
import tempfile
import unittest
import urllib.error
import urllib.request
from uuid import uuid4

from desktop.lila_windows.live2d_scene import Live2DBundle, Live2DSceneServer


def fixture(root):
    (root / "runtime").mkdir()
    for name in ("pixi.min.js", "live2dcubismcore.min.js", "cubism4.min.js"):
        (root / "runtime" / name).write_text("// fixture", encoding="utf-8")
    (root / "character").mkdir()
    for name in ("model.moc3", "texture.png", "idle.motion3.json"):
        (root / "character" / name).write_bytes(b"fixture")
    (root / "character" / "test.model3.json").write_text(json.dumps({
        "FileReferences": {"Moc": "model.moc3", "Textures": ["texture.png"],
                           "Motions": {"Idle": [{"File": "idle.motion3.json"}]}}
    }), encoding="utf-8")
    manifest = {"version": 1, "look_id": "test", "model": "character/test.model3.json",
                "expressions": {"happy": "Smile"}, "motions": {"idle": {"group": "Idle", "index": 0}},
                "poses": {}}
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


class Live2DSceneTests(unittest.TestCase):
    def test_bundle_and_loopback_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture(root)
            (root / "private.json").write_text("{}", encoding="utf-8")
            server = Live2DSceneServer(Live2DBundle.load(root))
            try:
                def get(path):
                    with urllib.request.urlopen(server.url + path, timeout=3) as response:
                        return response.read()
                self.assertIn(b"Live2DModel", get("scene.js"))
                self.assertEqual(json.loads(get("config"))["model"], "model/character/test.model3.json")
                server.set_speaking(True)
                self.assertTrue(json.loads(get("state"))["speaking"])
                server.set_speaking(False)
                server.apply_events([{"version": 1, "event_id": str(uuid4()), "type": "avatar.emotion",
                                      "payload": {"emotion": "happy", "intensity": 0.7}}])
                self.assertEqual(json.loads(get("state"))["emotion"], "happy")
                self.assertEqual(get("model/character/texture.png"), b"fixture")
                for path in ("model/private.json", "model/%2e%2e/manifest.json", "runtime/other.js"):
                    with self.assertRaises(urllib.error.HTTPError) as error:
                        get(path)
                    self.assertEqual(error.exception.code, 404)
                    error.exception.close()
            finally:
                server.close()

    def test_parameter_controls_are_validated_and_exposed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = fixture(root)
            manifest["parameter_expressions"] = {"happy": {"ParamMouthForm": 1}}
            manifest["walk_parameters"] = {"ParamBodyAngleX": 5}
            path = root / "manifest.json"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            server = Live2DSceneServer(Live2DBundle.load(root))
            try:
                with urllib.request.urlopen(server.url + "config", timeout=3) as response:
                    config = json.load(response)
                self.assertEqual(config["parameter_expressions"]["happy"]["ParamMouthForm"], 1)
                result = server.engine.apply_core_event({"version": 1, "event_id": str(uuid4()),
                    "type": "avatar.action", "payload": {"action": "motion.set", "parameters": {"motion": "walk"}}})
                self.assertEqual(result, "applied")
            finally:
                server.close()
            for controls in ({"happy": {"bad/id": 1}}, {"unknown": {"ParamMouthForm": 1}},
                             {"happy": {"ParamMouthForm": float("nan")}},
                             {"happy": {"ParamMouthForm": True}}):
                manifest["parameter_expressions"] = controls
                path.write_text(json.dumps(manifest), encoding="utf-8")
                with self.assertRaises(ValueError):
                    Live2DBundle.load(root)

    def test_rejects_external_and_traversal_references(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture(root)
            model = root / "character/test.model3.json"
            for reference in ("https://example.com/model.moc3", "../private.moc3", "C:/secret.moc3"):
                model.write_text(json.dumps({"FileReferences": {"Moc": reference}}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    Live2DBundle.load(root)
