"""A local stand-in for the Runware, MuAPI, Deftrouter, OpenRouter and MixRoute APIs, following their documented formats.

Used by the tests so the HTTP code paths run without API keys or network access.
"""

from __future__ import annotations

import base64
import io
import json
import re
import threading
import uuid
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image

KEY = "test-key"

# where each remote provider lives on the fake server (its base_url without the host)
BASE_PATHS = {
    "openrouter": "/openrouter/api/v1",
    "mixroute": "/mixroute/v1",
    "runware": "/runware/v1",
    "muapi": "/muapi/api/v1",
    "deftrouter": "/deftrouter/v1",
}
CHAT_PATHS = {BASE_PATHS[name] + "/chat/completions" for name in ("openrouter", "mixroute")}


class State:
    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.jobs: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self.leaked_key_to_cdn = False
        self.reject_json_schema = False
        self.vision_bodies: list[dict] = []
        self.vision_headers: list[dict] = []
        self.reject_all_chat = False  # every chat request is a 400, whatever the response_format
        self.runware_slow = False  # answer "processing" first, like a sync request that passed 120 s
        self.runware_pending: dict[str, dict] = {}
        self.runware_tasks: list[dict] = []  # every task received, for assertions
        self.deftrouter_images: list[tuple[str, dict]] = []
        self.backdrop_redraw = False  # the edit model moves the character instead of leaving it in place
        self.backdrop_fail = False  # imageInference answers with an error
        self.scene_framing = "full"
        self.reject_scenes = False  # the scene writer's requests fail (HTTP 400)


