"""Original offline animated portrait. All artwork is drawn in SVG."""
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import threading
from urllib.parse import urlsplit

from .avatar import AvatarEngine


ART = """<svg id="portrait" viewBox="0 0 360 520" xmlns="http://www.w3.org/2000/svg">
<defs>
 <linearGradient id="hair" x2=".8" y2="1"><stop stop-color="#fff"/><stop offset=".28" stop-color="#c5e1f3"/><stop offset=".55" stop-color="#829ab9"/><stop offset=".76" stop-color="#ecf8ff"/><stop offset="1" stop-color="#637b9c"/></linearGradient>
 <linearGradient id="face" x2=".9" y2=".8"><stop stop-color="#f8e6e1"/><stop offset=".5" stop-color="#eac2bc"/><stop offset="1" stop-color="#b68189"/></linearGradient>
 <linearGradient id="suit" x2="1" y2="1"><stop stop-color="#effaff"/><stop offset=".24" stop-color="#809dbb"/><stop offset=".42" stop-color="#1b304d"/><stop offset=".68" stop-color="#354c70"/><stop offset="1" stop-color="#101c33"/></linearGradient>
 <linearGradient id="gold" x2=".8" y2="1"><stop stop-color="#fff7cb"/><stop offset=".45" stop-color="#e6ac58"/><stop offset=".75" stop-color="#fff2b1"/><stop offset="1" stop-color="#a26c37"/></linearGradient>
 <radialGradient id="iris"><stop stop-color="#dcffff"/><stop offset=".35" stop-color="#36c8ff"/><stop offset=".75" stop-color="#2673ca"/><stop offset="1" stop-color="#122b61"/></radialGradient>
 <radialGradient id="halo"><stop stop-color="#b7f4ff" stop-opacity=".28"/><stop offset=".75" stop-color="#75cfff" stop-opacity=".09"/><stop offset="1" stop-color="#75cfff" stop-opacity="0"/></radialGradient>
 <filter id="glow" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="3" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
</defs>
<ellipse cx="180" cy="248" rx="178" ry="240" fill="url(#halo)"/>
<g id="halo" fill="none" stroke="#e9c680" opacity=".55">
 <path d="M66 158 A120 120 0 0 1 294 158" stroke-width="1.2" stroke-dasharray="3 7"/>
 <path d="M52 168 A135 135 0 0 1 308 168" stroke-width=".7"/>
 <path d="M180 20 l4 9 -4 9 -4 -9z M44 165 l4 -6 4 6 -4 6z M308 165 l4 -6 4 6 -4 6z" fill="#ffdf91"/>
</g>
<g id="body">
 <g id="backhair" stroke="#758da8" stroke-width="1.3">
  <path fill="url(#hair)" d="M89 132 Q81 67 135 49 Q175 24 226 53 Q280 78 271 154 Q263 232 304 309 Q325 350 304 416 Q291 461 322 494 Q264 485 245 440 Q242 477 265 509 Q218 486 192 433 Q145 484 75 503 Q101 471 91 437 Q61 460 38 457 Q73 404 60 357 Q53 311 79 261 Q103 211 89 132Z"/>
  <g fill="none" stroke="#effaff" stroke-width="2" opacity=".72">
   <path d="M103 170 Q123 239 85 310 T78 427 Q78 461 59 477"/>
   <path d="M251 160 Q243 230 280 307 T282 421 Q278 458 302 479"/>
   <path d="M116 222 Q104 290 97 336 T109 439"/>
   <path d="M240 225 Q254 282 266 333 T253 427"/>
  </g>
 </g>
 <path d="M136 227 Q147 256 127 280 L91 300 Q53 320 45 383 L32 480 Q102 512 180 514 Q266 510 330 480 L316 378 Q308 324 268 300 L231 280 Q213 262 224 227Z" fill="url(#suit)" stroke="#819db7" stroke-width="2"/>
 <path d="M138 237 Q147 267 128 284 Q139 315 180 333 Q221 312 232 282 Q214 267 222 237Z" fill="url(#face)"/>
 <path d="M125 276 Q135 304 180 324 Q222 305 235 276 L253 289 Q239 328 194 347 L180 361 165 347 Q119 327 108 290Z" fill="#192b45" stroke="url(#gold)" stroke-width="3"/>
 <path d="M104 291 Q68 302 55 338 L40 390 88 407 109 357 125 326Z M256 291 Q292 302 305 338 L320 390 272 407 251 357 235 326Z" fill="url(#suit)" stroke="#a9c5d8" stroke-width="2"/>
 <path d="M55 340 Q80 319 104 317 L115 330 Q82 330 55 355Z M305 340 Q280 319 256 317 L245 330 Q278 330 305 355Z" fill="url(#gold)"/>
 <g fill="none" stroke="url(#gold)" stroke-width="2">
  <path d="M106 341 Q121 382 155 407 L180 466 205 407 Q239 382 254 341"/>
  <path d="M88 406 Q107 441 102 492 M272 406 Q253 441 258 492"/>
  <path d="M134 341 L160 368 180 380 200 368 226 341"/>
  <path d="M117 431 L145 446 166 480 M243 431 L215 446 194 480"/>
 </g>
 <path d="M180 363 l12 15 -12 18 -12 -18z" fill="#c4faff" stroke="url(#gold)" stroke-width="3" filter="url(#glow)"/>
 <g id="head">
  <path d="M104 144 Q86 134 88 161 Q89 188 109 195 L119 168Z M256 144 Q274 134 272 161 Q271 188 251 195 L241 168Z" fill="url(#face)" stroke="#ad8492" stroke-width="1.2"/>
  <path d="M104 124 Q109 79 154 70 Q205 53 239 89 Q261 110 256 159 L249 196 Q238 229 206 249 Q192 259 180 260 Q166 259 151 249 Q119 231 111 195Z" fill="url(#face)" stroke="#b48b96" stroke-width="1.5"/>
  <path d="M121 183 Q133 192 151 187 M209 187 Q227 192 239 183" fill="none" stroke="#d59ca0" stroke-width="4" opacity=".55"/>
  <g id="eyes">
   <g id="leftEye">
    <path d="M116 151 Q133 135 154 148 Q141 165 121 159Z" fill="#f3f5ff" stroke="#574959" stroke-width="1.8"/>
    <ellipse cx="139" cy="151" rx="8.2" ry="10" fill="url(#iris)"/><ellipse cx="139" cy="151" rx="3.2" ry="6" fill="#172f55"/>
    <circle cx="142" cy="147" r="2.8" fill="white"/><circle cx="135" cy="155" r="1.4" fill="#adfaff"/>
    <path d="M114 147 Q132 134 153 146 M120 146 l-7 -4 M124 143 l-6 -5" fill="none" stroke="#463b51" stroke-width="2.4" stroke-linecap="round"/>
   </g>
   <g id="rightEye">
    <path d="M206 148 Q227 135 244 151 L239 159 Q219 165 206 148Z" fill="#f3f5ff" stroke="#574959" stroke-width="1.8"/>
    <ellipse cx="221" cy="151" rx="8.2" ry="10" fill="url(#iris)"/><ellipse cx="221" cy="151" rx="3.2" ry="6" fill="#172f55"/>
    <circle cx="224" cy="147" r="2.8" fill="white"/><circle cx="217" cy="155" r="1.4" fill="#adfaff"/>
    <path d="M207 146 Q228 134 246 147 M236 143 l6 -5 M240 146 l7 -4" fill="none" stroke="#463b51" stroke-width="2.4" stroke-linecap="round"/>
   </g>
  </g>
  <g id="brows" fill="none" stroke="#788397" stroke-width="3.3" stroke-linecap="round">
   <path d="M118 134 Q135 124 151 132"/><path d="M209 132 Q226 124 242 134"/>
  </g>
  <path d="M179 155 Q177 170 171 181 Q177 186 187 182" fill="none" stroke="#bb8a91" stroke-width="1.7" stroke-linecap="round"/>
  <path id="mouth" d="M166 204 Q180 211 194 204 Q181 218 166 204Z" fill="#995d70" stroke="#a76b7d" stroke-width="1"/>
  <path d="M174 216 Q180 218 186 216" fill="none" stroke="#f8d1cd" stroke-width="1.5"/>
  <g fill="none" stroke="url(#gold)" stroke-width="1.5" filter="url(#glow)">
   <path d="M111 171 l12 7 11 2 -9 3 -8 12 M249 171 l-12 7 -11 2 9 3 8 12"/>
   <path d="M165 119 l15 -13 15 13 M180 107 v13"/>
  </g>
  <g stroke="#7895b1" stroke-width="1.2">
   <path fill="url(#hair)" d="M101 192 Q116 231 102 271 Q87 305 88 336 Q91 375 73 410 Q67 430 77 453 Q58 440 62 416 Q77 374 70 345 Q67 306 85 270 Q99 231 93 204Z"/>
   <path fill="url(#hair)" d="M259 192 Q244 231 258 271 Q273 305 272 336 Q269 375 287 410 Q293 430 283 453 Q302 440 298 416 Q283 374 290 345 Q293 306 275 270 Q261 231 267 204Z"/>
   <path fill="url(#hair)" d="M109 214 Q127 251 114 294 Q103 330 111 359 Q117 388 101 422 Q106 388 99 365 Q90 332 102 292 Q114 251 102 226Z"/>
   <path fill="url(#hair)" d="M251 214 Q233 251 246 294 Q257 330 249 359 Q243 388 259 422 Q254 388 261 365 Q270 332 258 292 Q246 251 258 226Z"/>
  </g>
  <g fill="none" stroke="#f4fcff" stroke-width="1.5" opacity=".8">
   <path d="M101 224 Q110 250 96 289 T78 351 Q82 377 69 415"/>
   <path d="M259 224 Q250 250 264 289 T282 351 Q278 377 291 415"/>
   <path d="M112 257 Q117 274 107 306 T106 369"/>
   <path d="M248 257 Q243 274 253 306 T254 369"/>
  </g>
  <g stroke="#b1c8db" stroke-width="1.3">
   <path d="M95 149 Q77 111 96 79 Q120 36 173 40 Q208 32 239 57 Q276 79 269 136 L257 166 Q253 116 232 91 Q223 112 201 120 Q217 101 215 82 Q196 106 156 117 Q129 122 108 153 L105 181Z" fill="url(#hair)"/>
   <path d="M108 132 Q103 173 117 208 Q129 244 107 289 Q102 307 109 325 Q89 307 93 281 Q104 239 94 204 Q84 167 97 133Z" fill="url(#hair)"/>
   <path d="M252 127 Q263 157 252 195 Q239 233 253 267 Q262 290 250 320 Q271 299 266 268 Q257 230 269 191 Q280 154 263 125Z" fill="url(#hair)"/>
  </g>
  <g fill="none" stroke="#f4fcff" stroke-width="1.8" stroke-linecap="round" opacity=".85">
   <path d="M102 107 Q120 58 170 51 Q207 42 233 66"/>
   <path d="M109 115 Q139 75 193 62 Q158 82 128 108"/>
   <path d="M121 118 Q170 97 208 70 Q199 94 168 107"/>
   <path d="M234 72 Q255 93 259 125 M101 158 Q96 187 108 222 T101 291"/>
   <path d="M261 155 Q270 170 258 209 T259 280"/>
  </g>
  <g fill="none" stroke="url(#gold)" stroke-width="2.5">
   <path d="M99 130 Q107 102 131 87 M240 77 Q262 93 265 120"/>
   <path d="M94 181 l-5 12 6 14 6 -14z M266 181 l-5 12 6 14 6 -14z"/>
  </g>
  <path d="M180 65 l5 10 -5 9 -5 -9z" fill="#d9fbff" stroke="url(#gold)" stroke-width="2"/>
 </g>
</g>
</svg>"""

