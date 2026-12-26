"""Opt-in Windows/WebView2 test. Requires a locally licensed Hiyori bundle and host."""
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from desktop.lila_windows import live2d_scene as scene_module


@unittest.skipUnless(os.name == "nt" and os.environ.get("LILA_HIYORI_EVALUATION")
                     and os.environ.get("LILA_AVATAR_HOST"), "Local licensed Windows assets required")
class NativeHiyoriTest(unittest.TestCase):
    def test_rendered_expression_and_motion(self):
        with tempfile.TemporaryDirectory(prefix="lila-native-test-") as directory:
            root = Path(directory) / "avatar"
            shutil.copytree(os.environ["LILA_HIYORI_EVALUATION"], root)
            manifest_path = root / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["parameter_expressions"] = {
                "happy": {"ParamMouthForm": 1, "ParamEyeLSmile": 1},
                "sad": {"ParamMouthForm": -0.8},
            }
            manifest["walk_parameters"] = {"ParamBodyAngleX": 5}
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            js = scene_module._SCENE
            start = "    let speaking = false, currentState = {};"
            assert js.count(start) == 1
            js = js.replace(start, "    let speaking = false, currentState = {}, probeCount = 0;")
            needle = "    });\n    app.stage.addChild(model);"
            assert js.count(needle) == 1
            probe = """      if (currentState.revision > 0 && probeCount++ % 10 === 0) {
        const sample = {revision: currentState.revision, motion: currentState.motion,
          mouth: core.getParameterValueById("ParamMouthForm"),
          smile: core.getParameterValueById("ParamEyeLSmile"),
          body: core.getParameterValueById("ParamBodyAngleX"),
          mouthOpen: core.getParameterValueById("ParamMouthOpenY")};
        fetch("state?probe=" + encodeURIComponent(JSON.stringify(sample))).catch(() => {});
      }
"""
            js = js.replace(needle, probe + needle)
            with patch.object(scene_module, "_SCENE", js):
                scene = scene_module.Live2DSceneServer(scene_module.Live2DBundle.load(root))
                samples = queue.Queue()
                base_handler = scene.server.RequestHandlerClass

                class ProbeHandler(base_handler):
                    def do_GET(self):
                        query = parse_qs(urlsplit(self.path).query)
                        if "probe" in query:
                            samples.put(json.loads(query["probe"][0]))
                            self.send_response(204)
                            self.end_headers()
                        else:
                            super().do_GET()

                scene.server.RequestHandlerClass = ProbeHandler
                process = None
                try:
                    process = subprocess.Popen(
                        [os.environ["LILA_AVATAR_HOST"], scene.url], stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
                    lines = queue.Queue()
                    threading.Thread(target=lambda: [lines.put(s.strip()) for s in process.stdout],
                                     daemon=True).start()
                    self.assertEqual(lines.get(timeout=30), "READY")

                    def event(kind, payload):
                        scene.apply_events([{"version": 1, "event_id": str(uuid4()),
                                             "type": kind, "payload": payload}])

                    def revision(number):
                        deadline = time.monotonic() + 10
                        while time.monotonic() < deadline:
                            try:
                                sample = samples.get(timeout=1)
                            except queue.Empty:
                                continue
                            if sample["revision"] == number:
                                return sample
                        self.fail(f"No rendered sample for revision {number}")

                    event("avatar.emotion", {"emotion": "happy", "intensity": 0.8})
                    happy = revision(1)
                    self.assertGreater(happy["mouth"], 0.3)
                    self.assertGreater(happy["smile"], 0.3)
                    event("avatar.action", {"action": "motion.set", "parameters": {"motion": "walk"}})
                    walk = revision(2)
                    self.assertEqual(walk["motion"], "walk")
                    bodies = [walk["body"]]
                    deadline = time.monotonic() + 5
                    while len(bodies) < 3 and time.monotonic() < deadline:
                        sample = revision(2)
                        bodies.append(sample["body"])
                    self.assertGreater(max(bodies) - min(bodies), 0.1)
                    event("avatar.emotion", {"emotion": "sad", "intensity": 0.8})
                    self.assertLess(revision(3)["mouth"], 0)
                    scene.set_speaking(True)
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        if revision(3)["mouthOpen"] > 0.3:
                            break
                    else:
                        self.fail("No speaking mouth movement")
                    scene.set_speaking(False)
                finally:
                    if process:
                        process.stdin.close()
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                        process.stdout.close()
                    scene.close()
