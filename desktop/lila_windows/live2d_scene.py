"""Offline Cubism renderer transport. Runtime and model must be supplied under their own licenses."""
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import threading
from urllib.parse import quote, unquote, urlsplit

from .avatar import AvatarEngine, EMOTIONS

_RUNTIME = ("pixi.min.js", "live2dcubismcore.min.js", "cubism4.min.js")
_EXTENSIONS = {".json", ".moc3", ".png", ".jpg", ".jpeg", ".webp", ".wav", ".mp3", ".m4a"}
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")


def _file(root: Path, relative: str, extensions: set[str]) -> Path:
    if not isinstance(relative, str) or not relative or "\\" in relative or ":" in relative:
        raise ValueError("Invalid asset path")
    parts = relative.split("/")
    if any(not re.fullmatch(r"[A-Za-z0-9_.-]+", part) or part in (".", "..") for part in parts):
        raise ValueError("Invalid asset path")
    root = root.resolve()
    path = root.joinpath(*parts).resolve()
    if not path.is_relative_to(root) or not path.is_file() or path.suffix.lower() not in extensions:
        raise ValueError("Missing or unsupported asset")
    return path


def _identifier(value):
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _name(value):
    return isinstance(value, str) and 0 < len(value) <= 128 and all(ord(c) >= 32 for c in value)


def _motion(value):
    return (isinstance(value, dict) and set(value) == {"group", "index"}
            and _name(value["group"]) and type(value["index"]) is int and 0 <= value["index"] < 1000)


