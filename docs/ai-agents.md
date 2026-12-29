# Connect an AI agent

Open **AI agents** in Corral. It shows the exact commands for your computer, ready to copy.

| Client | How |
|---|---|
| Claude Code | `claude mcp add --scope user corral -- "<python>" "<corral_agent.py>"` |
| Codex | `codex mcp add corral -- "<python>" "<corral_agent.py>"` |
| Any MCP client with local (stdio) servers | Add the JSON shown in the app to its MCP settings |
| An agent with only a terminal | `Corral.bat status`, `start`, `stop`, `restart`, `propose` |
| Anything that can write a file | Write `corral.json`, described below |

Clients that only accept remote MCP servers, such as ChatGPT on the web, cannot reach Corral directly.

Then ask, for example: *"Set this project up in Corral with Unreal, Blender and Ollama."* Corral has to be open.

## What an agent can do

| Tool | Needs your approval |
|---|---|
| `list_projects`, `detect_tools`, `read_logs`, `check_request` | No |
| `propose_project`: create or change a project | **Always** |
| `start_project` | No, because you approved its programs |
| `stop_project`, also to restart | Only if the agent runs inside that project |
| `take_snapshot` | No |

An agent cannot approve a request, force a stop, restore a snapshot or remove a project. You can turn agents off entirely on the same page.

Approval shows the full path of each program and its options. It covers the program, not what the program does later: if you approve `python build.py`, a later change to `build.py` runs too. These rules guide agents that go through Corral. They do not contain an agent that already has a terminal on your computer.

## corral.json

Put this file in the project folder, and commit it if you like.

```json
{
  "name": "Skyforge",
  "apps": [
    { "name": "Claude Code", "command": "claude", "kind": "console" },
    { "name": "Ollama", "command": "ollama", "args": "serve", "kind": "background" },
    { "name": "Dev server", "command": "npm", "args": "run dev", "kind": "background", "auto": false }
  ],
  "cpu_limit": 80,
  "mem_alert": 24
}
```

- `command`: a full path, a path inside the project folder, or a name found on `PATH`. `%VARIABLES%` work.
- `kind`: `window`, `console` for programs that need a terminal, or `background` for servers. Default: `window`.
- `auto`: whether it launches with the project. Default: `true`.
- `cpu_limit`: percent of the computer. `mem_alert`: gigabytes. Both are optional.

For a project already in Corral, a changed file shows up as a request. For a new one, run `Corral.bat propose <folder>`, or choose **New project**, paste the folder and click **Read corral.json**. **Edit > Write corral.json** creates the file from an existing project.
