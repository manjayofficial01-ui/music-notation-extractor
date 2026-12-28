"""Tests for the music-notation-extractor stdio MCP server.

Run from the repository root with the engine venv:
    .venv/Scripts/python.exe -m pytest mcp/tests
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SERVER_FILE = ROOT / "mcp" / "server.py"
FIXTURE_WAV = ROOT / "engine" / "fixtures" / "eval" / "eval_06_octaves.wav"

_spec = importlib.util.spec_from_file_location("_mne_mcp_server", SERVER_FILE)
assert _spec and _spec.loader
mcp_server = importlib.util.module_from_spec(_spec)
sys.modules["_mne_mcp_server"] = mcp_server
_spec.loader.exec_module(mcp_server)


def rpc(method: str, params: dict | None = None, req_id: int | str = 1) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}


def call_tool(server: mcp_server.MCPServer, name: str, arguments: dict | None = None, req_id: int = 10) -> tuple[dict, bool]:
    response = server.handle(rpc("tools/call", {"name": name, "arguments": arguments or {}}, req_id=req_id))
    assert response is not None and "result" in response, response
    result = response["result"]
    text = result["content"][0]["text"]
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = text
    return payload, bool(result.get("isError", False))


@pytest.fixture
def server() -> mcp_server.MCPServer:
    return mcp_server.MCPServer(source=[], sink=None)


def test_initialize_negotiates_version(server):
    response = server.handle(rpc("initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "test"}}))
    assert response["result"]["protocolVersion"] == "2025-06-18"
    assert response["result"]["serverInfo"]["name"] == "music-notation-extractor"
    assert response["result"]["capabilities"]["tools"]["listChanged"] is False

    fallback = server.handle(rpc("initialize", {"protocolVersion": "2099-01-01"}, req_id=2))
    assert fallback["result"]["protocolVersion"] == "2024-11-05"


def test_notifications_and_ping(server):
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert server.handle(rpc("ping", req_id=3)) == {"jsonrpc": "2.0", "id": 3, "result": {}}


def test_tools_list_schema(server):
    response = server.handle(rpc("tools/list"))
    tools = {t["name"]: t for t in response["result"]["tools"]}
    assert len(tools) == 12
    assert "transcribe_audio" in tools and "check_theory" in tools and "export_score" in tools
    for tool in tools.values():
        assert tool["description"]
        assert tool["inputSchema"]["type"] == "object"


def test_unknown_method_and_tool(server):
    unknown_method = server.handle(rpc("does/not/exist"))
    assert unknown_method["error"]["code"] == -32601
    unknown_tool = server.handle(rpc("tools/call", {"name": "nope"}))
    assert unknown_tool["error"]["code"] == -32602


def test_status_and_templates(server):
    status, is_error = call_tool(server, "get_status")
    assert not is_error
    assert status["engine_version"] == mcp_server.ENGINE_VERSION
    assert "basic_pitch" in status["backends"]
    assert len(status["supported_keys"]) == 30

    templates, is_error = call_tool(server, "list_templates")
    assert not is_error
    assert len(templates["templates"]) == 10
    assert all("score_doc" not in t for t in templates["templates"])


def test_score_tools_roundtrip(server, tmp_path):
    created, is_error = call_tool(server, "create_template_score", {
        "template_id": "solo_melody", "title": "MCP Test", "measures": 2,
        "output_path": str(tmp_path / "template.json"),
    })
    assert not is_error
    doc = created["score_doc"]
    assert created["saved"]["path"].endswith("template.json")

    theory, is_error = call_tool(server, "check_theory", {"score_doc_path": str(tmp_path / "template.json")})
    assert not is_error
    assert theory["kind"] == "theory_report"

    fixed, is_error = call_tool(server, "autofix_theory", {"score_doc": doc, "output_path": str(tmp_path / "fixed.json")})
    assert not is_error
    assert fixed["contract_valid"] is True
    assert (tmp_path / "fixed.json").is_file()

    harmony, is_error = call_tool(server, "analyze_harmony", {"score_doc": doc})
    assert not is_error
    assert "chords" in harmony or "measures" in harmony

    edited, is_error = call_tool(server, "apply_score_ops", {
        "score_doc": doc, "ops": [{"op": "set_tempo", "bpm": 92.0}],
    })
    assert not is_error
    assert edited["ops_applied"] == 1

    sargam, is_error = call_tool(server, "build_sargam", {"score_doc": doc, "return_text_only": True})
    assert not is_error
    assert isinstance(sargam["text"], str)

    xml, is_error = call_tool(server, "export_score", {"score_doc": doc, "format": "musicxml"})
    assert not is_error
    assert "<score-partwise" in xml["text"]

    for fmt, suffix in (("musicxml", ".musicxml"), ("pdf", ".pdf"), ("midi", ".mid")):
        out, is_error = call_tool(server, "export_score", {
            "score_doc": doc, "format": fmt, "output_path": str(tmp_path / f"out{suffix}"),
        })
        assert not is_error, out
        assert out["bytes"] > 0
        assert (tmp_path / f"out{suffix}").is_file()


def test_tool_errors_are_reported(server, tmp_path):
    payload, is_error = call_tool(server, "transcribe_audio", {"input_path": str(tmp_path / "missing.wav")})
    assert is_error
    assert "does not exist" in payload

    payload, is_error = call_tool(server, "export_score", {"score_doc": {}, "format": "wav"})
    assert is_error
    assert "format" in payload


@pytest.mark.skipif(not FIXTURE_WAV.is_file(), reason="eval fixture missing")
def test_transcribe_import_and_acoustics(server, tmp_path):
    acoustic, is_error = call_tool(server, "analyze_acoustics", {"input_path": str(FIXTURE_WAV)})
    assert not is_error
    assert "snr_db" in acoustic or "noise_floor_db" in acoustic or "warnings" in acoustic

    transcribed, is_error = call_tool(server, "transcribe_audio", {
        "input_path": str(FIXTURE_WAV),
        "output_dir": str(tmp_path / "job"),
        "mode": "solo_piano",
        "backend": "basic_pitch",
    })
    assert not is_error, transcribed
    assert transcribed["note_count"] and transcribed["note_count"] > 0
    assert (tmp_path / "job" / "score_doc.json").is_file()
    assert (tmp_path / "job" / "score.musicxml").is_file()

    imported, is_error = call_tool(server, "import_score", {
        "input_path": str(tmp_path / "job" / "score.mid"),
        "output_dir": str(tmp_path / "imported"),
    })
    assert not is_error, imported
    assert (tmp_path / "imported" / "score_doc.json").is_file()


def test_stdio_subprocess_protocol():
    messages = [
        rpc("initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "pytest"}}, req_id=1),
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        rpc("tools/call", {"name": "get_status", "arguments": {}}, req_id=2),
    ]
    proc = subprocess.run(
        [sys.executable, str(SERVER_FILE)],
        input="\n".join(json.dumps(m) for m in messages) + "\n",
        text=True,
        capture_output=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    assert len(lines) == 2
    responses = [json.loads(line) for line in lines]
    assert responses[0]["id"] == 1
    assert responses[1]["id"] == 2
    assert json.loads(responses[1]["result"]["content"][0]["text"])["service"] == "music-notation-extractor"