@dataclass(frozen=True)
class Live2DBundle:
    root: Path
    look_id: str
    model: str
    expressions: dict
    motions: dict
    poses: dict
    files: frozenset[str]
    parameter_expressions: dict
    walk_parameters: dict

    @classmethod
    def load(cls, root: Path):
        root = root.resolve()
        manifest = _file(root, "manifest.json", {".json"})
        if manifest.stat().st_size > 65536:
            raise ValueError("Manifest too large")
        data = json.loads(manifest.read_text(encoding="utf-8"))
        required = {"version", "look_id", "model", "expressions", "motions", "poses"}
        if not isinstance(data, dict) or not required <= set(data) or set(data) - required - {"parameter_expressions", "walk_parameters"}:
            raise ValueError("Invalid manifest")
        if type(data["version"]) is not int or data["version"] != 1 or not _identifier(data["look_id"]):
            raise ValueError("Unsupported manifest")
        model = data["model"]
        model_file = _file(root, model, {".json"})
        if not model.endswith(".model3.json") or model_file.stat().st_size > 1048576:
            raise ValueError("Invalid Cubism model")
        for runtime in _RUNTIME:
            _file(root, "runtime/" + runtime, {".js"})
        expressions, motions, poses = data["expressions"], data["motions"], data["poses"]
        if not all(isinstance(value, dict) and len(value) <= 64 for value in (expressions, motions, poses)):
            raise ValueError("Invalid mappings")
        if not all(k in EMOTIONS and _name(v) for k, v in expressions.items()):
            raise ValueError("Invalid expressions")
        if not all(k in ("idle", "walk") and _motion(v) for k, v in motions.items()):
            raise ValueError("Invalid motions")
        if not all(_identifier(k) and _motion(v) for k, v in poses.items()):
            raise ValueError("Invalid poses")
        parameter_expressions = data.get("parameter_expressions", {})
        walk_parameters = data.get("walk_parameters", {})
        def parameters(value):
            return (isinstance(value, dict) and len(value) <= 16 and
                    all(isinstance(k, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", k)
                        and type(v) in (int, float) and math.isfinite(v) and abs(v) <= 100
                        for k, v in value.items()))
        if (not isinstance(parameter_expressions, dict) or
            not all(k in EMOTIONS and parameters(v) for k, v in parameter_expressions.items()) or
            not parameters(walk_parameters)):
            raise ValueError("Invalid parameter controls")
        model_data = json.loads(model_file.read_text(encoding="utf-8"))
        refs = model_data.get("FileReferences") if isinstance(model_data, dict) else None
        if not isinstance(refs, dict) or not isinstance(refs.get("Moc"), str):
            raise ValueError("Invalid Cubism references")
        def verify(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    if key in ("Moc", "File", "Physics", "Pose", "DisplayInfo", "UserData", "Sound"):
                        check(child)
                    elif key == "Textures":
                        if not isinstance(child, list):
                            raise ValueError("Invalid textures")
                        for item in child:
                            check(item)
                    else:
                        verify(child)
            elif isinstance(value, list):
                for item in value:
                    verify(item)
        files = {model}
        def check(value):
            relative = PurePosixPath(model).parent / value if isinstance(value, str) else None
            if relative is None:
                raise ValueError("Invalid model reference")
            file = _file(root, str(relative), _EXTENSIONS)
            files.add(file.relative_to(root).as_posix())
        verify(refs)
        return cls(root, data["look_id"], model, expressions, motions, poses, frozenset(files),
                   parameter_expressions, walk_parameters)


_HTML = """<!doctype html><html><head><meta charset="utf-8">
<style>html,body{margin:0;width:100%;height:100%;overflow:hidden;background:transparent}
canvas{display:block}#status{position:absolute;color:#eee;font:13px sans-serif}</style>
</head><body><div id="status"></div>
<script src="runtime/pixi.min.js"></script><script src="runtime/live2dcubismcore.min.js"></script>
<script src="runtime/cubism4.min.js"></script><script src="scene.js"></script></body></html>"""

_SCENE = r"""
(async () => {
  const status = document.getElementById("status");
  window.lilaSceneStatus = "loading";
  try {
    const config = await fetch("config").then(r => {if (!r.ok) throw Error(); return r.json()});
    const app = new PIXI.Application({resizeTo: window, transparent: true, backgroundAlpha: 0,
      autoDensity: true, resolution: Math.min(devicePixelRatio || 1, 2)});
    document.body.appendChild(app.view);
    const model = await PIXI.live2d.Live2DModel.from(config.model);
    // Cubism Core R6 exposes render orders on the model instead of drawables.
    // Adapt the older Pixi framework wrapper without changing the Core runtime.
    const wrapper = model.internalModel.coreModel;
    const raw = wrapper.getModel();
    if (!raw.drawables.renderOrders && typeof raw.getRenderOrders === "function") {
      wrapper.getDrawableRenderOrders = () => raw.getRenderOrders();
    }
    window.addEventListener("error", () => { window.lilaSceneStatus = "error"; });
    let speaking = false, currentState = {};
    model.internalModel.on("beforeModelUpdate", () => {
      const core = model.internalModel.coreModel;
      const expression = config.parameter_expressions[currentState.emotion] || {};
      const intensity = Math.max(0, Math.min(1, currentState.intensity || 0));
      for (const [id, value] of Object.entries(expression)) {
        core.setParameterValueById(id, value, intensity);
      }
      if (currentState.motion === "walk") {
        const phase = Math.sin(performance.now() / 190);
        for (const [id, amplitude] of Object.entries(config.walk_parameters)) {
          core.addParameterValueById(id, amplitude * phase);
        }
      }
      if (speaking) {
        const open = 0.15 + 0.7 * Math.abs(Math.sin(performance.now() / 105));
        model.internalModel.coreModel.setParameterValueById("ParamMouthOpenY", open);
      }
    });
    app.stage.addChild(model);
    model.anchor.set(0.5, 0.5);
    const width = model.width, height = model.height;
    const fit = () => {
      const w = app.screen.width, h = app.screen.height;
      model.scale.set(Math.min(w / width, h / height) * 0.96);
      model.position.set(w / 2, h / 2);
    };
    fit(); window.addEventListener("resize", fit);
    let revision = -1, emotion = null, motion = null, pose = null;
    const apply = async state => {
      speaking = state.speaking === true;
      currentState = state;
      if (state.revision === revision) return;
      revision = state.revision;
      if (state.emotion !== emotion) {
        emotion = state.emotion;
        const expression = config.expressions[emotion];
        if (expression) await model.expression(expression);
      }
      if (state.motion !== motion || state.pose_id !== pose) {
        motion = state.motion; pose = state.pose_id;
        const selected = motion === "pose" ? config.poses[pose] : config.motions[motion];
        if (selected) await model.motion(selected.group, selected.index);
      }
    };
    const poll = async () => {
      try {
        const response = await fetch("state", {cache: "no-store"});
        if (response.ok) await apply(await response.json());
      } catch (_) { /* Keep the last valid render on transient failure. */ }
      setTimeout(poll, 120);
    };
    status.textContent = ""; await poll();
    app.renderer.runners.postrender.add({postrender: () => {
      if (window.lilaSceneStatus !== "error") window.lilaSceneStatus = "ready";
    }});
    window.addEventListener("unload", () => {model.destroy(); app.destroy(true);});
  } catch (_) { window.lilaSceneStatus = "error"; status.textContent = "Не удалось загрузить локальную модель Live2D."; }
})();
"""


class Live2DSceneServer:
    """Loopback-only, unguessable origin path; no credentials or arbitrary file access."""
    def __init__(self, bundle: Live2DBundle):
        self.bundle = bundle
        self.engine = AvatarEngine(poses=frozenset(bundle.poses),
                                   motions=frozenset({"idle", *bundle.motions, *({"walk"} if bundle.walk_parameters else set()),
                                                      *({"pose"} if bundle.poses else set())}))
        self.lock = threading.Lock()
        self.speaking = False
        self.prefix = "/" + secrets.token_urlsafe(24) + "/"
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                if self.headers.get("Host") != f"127.0.0.1:{owner.server.server_port}":
                    self.send_error(403)
                    return
                path = unquote(urlsplit(self.path).path)
                if not path.startswith(owner.prefix):
                    self.send_error(404)
                    return
                path = path[len(owner.prefix):]
                try:
                    if path == "":
                        self.reply(_HTML.encode(), "text/html; charset=utf-8")
                    elif path == "scene.js":
                        self.reply(_SCENE.encode(), "application/javascript; charset=utf-8")
                    elif path == "config":
                        config = {"model": "model/" + quote(owner.bundle.model, safe="/"),
                                  "expressions": owner.bundle.expressions, "motions": owner.bundle.motions,
                                  "poses": owner.bundle.poses,
                                  "parameter_expressions": owner.bundle.parameter_expressions,
                                  "walk_parameters": owner.bundle.walk_parameters}
                        self.reply(json.dumps(config).encode(), "application/json")
                    elif path == "state":
                        with owner.lock:
                            state = asdict(owner.engine.state)
                            state["speaking"] = owner.speaking
                        self.reply(json.dumps(state).encode(), "application/json")
                    else:
                        if path.startswith("runtime/") and path[8:] in _RUNTIME:
                            file = _file(owner.bundle.root, path, {".js"})
                        elif path.startswith("model/") and path[6:] in owner.bundle.files:
                            file = _file(owner.bundle.root, path[6:], _EXTENSIONS)
                        else:
                            raise ValueError()
                        import mimetypes
                        self.headers_for(200, mimetypes.guess_type(file.name)[0] or "application/octet-stream",
                                         file.stat().st_size)
                        with file.open("rb") as stream:
                            shutil.copyfileobj(stream, self.wfile)
                except (ValueError, OSError):
                    self.send_error(404)
            def headers_for(self, code, kind, size):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(size))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self' 'unsafe-eval'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:")
                self.end_headers()
            def reply(self, body, kind):
                self.headers_for(200, kind, len(body))
                self.wfile.write(body)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}{self.prefix}"

    def apply_events(self, events):
        if isinstance(events, list):
            with self.lock:
                for event in events[:128]:
                    self.engine.apply_core_event(event)

    def set_speaking(self, speaking):
        with self.lock:
            self.speaking = bool(speaking)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