HTML = """<!doctype html><html><head><meta charset="utf-8"><style>
html,body{margin:0;width:100%;height:100%;overflow:hidden;background:transparent}
svg{width:100%;height:100%;display:block}
</style></head><body>""" + ART + """<script src="scene.js"></script></body></html>"""

SCRIPT = r"""
(() => {
 const el = id => document.getElementById(id);
 let state = {};
 async function poll() {
  try { const r = await fetch("state", {cache:"no-store"}); if(r.ok) state = await r.json(); }
  catch (_) {}
  setTimeout(poll, 120);
 }
 function frame(t) {
  const phase = t / 1000, i = state.intensity || 0, e = state.emotion;
  const walking = state.motion === "walk", pose = state.motion === "pose" ? state.pose_id : "";
  const bob = Math.sin(phase * (walking ? 6 : 1.8)) * (walking ? 5 : 1.5);
  el("body").setAttribute("transform", "translate(0 " + bob + ")");
  const tilt = Math.sin(phase * 1.5) * 1.2 + (e === "curious" ? 7*i : e === "affectionate" ? -5*i : 0) + (pose === "tilt" ? 9 : 0);
  el("head").setAttribute("transform", "rotate(" + tilt + " 180 248)");
  el("backhair").setAttribute("transform", "rotate(" + Math.sin(phase*1.5)*.8 + " 180 110)");
  const blink = (phase % 4.7) > 4.53 ? Math.max(.04, Math.abs((phase % 4.7)-4.615)/.085) : 1;
  for (const id of ["leftEye","rightEye"]) el(id).setAttribute("transform", "translate(0 151) scale(1 " + blink + ") translate(0 -151)");
  const smile = ["happy","playful","affectionate"].includes(e) ? i : e === "sad" ? -i : 0;
  const open = state.speaking ? 2 + 5*Math.abs(Math.sin(phase*11)) : 0;
  el("mouth").setAttribute("d", "M166 204 Q180 " + (207+5*smile) + " 194 204 Q180 " + (214+4*smile+open) + " 166 204Z");
  el("brows").setAttribute("transform", "translate(0 " + (e==="sad" ? 2*i : e==="curious" ? -3*i : 0) + ")");
  window.lilaSceneStatus = "ready";
  requestAnimationFrame(frame);
 }
 window.lilaSceneStatus = "loading";
 window.addEventListener("error", () => { window.lilaSceneStatus = "error"; });
 poll(); requestAnimationFrame(frame);
})();
"""


class PortraitSceneServer:
    def __init__(self):
        self.engine = AvatarEngine(poses=frozenset({"portrait", "tilt"}),
                                   motions=frozenset({"idle", "walk", "pose"}))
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
                path = urlsplit(self.path).path
                routes = {owner.prefix: (HTML, "text/html; charset=utf-8"),
                          owner.prefix + "scene.js": (SCRIPT, "application/javascript; charset=utf-8")}
                if path == owner.prefix + "state":
                    with owner.lock:
                        value = dict(asdict(owner.engine.state), speaking=owner.speaking)
                    content, kind = json.dumps(value), "application/json"
                elif path in routes:
                    content, kind = routes[path]
                else:
                    self.send_error(404)
                    return
                body = content.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'")
                self.end_headers()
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