def _img_from_data_uri(uri: str) -> Image.Image:
    data = base64.b64decode(uri.split(",", 1)[1] if uri.startswith("data:") else uri)
    return Image.open(io.BytesIO(data))


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _paint(reference: Image.Image | None, size: tuple[int, int], redraw: bool) -> Image.Image:
    """An image model: a dark blue scene, with the reference's grey replaced (edit) or empty (compose)."""
    scene = Image.new("RGB", size, (20, 30, 70))
    if reference is None:
        return scene
    ref = reference.convert("RGB").resize(size)
    grey = ref.point(lambda v: 255 if 120 <= v <= 136 else 0).convert("L")  # roughly where the canvas is grey
    keep = Image.eval(grey, lambda v: 255 - v)
    scene.paste(ref, mask=keep)
    if redraw:  # the model moved the character
        scene = Image.new("RGB", size, (20, 30, 70))
        half = (size[0] // 2, size[1] // 2)
        scene.paste(ref.resize(half), (size[0] // 4, size[1] // 3), keep.resize(half))
    return scene


def _cutout(img: Image.Image) -> Image.Image:
    img = img.convert("RGBA")
    w, h = img.size
    alpha = Image.new("L", img.size, 0)
    alpha.paste(255, (w // 4, h // 8, 3 * w // 4, h))
    img.putalpha(alpha)
    return img


def make_handler(state: State, base_url_holder: dict):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # quiet
            pass

        def _send(self, code: int, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length", 0))
            return self.rfile.read(n)

        def _store(self, img: Image.Image) -> str:
            fid = uuid.uuid4().hex
            state.files[fid] = _png(img)
            return f"{base_url_holder['url']}/files/{fid}.png"

        # ------------------------------------------------------------ GET
        def do_GET(self):
            state.calls.append(("GET", self.path))
            m = re.match(r"^/files/(\w+)\.png$", self.path)
            if m:
                if self.headers.get("x-api-key") or self.headers.get("Authorization"):
                    state.leaked_key_to_cdn = True
                return self._send(200, state.files[m.group(1)], "image/png")
            m = re.match(r"^/muapi/api/v1/predictions/(\w+)/result$", self.path)
            if m:
                if self.headers.get("x-api-key") != KEY:
                    return self._send(401, {"detail": "bad key"})
                job = state.jobs[m.group(1)]
                job["polls"] += 1
                if job["polls"] < 2:
                    return self._send(200, {"id": m.group(1), "status": "processing", "outputs": []})
                return self._send(200, {"id": m.group(1), "status": "completed", "outputs": [job["output"]]})
            if self.path.startswith(("/openrouter/api/v1/models", "/mixroute/v1/models")):
                return self._send(200, {"data": []})
            self._send(404, {"error": "not found"})

        # ------------------------------------------------------------ POST
        def do_POST(self):
            state.calls.append(("POST", self.path))
            if self.path == "/deftrouter/v1/images/generations":
                if self.headers.get("Authorization") != f"Bearer {KEY}":
                    return self._send(401, {"error": "wrong key"})
                body = json.loads(self._body())
                state.deftrouter_images.append((self.headers.get("Idempotency-Key"), body))
                if state.backdrop_fail:
                    return self._send(409, {"error": "pending"})
                ref = _img_from_data_uri(body["image_urls"][0]) if "image_urls" in body else None
                image = _paint(ref, ref.size if ref else (160, 240), False)
                return self._send(200, {"data": [{"b64_json": base64.b64encode(_png(image)).decode()}]})
            if self.path == "/runware/v1":
                return self._runware()
            if self.path == "/muapi/api/v1/upload_file":
                return self._muapi_upload()
            if self.path.startswith("/muapi/api/v1/"):
                return self._muapi_submit(self.path.rsplit("/", 1)[-1])
            if self.path in CHAT_PATHS:  # OpenRouter and MixRoute speak the same OpenAI format
                return self._chat()
            self._send(404, {"error": "not found"})

        def _runware(self):
            if self.headers.get("Authorization") != f"Bearer {KEY}":
                return self._send(401, {"errors": [{"code": "invalidApiKey", "message": "bad key"}]})
            tasks = json.loads(self._body())
            assert isinstance(tasks, list), "Runware expects a JSON array of tasks"
            out = []
            for t in tasks:
                state.runware_tasks.append({**{k: v for k, v in t.items() if k != "inputs"},
                                            "inputs": sorted(t.get("inputs", {}))})
                if t["taskType"] == "getResponse":
                    assert set(t) == {"taskType", "taskUUID"}, "getResponse takes no other fields"
                    out.append(state.runware_pending.pop(t["taskUUID"]))
                elif t["taskType"] == "upscale":
                    img = _img_from_data_uri(t["inputs"]["image"])
                    f = int(t["upscaleFactor"])
                    if f not in (2, 4):
                        return self._send(400, {"errors": [{"message": "upscaleFactor must be 2 or 4"}]})
                    res = img.resize((img.width * f, img.height * f))
                    out.append({"taskType": "imageUpscale", "taskUUID": t["taskUUID"], "imageUUID": "u",
                                "imageURL": self._store(res), "cost": 0.0019})
                elif t["taskType"] == "imageInference":
                    if state.backdrop_fail:
                        return self._send(400, {"errors": [{"code": "providerNotFound",
                                                            "message": "Google returned not found"}]})
                    assert t.get("model") and t.get("positivePrompt"), "imageInference needs model and positivePrompt"
                    assert t.get("width") and t.get("height"), "the backdrop size is always sent"
                    refs = t.get("inputs", {}).get("referenceImages") or []
                    ref = _img_from_data_uri(refs[0]) if refs else None
                    res = _paint(ref, (int(t["width"]), int(t["height"])), state.backdrop_redraw)
                    out.append({"taskType": "imageInference", "taskUUID": t["taskUUID"], "imageUUID": "i",
                                "imageURL": self._store(res), "cost": 0.034 if refs else 0.003})
                elif t["taskType"] == "removeBackground":
                    img = _img_from_data_uri(t["inputs"]["image"])
                    out.append({"taskType": "imageBackgroundRemoval", "taskUUID": t["taskUUID"], "imageUUID": "b",
                                "imageURL": self._store(_cutout(img)), "cost": 0.0006})
                else:
                    return self._send(400, {"errors": [{"message": f"unknown taskType {t['taskType']}"}]})
            if state.runware_slow:
                for item in out:
                    if "imageURL" in item and item.get("status") != "success":  # a new task, not a poll
                        state.runware_pending[item["taskUUID"]] = dict(item, status="success")
                        out = [{"taskType": item["taskType"], "taskUUID": item["taskUUID"], "status": "processing"}]
            self._send(200, {"data": out})

        def _muapi_upload(self):
            if self.headers.get("x-api-key") != KEY:
                return self._send(401, {"detail": "bad key"})
            raw = self._body()
            msg = BytesParser(policy=HTTP).parsebytes(
                b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + raw)
            part = next(p for p in msg.iter_parts() if p.get_param("name", header="content-disposition") == "file")
            img = Image.open(io.BytesIO(part.get_payload(decode=True)))
            self._send(200, {"url": self._store(img)})

        def _muapi_submit(self, endpoint: str):
            if self.headers.get("x-api-key") != KEY:
                return self._send(401, {"detail": "bad key"})
            payload = json.loads(self._body())
            fid = payload["image_url"].rsplit("/", 1)[-1].split(".")[0]
            img = Image.open(io.BytesIO(state.files[fid]))
            if "upscale" in endpoint:
                res = img.resize((img.width * 2, img.height * 2))  # fixed 2x, like a "2k" preset
            elif "background" in endpoint:
                res = _cutout(img)
            else:
                return self._send(404, {"detail": "unknown model"})
            rid = uuid.uuid4().hex
            state.jobs[rid] = {"polls": 0, "output": self._store(res)}
            self._send(200, {"request_id": rid, "status": "processing",
                             "cost": {"amount_usd": 0.0042, "amount_credits": 1, "refunded": False}})

        def _chat(self):
            if self.headers.get("Authorization") != f"Bearer {KEY}":
                return self._send(401, {"error": {"message": "bad key"}})
            body = json.loads(self._body())
            state.vision_bodies.append(body)
            state.vision_headers.append(dict(self.headers))
            rf = body.get("response_format", {})
            if state.reject_all_chat:
                return self._send(400, {"error": {"message": "image could not be processed"}})
            if state.reject_json_schema and rf.get("type") == "json_schema":
                return self._send(400, {"error": {"message": "json_schema not supported by this model"}})
            content = body["messages"][1]["content"]
            assert any(p["type"] == "image_url" and p["image_url"]["url"].startswith("data:image/")
                       for p in content), "vision request has no image"
            text = content[0]["text"]
            if "art director" in body["messages"][0]["content"]:  # the backdrop scene writer
                if state.reject_scenes:
                    return self._send(400, {"error": {"message": "image could not be processed"}})
                name = re.search(r"^Subject: (.*) \((\w+)\), page", text, re.M).group(1)
                result = {"framing": state.scene_framing, "setting": "Harbour",
                          "scene": f"A misty harbour at dusk behind {name}, painterly digital illustration."}
                reply = json.dumps(result) if rf else f"```json\n{json.dumps(result)}\n```"
                return self._send(200, {"id": "x", "choices": [{"index": 0, "message": {"role": "assistant",
                                                                                         "content": reply}}]})
            caption = re.search(r"^Caption: (.*)$", text, re.M).group(1)
            names = re.search(r"^Names on this page \(stat blocks, bold names\): (.*)$", text, re.M).group(1)
            if caption.lower().startswith("map"):
                result = {"type": "map", "name": caption, "confidence": 0.95, "reason": "map caption"}
            elif names != "(none found)":
                result = {"type": "npc", "name": names.split(";")[0].strip(), "confidence": 0.9, "reason": "stat block"}
            else:
                result = {"type": "scene", "name": "", "confidence": 0.6, "reason": "landscape"}
            reply = json.dumps(result)
            if not rf:  # plain mode: wrap in chatter + fences like real models sometimes do
                reply = f"Sure! Here is the result:\n```json\n{reply}\n```"
            self._send(200, {"id": "x", "choices": [{"index": 0, "message": {"role": "assistant", "content": reply}}]})

    return Handler


class FakeAPIServer:
    def __init__(self):
        self.state = State()
        holder: dict = {}
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.state, holder))
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        holder["url"] = self.url
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
