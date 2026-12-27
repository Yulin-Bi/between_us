import json
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from app import model_metrics
from app.config import Settings
from app.llm import build_llm


@pytest.mark.asyncio
async def test_deepseek_flash_transport_and_outcome_metrics(monkeypatch):
    requests = []

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(request)
            if len(requests) == 4:
                self.send_error(400, "fixture rejection")
                return

            common = {"id": "fixture", "model": "deepseek-flash", "created": 1}
            if request.get("stream"):
                frames = [
                    {**common, "object": "chat.completion.chunk", "choices": [
                        {"index": 0, "delta": {"role": "assistant", "content": "fixture stream"}, "finish_reason": "stop"},
                    ]},
                ]
                body = ("".join(f"data: {json.dumps(frame)}\n\n" for frame in frames) + "data: [DONE]\n\n").encode()
                content_type = "text/event-stream"
            else:
                message = {"role": "assistant", "content": '{"status":"ok"}'}
                finish_reason = "stop"
                if request.get("tools"):
                    message = {"role": "assistant", "content": None, "tool_calls": [{
                        "id": "fixture-tool", "type": "function", "function": {"name": "lookup", "arguments": "{}"},
                    }]}
                    finish_reason = "tool_calls"
                body = json.dumps({**common, "object": "chat.completion", "choices": [
                    {"index": 0, "message": message, "finish_reason": finish_reason},
                ]}).encode()
                content_type = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    monkeypatch.setattr(model_metrics, "_outcomes", OrderedDict())
    model_metrics.start_model_metrics()
    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            model = build_llm(Settings(
                _env_file=None, llm_model="deepseek-flash", llm_provider="DeepSeek",
                llm_api_key="fixture", llm_api_base=f"http://127.0.0.1:{server.server_port}/v1",
            ))
            result = await model.invoke("fixture", response_format={"type": "json_object"})
            assert json.loads(result.content) == {"status": "ok"}
            chunks = [chunk.content async for chunk in model.stream("fixture")]
            assert "fixture stream" in chunks
            tools = [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]
            tool_result = await model.invoke("fixture tool call", tools=tools)
            assert [call.id for call in tool_result.tool_calls] == ["fixture-tool"]
            with pytest.raises(Exception):
                await model.invoke("fixture failure")
        finally:
            server.shutdown()
            thread.join()

    assert len(requests) == 4
    assert all(request["model"] == "deepseek-flash" and request["thinking"] == {"type": "disabled"} for request in requests)
    assert requests[0]["response_format"] == {"type": "json_object"}
    assert model_metrics.model_metrics() == {
        "calls": 4, "failed": 1, "failureRate": 0.25, "windowMinutes": 60, "maxSamples": 10_000,
    }
