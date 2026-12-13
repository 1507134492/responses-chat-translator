# responses-chat-translator

A tiny, stdlib-only Python proxy that translates **Chat Completions** requests
(`POST /v1/chat/completions`) into **Responses API** calls (`POST /v1/responses`).

Some model providers only expose the Responses interface (built for Codex-style
clients) and reject Chat Completions with a 404. Many chat apps, however, only
speak Chat Completions. This translator sits in between so those apps can use
Responses-only upstreams without code changes.

## Features

- Streaming and non-streaming Chat Completions, translated both ways
- `GET /v1/models` passthrough
- System messages → `instructions`, temperature / top_p / max_tokens /
  reasoning_effort mapping
- Reasoning deltas forwarded as `reasoning_content`
- Local bearer-key gate: your upstream key stays on the server, clients use a
  separate local key
- Browser-like User-Agent on upstream requests (some providers sit behind
  Cloudflare and reject default Python clients)
- Zero dependencies: Python 3 standard library only

## Usage

```bash
cp config.example.json config.json   # fill in upstream_base / upstream_key / local_key
python3 translator.py
```

Then point your chat app at:

- Base URL: `http://your-server:7865/v1`
- API key: the `local_key` you set
- Model: any model your upstream exposes

## Notes

- Upstream is always called with `stream: true` (some Responses-only providers
  require streaming); non-streaming clients get an aggregated response.
- Run it behind your own firewall / security group and keep `local_key` strong.
  For public exposure, put it behind HTTPS.

## 中文说明

有些模型服务只提供 Responses 接口（给 Codex 类客户端用的），Chat
Completions 请求直接 404；而很多聊天 App 只会说 Chat Completions。这个
小中转把 APP 的请求翻译成 Responses 再发过去，回复再翻译回来，流式和
非流式都支持。上游钥匙只存在服务器上，APP 用你自设的 local_key。
纯 Python 标准库，零依赖。

MIT License.
