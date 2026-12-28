#!/usr/bin/env node
/**
 * Register the music-notation-extractor MCP server with local IDEs/assistants.
 *
 * Usage:
 *   node mcp/install.mjs                 # write all detected IDE configs
 *   node mcp/install.mjs --dry-run       # show what would change
 *   node mcp/install.mjs --only=workbuddy,claude-desktop
 *
 * Existing servers are preserved. A timestamped .bak file is written before
 * each modified config. The script never prints existing config values.
 */
import { copyFileSync, existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.resolve(here, "..");
const serverPath = path.join(here, "server.py");
const home = os.homedir();

function findPython() {
  if (process.env.MNE_MCP_PYTHON) return process.env.MNE_MCP_PYTHON;
  const venv = process.platform === "win32"
    ? path.join(repo, ".venv", "Scripts", "python.exe")
    : path.join(repo, ".venv", "bin", "python");
  if (existsSync(venv)) return venv;
  return process.platform === "win32" ? "python" : "python3";
}

const python = findPython();
const baseEntry = { command: python, args: [serverPath], env: {} };
const description =
  "music-notation-extractor MCP — local offline audio/video to sheet music, score editing, 47-rule theory check/auto-fix, harmony, Sargam and exports.";

const adapters = [
  { id: "workbuddy", label: "WorkBuddy", file: path.join(home, ".workbuddy-ai", "mcp.json"), root: ["mcpServers"], entry: baseEntry },
  { id: "claude-desktop", label: "Claude Desktop", file: path.join(home, "AppData", "Roaming", "Claude", "claude_desktop_config.json"), root: ["mcpServers"], entry: baseEntry },
  { id: "cursor", label: "Cursor", file: path.join(home, ".cursor", "mcp.json"), root: ["mcpServers"], entry: baseEntry },
  { id: "windsurf", label: "Windsurf", file: path.join(home, ".codeium", "windsurf", "mcp_config.json"), root: ["mcpServers"], entry: baseEntry },
  { id: "qoder", label: "Qoder", file: path.join(home, ".qoder", "mcp.json"), root: ["mcpServers"], entry: baseEntry },
  { id: "antigravity", label: "Antigravity IDE", file: path.join(home, ".gemini", "antigravity-ide", "mcp_config.json"), root: ["mcpServers"], entry: baseEntry },
  { id: "antigravity-global", label: "Antigravity / Gemini global", file: path.join(home, ".gemini", "config", "mcp_config.json"), root: ["mcpServers"], entry: baseEntry },
  { id: "gemini-cli", label: "Gemini CLI", file: path.join(home, ".gemini", "settings.json"), root: ["mcpServers"], entry: baseEntry },
  {
    id: "minimax",
    label: "MiniMax",
    file: path.join(home, ".minimax", "mcp.json"),
    root: ["mcpServers"],
    entry: { type: "stdio", enabled: true, configured: true, builtin: false, timeout: 600000, description, ...baseEntry },
  },
  { id: "zcode", label: "ZCode", file: path.join(home, ".zcode", "cli", "config.json"), root: ["mcp", "servers"], entry: baseEntry },
  { id: "autoclaw", label: "AutoClaw", file: path.join(home, ".openclaw-autoclaw", "workspace", "config", "mcporter.json"), root: ["mcpServers"], entry: { enabled: true, type: "stdio", ...baseEntry } },
];

const argv = new Set(process.argv.slice(2));
const dryRun = argv.has("--dry-run");
const onlyArg = process.argv.find((value) => value.startsWith("--only="));
const only = onlyArg ? new Set(onlyArg.slice("--only=".length).split(",").map((value) => value.trim()).filter(Boolean)) : null;
const SERVER_KEY = "music-notation-extractor";

function ensureRoot(document, keys) {
  let cursor = document;
  for (const key of keys) {
    if (!cursor[key] || typeof cursor[key] !== "object" || Array.isArray(cursor[key])) {
      cursor[key] = {};
    }
    cursor = cursor[key];
  }
  return cursor;
}

function readJson(file) {
  if (!existsSync(file)) return {};
  const text = readFileSync(file, "utf8").trim();
  if (!text) return {};
  return JSON.parse(text);
}

function stamp() {
  const now = new Date();
  const pad = (value) => String(value).padStart(2, "0");
  return `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
}

function writeJson(file, value) {
  mkdirSync(path.dirname(file), { recursive: true });
  const temp = `${file}.tmp-${process.pid}`;
  writeFileSync(temp, `${JSON.stringify(value, null, 2)}\n`, "utf8");
  renameSync(temp, file);
}

const results = [];
for (const adapter of adapters) {
  if (only && !only.has(adapter.id)) continue;

  const result = { id: adapter.id, label: adapter.label, file: adapter.file, status: "unchanged" };
  try {
    const document = readJson(adapter.file);
    const servers = ensureRoot(document, adapter.root);
    const previous = servers[SERVER_KEY];
    const next = adapter.entry;
    if (previous && JSON.stringify(previous) === JSON.stringify(next)) {
      results.push(result);
      continue;
    }
    if (dryRun) {
      result.status = previous ? "would-update" : "would-add";
      results.push(result);
      continue;
    }
    if (existsSync(adapter.file)) {
      copyFileSync(adapter.file, `${adapter.file}.bak-music-notation-extractor-${stamp()}`);
    }
    servers[SERVER_KEY] = next;
    writeJson(adapter.file, document);
    result.status = previous ? "updated" : "added";
  } catch (error) {
    result.status = "error";
    result.error = error instanceof Error ? error.message : String(error);
  }
  results.push(result);
}

const width = Math.max(...results.map((entry) => entry.label.length), 10);
for (const entry of results) {
  const note = entry.error ? ` — ${entry.error}` : "";
  console.log(`${entry.label.padEnd(width)}  ${entry.status.padEnd(11)}  ${entry.file}${note}`);
}

const changed = results.filter((entry) => entry.status === "added" || entry.status === "updated").length;
const wouldChange = results.filter((entry) => entry.status === "would-add" || entry.status === "would-update").length;
const errors = results.filter((entry) => entry.status === "error").length;
console.log(`\n${dryRun ? "Dry run" : "Done"}: ${dryRun ? wouldChange : changed} config(s) ${dryRun ? "would change" : "changed"}, ${errors} error(s).`);
console.log(`Server: ${python} ${serverPath}`);
console.log("Restart the IDE (or reload its MCP servers) and approve/trust music-notation-extractor when prompted.");
if (errors) process.exitCode = 1;
