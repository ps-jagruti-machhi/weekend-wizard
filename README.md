# Weekend Wizard

Weekend Wizard is a small local CLI agent that uses an MCP tools server plus a local Ollama model to help answer prompts like:

`Plan a cozy Saturday in New York at (40.7128, -74.0060) with a mystery theme.`

## Files

- `server_fun.py`: MCP tools server for weather, books, jokes, dog photos, and trivia
- `agent_fun.py`: CLI agent client that starts the MCP server over stdio and uses a local Ollama model

## Setup

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install "mcp>=1.2" requests ollama certifi urllib3
ollama pull qwen3:0.6b
```

You can switch models with:

```powershell
$env:WEEKEND_WIZARD_MODEL="llama3.2:3b"
```

## Run

Interactive mode:

```powershell
python agent_fun.py
```

One-shot mode:

```powershell
python agent_fun.py server_fun.py "Give me one trivia question."
```

## Notes

- The tools use free public APIs with no keys required.
- The server tries normal HTTPS verification first and falls back only if this Windows environment cannot validate the remote certificate chain.
- The agent keeps a reflection pass for answer cleanup.
