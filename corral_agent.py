"""The door for AI agents. Needs nothing but Python and a running Corral.

    python corral_agent.py                       MCP server over stdio
    python corral_agent.py status                every project
    python corral_agent.py start|stop|restart PROJECT
    python corral_agent.py propose [FOLDER]      propose the corral.json of a folder

It can only do what the /agent/ routes of corral.py allow. New programs, and
anything that would close the agent itself, wait for the user's approval.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

VERSION = "0.4.0"
DATA = Path(os.environ.get("CORRAL_DATA") or Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Corral")
PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
TEXTS = Path(__file__).resolve().parent / "web" / "i18n" / "en.json"
client = "AI"


class Problem(Exception):
    pass


def call(route, **body):
    try:
        conf = json.loads((DATA / "agent.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Problem("Corral has not been opened on this computer yet. Ask the user to run Corral.bat.")
    body.update(by=client, pid=os.getpid())
    req = urllib.request.Request(f"http://127.0.0.1:{conf['port']}/agent/{route}", data=json.dumps(body).encode(),
                                 headers={"X-Corral": conf["token"], "Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            view = json.load(e)
            text = json.loads(TEXTS.read_text(encoding="utf-8"))[view["code"]]
        except (ValueError, KeyError, OSError):
            raise Problem(f"Corral answered with an error ({e.code}).")
        for k, v in (view.get("params") or {}).items():
            text = text.replace("{%s}" % k, str(v))
        raise Problem(text)
    except OSError:
        raise Problem("Corral is not running. Ask the user to open Corral.bat.")


APP = {"type": "object", "required": ["name", "command"], "properties": {
    "name": {"type": "string"},
    "command": {"type": "string", "description": "Program to launch: a full path, or a name found on PATH such as 'claude'"},
    "args": {"type": "string", "description": "Command-line options, as one string. The project folder is the working directory."},
    "kind": {"type": "string", "enum": ["window", "console", "background"],
             "description": "window: has its own window. console: needs a terminal, such as Claude Code. background: a server with no window; its output goes to the logs."},
    "auto": {"type": "boolean", "description": "Launch together with the project (default true)"}}}
PROJECT = {"project": {"type": "string", "description": "Project id from list_projects"}}
APP_ID = {"app": {"type": "string", "description": "Application id, to act on that one only"}}


def tool(name, description, props=None, required=(), read=False):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": props or {}, "required": list(required)},
            "annotations": {"readOnlyHint": read, "destructiveHint": name == "stop_project", "openWorldHint": False}}


TOOLS = {t["name"]: (t, route) for t, route in [
    (tool("list_projects", "List the projects in Corral with their applications, status and CPU, memory and GPU usage.", read=True), "projects"),
    (tool("detect_tools", "Find installed tools that suit a project folder (Unreal Engine, Blender, Claude Code, Ollama). Use the results in propose_project.",
          {"folder": {"type": "string", "description": "Full path of the project folder"}}, ["folder"], True), "detect"),
    (tool("propose_project", "Propose a new project, or changes to an existing one. Nothing is saved until the user approves it in the Corral window. "
          "For an existing project, 'apps' replaces the whole list, so include the applications to keep. Tell the user to review it, then call check_request.",
          {**PROJECT, "name": {"type": "string"}, "folder": {"type": "string", "description": "Full path of the project folder"},
           "apps": {"type": "array", "items": APP},
           "cpu_limit": {"type": ["number", "null"], "description": "Maximum CPU, in percent of the computer"},
           "mem_alert": {"type": ["number", "null"], "description": "Warn the user above this much memory, in GB"}}), "propose"),
    (tool("check_request", "See whether the user approved a request. Waits up to 30 seconds for an answer. If it was declined, do not propose the same thing again unless asked.",
          {"request": {"type": "string"}}, ["request"], True), "request"),
    (tool("start_project", "Start a project, or one of its applications.", {**PROJECT, **APP_ID}, ["project"]), "start"),
    (tool("stop_project", "Close a project, or one of its applications. Windows with unsaved work ask the user first. If you run inside the project, the user has to approve.",
          {**PROJECT, **APP_ID, "restart": {"type": "boolean", "description": "Start the project again once it has closed"}}, ["project"]), "stop"),
    (tool("read_logs", "Read the recent output of an application that has no terminal.", {**PROJECT, **APP_ID}, ["project", "app"], True), "logs"),
    (tool("take_snapshot", "Save a copy of the project's files, for example before a risky change. Unsaved work in open programs is not included.",
          {**PROJECT, "note": {"type": "string"}}, ["project"]), "snapshot"),
]}


def answer(msg):
    """One JSON-RPC message in, one result out."""
    global client
    method, params = msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        info = params.get("clientInfo") or {}
        client = str(info.get("title") or info.get("name") or "AI")
        asked = params.get("protocolVersion")
        return {"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[-1], "capabilities": {"tools": {}},
                "serverInfo": {"name": "corral", "title": "Corral", "version": VERSION},
                "instructions": "Corral groups the programs of a project so that they can be started, measured and stopped together on Windows. "
                                "To set up a project: detect_tools, propose_project, ask the user to approve it in Corral, check_request, then start_project if they want it."}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [t for t, _ in TOOLS.values()]}
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in TOOLS:
            raise KeyError(f"Unknown tool: {name}")
        spec, route = TOOLS[name]
        args = {k: v for k, v in args.items() if k in spec["inputSchema"]["properties"]}
        if name == "check_request":
            args["wait"] = 30
        try:
            text, bad = json.dumps(call(route, **args), ensure_ascii=False), False
        except Problem as e:
            text, bad = str(e), True
        return {"content": [{"type": "text", "text": text}], "isError": bad}
    raise KeyError(f"Unknown method: {method}")


def serve():
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        out = {"jsonrpc": "2.0", "id": None}
        try:
            msg = json.loads(line)
            if not isinstance(msg, dict):
                raise ValueError
            if "id" not in msg or "method" not in msg:
                continue   # a notification or a response: nothing to answer
            out["id"] = msg["id"]
            out["result"] = answer(msg)
        except ValueError:
            out["error"] = {"code": -32700, "message": "Parse error"}
        except KeyError as e:
            out["error"] = {"code": -32601, "message": str(e.args[0])}
        except Exception as e:
            out["error"] = {"code": -32603, "message": str(e)}
        sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode() + b"\n")
        sys.stdout.buffer.flush()


def cli(args):
    global client
    client = "Terminal"
    verb = args[0]
    if verb == "status":
        for p in call("projects")["projects"]:
            u = p["usage"]
            use = f"  CPU {u['cpu_percent']:.0f}%  {u['memory_bytes'] / 2**30:.1f} GB" if u else ""
            print(f"{p['id']}  {p['status']:<8} {p['name']}{use}")
    elif verb in ("start", "stop", "restart") and len(args) == 2:
        found = [p for p in call("projects")["projects"] if args[1].lower() in (p["id"], p["name"].lower())]
        if len(found) != 1:
            raise Problem(f"No single project is called {args[1]}. Run 'status' for the ids.")
        extra = {"restart": True} if verb == "restart" else {}
        r = call("start" if verb == "start" else "stop", project=found[0]["id"], **extra)
        print("Waiting for the user's approval in Corral." if r.get("request") else r["status"])
    elif verb == "propose":
        folder = Path(args[1] if len(args) > 1 else ".").resolve()
        try:
            data = json.loads((folder / "corral.json").read_text(encoding="utf-8-sig"))
            fields = {k: data[k] for k in ("name", "apps", "cpu_limit", "mem_alert") if k in data}
        except (OSError, ValueError, TypeError) as e:
            raise Problem(f"corral.json could not be read: {e}")
        call("propose", folder=str(folder), **{"name": folder.name, **fields})
        print("Proposed. The user can approve it in Corral.")
    else:
        raise Problem(__doc__.strip())


if __name__ == "__main__":
    if len(sys.argv) == 1:
        serve()
    else:
        sys.stdout.reconfigure(errors="replace")
        try:
            cli(sys.argv[1:])
        except Problem as e:
            sys.exit(str(e))
