#!/usr/bin/env python3
"""Chat Completions -> Responses translator for Responses-only upstreams.

Stdlib only. Reads config.json next to this file:
{
  "listen_host": "0.0.0.0",
  "listen_port": 7865,
  "upstream_base": "https://your-upstream.example/v1",
  "upstream_key": "sk-...",
  "local_key": "set-your-own-key"
}
Env vars UPSTREAM_KEY / LOCAL_KEY / LISTEN_PORT override config (for testing).
"""
import json
import os
import time
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = {}
cfg_path = os.path.join(HERE, "config.json")
if os.path.exists(cfg_path):
    with open(cfg_path, "r", encoding="utf-8") as f:
        CFG = json.load(f)

LISTEN_HOST = os.environ.get("LISTEN_HOST", CFG.get("listen_host", "0.0.0.0"))
LISTEN_PORT = int(os.environ.get("LISTEN_PORT", CFG.get("listen_port", 7865)))
UPSTREAM_BASE = os.environ.get("UPSTREAM_BASE", CFG.get("upstream_base", "")).rstrip("/")
UPSTREAM_KEY = os.environ.get("UPSTREAM_KEY", CFG.get("upstream_key", ""))
LOCAL_KEY = os.environ.get("LOCAL_KEY", CFG.get("local_key", ""))


def upstream_request(path, payload=None, stream=False):
    url = UPSTREAM_BASE + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if payload is not None else "GET")
    req.add_header("Authorization", "Bearer " + UPSTREAM_KEY)
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
    req.add_header("Accept-Language", "zh-CN,zh;q=0.9,en;q=0.8")
    if stream:
        req.add_header("Accept", "text/event-stream")
    return urllib.request.urlopen(req, timeout=300)


def messages_to_input(messages):
    """Convert chat messages to Responses input items. Returns (instructions, items)."""
    instructions = []
    items = []
    for m in messages or []:
        role = m.get("role", "user")
        content = m.get("content", "")
        if isinstance(content, list):
            parts = []
            for p in content:
                if isinstance(p, dict) and p.get("type") in ("text", "input_text"):
                    parts.append(p.get("text", ""))
                elif isinstance(p, str):
                    parts.append(p)
            content = "\n".join(parts)
        if role == "system":
            instructions.append(str(content))
        elif role in ("user", "assistant"):
            items.append({"role": role, "content": str(content)})
        else:
            items.append({"role": "user", "content": str(content)})
    return ("\n\n".join(instructions) if instructions else None), items


def build_payload(body):
    instructions, items = messages_to_input(body.get("messages"))
    payload = {
        "model": body.get("model", "gpt-6.3-astra"),
        "input": items,
        "stream": True,
    }
    if instructions:
        payload["instructions"] = instructions
    if body.get("temperature") is not None:
        payload["temperature"] = body["temperature"]
    if body.get("top_p") is not None:
        payload["top_p"] = body["top_p"]
    max_tokens = body.get("max_completion_tokens") or body.get("max_tokens")
    if max_tokens:
        payload["max_output_tokens"] = int(max_tokens)
    effort = body.get("reasoning_effort")
    if effort and effort != "none":
        payload["reasoning"] = {"effort": effort}
    return payload


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        print("%s %s" % (self.command, self.path), flush=True)

    def _auth_ok(self):
        if not LOCAL_KEY:
            return True
        return self.headers.get("Authorization", "") == "Bearer " + LOCAL_KEY

    def _send_json(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_error_json(self, code, message):
        self._send_json(code, {"error": {"message": message, "type": "translator_error"}})

    def do_GET(self):
        if self.path.rstrip("/") in ("/v1/models", "/models"):
            if not self._auth_ok():
                return self._send_error_json(401, "invalid local key")
            try:
                with upstream_request("/models") as resp:
                    data = resp.read()
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except urllib.error.HTTPError as e:
                self._send_json(e.code, json.loads(e.read().decode("utf-8", "replace") or "{}"))
            except Exception as e:
                self._send_error_json(502, "upstream error: %s" % e)
        elif self.path in ("/", "/health"):
            self._send_json(200, {"ok": True, "service": "chat-to-responses translator"})
        else:
            self._send_error_json(404, "not found: " + self.path)

    def do_POST(self):
        if self.path.rstrip("/") not in ("/v1/chat/completions", "/chat/completions"):
            return self._send_error_json(404, "not found: " + self.path)
        if not self._auth_ok():
            return self._send_error_json(401, "invalid local key")
        try:
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as e:
            return self._send_error_json(400, "bad request body: %s" % e)

        model = body.get("model", "gpt-6.3-astra")
        want_stream = bool(body.get("stream"))
        payload = build_payload(body)
        chat_id = "chatcmpl-%d" % int(time.time() * 1000)
        created = int(time.time())

        try:
            resp = upstream_request("/responses", payload, stream=True)
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                return self._send_json(e.code, json.loads(raw))
            except Exception:
                return self._send_error_json(e.code, raw[:500])
        except Exception as e:
            return self._send_error_json(502, "upstream error: %s" % e)

        if want_stream:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

            def emit(delta, finish=None):
                chunk = {
                    "id": chat_id, "object": "chat.completion.chunk",
                    "created": created, "model": model,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
                }
                self.wfile.write(("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode("utf-8"))
                self.wfile.flush()

            try:
                emit({"role": "assistant", "content": ""})
                for raw_line in resp:
                    line = raw_line.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    try:
                        event = json.loads(line[5:].strip())
                    except Exception:
                        continue
                    etype = event.get("type", "")
                    if etype == "response.output_text.delta":
                        emit({"content": event.get("delta", "")})
                    elif etype in ("response.reasoning_summary_text.delta", "response.reasoning_text.delta"):
                        emit({"reasoning_content": event.get("delta", "")})
                    elif etype == "response.completed":
                        emit({}, finish="stop")
                    elif etype in ("response.failed", "error"):
                        emit({"content": "\n[upstream error]"}, finish="stop")
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                resp.close()
        else:
            text_parts = []
            reasoning_parts = []
            usage = None
            try:
                for raw_line in resp:
                    line = raw_line.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    try:
                        event = json.loads(line[5:].strip())
                    except Exception:
                        continue
                    etype = event.get("type", "")
                    if etype == "response.output_text.delta":
                        text_parts.append(event.get("delta", ""))
                    elif etype in ("response.reasoning_summary_text.delta", "response.reasoning_text.delta"):
                        reasoning_parts.append(event.get("delta", ""))
                    elif etype == "response.completed":
                        usage = (event.get("response") or {}).get("usage")
            finally:
                resp.close()
            message = {"role": "assistant", "content": "".join(text_parts)}
            if reasoning_parts:
                message["reasoning_content"] = "".join(reasoning_parts)
            out = {
                "id": chat_id, "object": "chat.completion",
                "created": created, "model": model,
                "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
            }
            if usage:
                out["usage"] = {
                    "prompt_tokens": usage.get("input_tokens"),
                    "completion_tokens": usage.get("output_tokens"),
                    "total_tokens": usage.get("total_tokens"),
                }
            self._send_json(200, out)


if __name__ == "__main__":
    if not UPSTREAM_KEY:
        raise SystemExit("upstream_key missing: fill config.json first")
    server = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), Handler)
    print("translator listening on %s:%d -> %s" % (LISTEN_HOST, LISTEN_PORT, UPSTREAM_BASE), flush=True)
    server.serve_forever()
