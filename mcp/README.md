# music-notation-extractor MCP server

A local [Model Context Protocol](https://modelcontextprotocol.io) stdio server that lets any MCP-capable IDE or assistant drive **music-notation-extractor** directly — no GUI, no running HTTP backend, no cloud calls.

It uses newline-delimited JSON-RPC 2.0 over stdin/stdout and calls the same `sc_engine` code as the desktop app and CLI. It needs **no extra Python packages** beyond the existing engine installation (Python 3.11+). Audio, scores and generated files stay on this machine.

## Quick start

1. Install the engine dependencies as described in the [root README](../README.md#web-local-browser):

   ```bash
   python -m venv .venv
   source .venv/Scripts/activate   # Git Bash on Windows; macOS/Linux: source .venv/bin/activate
   python -m pip install -U pip "setuptools<81"
   python -m pip install -e "engine[dev]"
   ```

2. Register the server with your IDE:

   ```bash
   node mcp/install.mjs                 # all detected IDE configs (backs up existing files)
   node mcp/install.mjs --dry-run       # preview without writing
   node mcp/install.mjs --only=workbuddy,claude-desktop
   ```

   Or add it manually:

   ```json
   {
     "mcpServers": {
       "music-notation-extractor": {
         "command": "D:/000000 Lab/AiMusicNotationDetection/.venv/Scripts/python.exe",
         "args": ["D:/000000 Lab/AiMusicNotationDetection/mcp/server.py"],
         "env": {}
       }
     }
   }
   ```

   On macOS/Linux use `.venv/bin/python` and POSIX paths. Set `MNE_MCP_PYTHON` to override the Python interpreter used by `install.mjs`.

3. Restart the IDE (or reload MCP servers) and approve/trust `music-notation-extractor`.

Manual stdio smoke test:

```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","clientInfo":{"name":"probe","version":"1"}}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
  | .venv/Scripts/python.exe mcp/server.py
```

Other flags: `--tools` prints the tool catalogue, `--version` prints the server version.

## Configuration

| Environment variable | Meaning |
| --- | --- |
| `MNE_MCP_OUTPUT_DIR` | Default directory for generated jobs/exports (otherwise `<repo>/data/mcp`) |
| `MNE_MCP_PYTHON` | Python executable written by `mcp/install.mjs` |

## Tools

| Tool | What it does |
| --- | --- |
| `get_status` | Engine version, Basic Pitch / SwiftF0 availability, supported keys, meters, formats, Sargam options |
| `list_templates` | The 10 built-in score templates and engraving presets |
| `create_template_score` | Create a valid `score_doc` from a template, optionally saving to `output_path` |
| `transcribe_audio` | Full offline audio/video → sheet music pipeline; returns note count, warnings, timing and artifact paths (`score_doc.json`, `score.musicxml`, `score.mid`, `performance.mid`, `score.pdf`, `timing.csv`, …) |
| `import_score` | Import MIDI / MusicXML / MXL into `score_doc` + standard artifacts |
| `check_theory` | 47-rule theory re-check with optional `codes`, `categories`, `max_findings` |
| `autofix_theory` | Safe, idempotent theory auto-fix; optionally save the fixed `score_doc` |
| `apply_score_ops` | Apply Score Studio operations (`add_note`, `set_duration`, `set_tempo`, …) |
| `analyze_harmony` | Extended chords, Roman numerals, cadences, modulation, non-chord tones, counterpoint |
| `build_sargam` | Sa Re Ga Ma sheet + plain text from a `score_map` or `score_doc` |
| `export_score` | Export to MusicXML (inline text or file), PDF or quantized MIDI |
| `analyze_acoustics` | SNR, noise floor, clipping, DC offset, rumble and reverb proxy for an audio/video file |

Score inputs (`score_doc` / `score_map`) accept an inline JSON object, a JSON string, a path to a JSON file, or the separate `score_doc_path` / `score_map_path` argument. Output paths can be absolute or relative to the current working directory.

## Accuracy and privacy

The server runs **100% offline** on the local engine. Transcription is validated for controlled solo-piano and monophonic melody recordings; real recordings, sustain pedal, noisy rooms, octave doubling and full mixes still require human review. Theory auto-fix only applies non-destructive repairs. Nothing is uploaded, and there are no accounts or telemetry.

## Tests

```bash
.venv/Scripts/python.exe -m pytest mcp/tests
```
