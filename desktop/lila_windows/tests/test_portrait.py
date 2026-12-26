import json
import os
import queue
import subprocess
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen, Request
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from desktop.lila_windows import portrait_scene


def event(kind, payload):
    return {"version": 1, "event_id": str(uuid4()), "type": kind, "payload": payload}


class PortraitTests(unittest.TestCase):
    def setUp(self):
        self.scene = portrait_scene.PortraitSceneServer()

    def tearDown(self):
        self.scene.close()

    def test_art_and_state_are_local_and_allowlisted(self):
        with urlopen(self.scene.url) as response:
            html = response.read().decode()
            self.assertIn("<svg", html)
            self.assertIn("Content-Security-Policy", response.headers)
            self.assertNotIn("https://", html)
        self.scene.apply_events([event("avatar.emotion", {"emotion": "happy", "intensity": .8})])
        self.scene.set_speaking(True)
        with urlopen(self.scene.url + "state") as response:
            state = json.load(response)
        self.assertEqual(state["emotion"], "happy")
        self.assertTrue(state["speaking"])
        with self.assertRaises(HTTPError) as error:
            urlopen(self.scene.url + "../private")
        error.exception.close()
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(self.scene.url, headers={"Host": "example.com"}))
        error.exception.close()

    def test_unavailable_actions_do_not_change_state(self):
        self.scene.apply_events([event("avatar.action", {"action": "file.open", "parameters": {"path": "x"}})])
        self.assertEqual(self.scene.engine.state.revision, 0)
        self.scene.apply_events([event("avatar.action", {"action": "pose.set", "parameters": {"pose_id": "tilt"}})])
        self.assertEqual(self.scene.engine.state.pose_id, "tilt")


@unittest.skipUnless(os.name == "nt" and os.environ.get("LILA_AVATAR_HOST"), "Native Windows host required")
class NativePortraitTests(unittest.TestCase):
    def test_native_portrait_animation(self):
        probe = """
  if (state.revision && ++window.lilaProbeFrame % 10 === 0) {
   const sample = {revision: state.revision, head: el("head").getAttribute("transform"),
     mouth: el("mouth").getAttribute("d"), speaking: !!state.speaking};
   fetch("probe?data=" + encodeURIComponent(JSON.stringify(sample))).catch(() => {});
  }
"""
        script = ("window.lilaProbeFrame = 0;\n" + portrait_scene.SCRIPT).replace('  window.lilaSceneStatus = "ready";', probe + '  window.lilaSceneStatus = "ready";')
        with patch.object(portrait_scene, "SCRIPT", script):
            scene = portrait_scene.PortraitSceneServer()
            samples = queue.Queue()
            base = scene.server.RequestHandlerClass
            class Probe(base):
                def do_GET(self):
                    parsed = urlsplit(self.path)
                    if parsed.path == scene.prefix + "probe":
                        samples.put(json.loads(parse_qs(parsed.query)["data"][0]))
                        self.send_response(204)
                        self.end_headers()
                    else:
                        super().do_GET()
            scene.server.RequestHandlerClass = Probe
            process = None
            try:
                process = subprocess.Popen([os.environ["LILA_AVATAR_HOST"], scene.url],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
                lines = queue.Queue()
                threading.Thread(target=lambda: [lines.put(s.strip()) for s in process.stdout], daemon=True).start()
                self.assertEqual(lines.get(timeout=30), "READY")
                scene.apply_events([event("avatar.emotion", {"emotion": "curious", "intensity": .8})])
                scene.set_speaking(True)
                deadline = time.monotonic() + 12
                while time.monotonic() < deadline:
                    sample = samples.get(timeout=5)
                    if sample["revision"] == 1 and sample["speaking"]:
                        self.assertIn("rotate", sample["head"])
                        self.assertIn("M166", sample["mouth"])
                        break
                else:
                    self.fail("No animated portrait frame")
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
