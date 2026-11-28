#!/usr/bin/env python3
"""cc-timeline: turn Claude Code session logs into an HTML timeline.

Claude Code saves every session as a .jsonl log under ~/.claude/projects/.
This tool reads those logs and writes one self-contained HTML page per
session (plus an index page) showing every request, every tool call
(shell commands, file edits, browser steps, subagents...) with timing,
inputs and outputs.

Examples:
  cc-timeline                      list sessions of the project in this folder
  cc-timeline --latest             build the newest session
  cc-timeline 279727dc             build one session (id prefix)
  cc-timeline path/to/log.jsonl    build from a log file directly
  cc-timeline --all                build every session of the project
  cc-timeline --latest --redact    hide likely secrets, emails and home paths
  cc-timeline --list-projects      list every project that has logs
  cc-timeline -p ~/code/my-app --latest
                                   newest session of another project folder
  cc-timeline -p ~/.claude/projects/-home-me-code-my-app --all
                                   -p also takes the log folder itself

Which sessions: without -p, cc-timeline uses the sessions of the folder you
run it in (or the nearest parent folder that has sessions). A session belongs
to the folder Claude Code was started in. If the current folder has none, pass
-p with that folder, or find it with --list-projects.

Only the Python standard library is used. Python 3.8+.
"""
import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import webbrowser
from pathlib import Path

__version__ = "0.3.0"
TESTED_CLAUDE_CODE = "2.1.x"


# ================================================================ locations
def claude_home():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude"))


def projects_root():
    return claude_home() / "projects"


def encode_project(path):
    """Claude Code names a project's log folder after its path, with every
    character that is not a letter or digit turned into '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def find_project(start, root):
    """Log folder for `start` or the nearest parent folder that has one."""
    p = Path(start).resolve()
    for cand in [p, *p.parents]:
        d = root / encode_project(cand)
        if d.is_dir() and any(d.glob("*.jsonl")):
            return d
    return None


def project_cwd(project_dir):
    """Read the real working folder from the first log that records one."""
    for log in sorted(project_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:3]:
        with open(log, encoding="utf-8", errors="replace") as f:
            for i, line in enumerate(f):
                if i > 200:
                    break
                if '"cwd"' in line:
                    try:
                        cwd = json.loads(line).get("cwd")
                    except json.JSONDecodeError:
                        continue
                    if cwd:
                        return cwd
    return None


# ================================================================ helpers
def ts(s):
    if not s or not isinstance(s, str):
        return None
    s = s.replace("Z", "+00:00")
    m = re.match(r"^(.*T\d\d:\d\d:\d\d)(\.\d+)?(.*)$", s)   # py<3.11 wants 0/3/6 digit fractions
    if m and m.group(2):
        s = m.group(1) + (m.group(2) + "000000")[:7] + m.group(3)
    try:
        return dt.datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


def clip(s, n):
    if not isinstance(s, str):
        s = json.dumps(s, ensure_ascii=False, indent=1)
    return s if len(s) <= n else s[:n] + "\n… [{:,} more characters cut]".format(len(s) - n)


CATEGORIES = {
    "shell": "Shell commands", "read": "Read & search files", "edit": "Edit & write files",
    "blender": "Blender", "browser": "Browser", "agent": "Subagents", "web": "Web search",
    "connector": "Connectors", "app": "App bookkeeping", "other": "Other",
}


def category(name):
    if name in ("Bash", "BashOutput", "KillShell", "KillBash", "Monitor", "TaskStop", "PowerShell") \
            or name.startswith("mcp__terminal__"):
        return "shell"
    if name in ("Read", "Grep", "Glob", "LS"):
        return "read"
    if name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return "edit"
    if name.startswith("mcp__Blender__") or name.startswith("mcp__blender__"):
        return "blender"
    if name.startswith(("mcp__claude-in-chrome__", "mcp__Claude_Browser__", "mcp__playwright__",
                        "mcp__puppeteer__", "mcp__chrome-devtools__")):
        return "browser"
    if name in ("Agent", "Task", "Workflow", "SendMessage"):
        return "agent"
    if name in ("WebSearch", "WebFetch"):
        return "web"
    if name.startswith("mcp__ccd_") or name in (
            "ToolSearch", "Skill", "TodoWrite", "TodoRead", "AskUserQuestion", "ScheduleWakeup",
            "EnterPlanMode", "ExitPlanMode", "SendUserFile", "Artifact", "TaskCreate",
            "TaskUpdate", "TaskList", "TaskGet", "SubagentHandback"):
        return "app"
    if name.startswith("mcp__"):
        return "connector"
    return "other"


SERVER_NAMES = {"claude-in-chrome": "Chrome", "Claude_Browser": "Pane", "Blender": "Blender",
                "terminal": "Term", "visualize": "Widget", "scheduled-tasks": "Sched"}


def short_name(name):
    if not name.startswith("mcp__"):
        return name
    parts = name.split("__")
    srv, tool = (parts[1] if len(parts) > 2 else "mcp"), parts[-1]
    if srv.startswith("ccd_"):
        srv = "App"
    elif srv in SERVER_NAMES:
        srv = SERVER_NAMES[srv]
    elif len(srv) > 20 and "-" in srv:      # uuid-named connector
        srv = "Conn"
    if tool.endswith("_mcp"):
        tool = tool[:-4]
    return "{} {}".format(srv, tool)


def summary(name, inp, cwd):
    if not isinstance(inp, dict):
        return ""

    def rel(p):
        if cwd and isinstance(p, str) and p.startswith(cwd.rstrip("/") + "/"):
            return p[len(cwd.rstrip("/")) + 1:]
        return p or ""

    if name == "Bash":
        return inp.get("description") or (inp.get("command") or "").split("\n")[0]
    if name in ("Read", "Write", "Edit", "MultiEdit", "NotebookEdit"):
        return rel(inp.get("file_path") or inp.get("notebook_path"))
    if name in ("Grep", "Glob"):
        return str(inp.get("pattern", "")) + ("  in " + rel(inp["path"]) if inp.get("path") else "")
    if name in ("Agent", "Task"):
        return "{} [{}]".format(inp.get("description", ""), inp.get("subagent_type") or "general")
    if name == "WebSearch":
        return inp.get("query", "")
    if name == "WebFetch":
        return inp.get("url", "")
    if name == "TodoWrite" and isinstance(inp.get("todos"), list):
        cur = [t.get("content") for t in inp["todos"] if isinstance(t, dict) and t.get("status") == "in_progress"]
        return "todo list: {} items".format(len(inp["todos"])) + (" — now: " + cur[0] if cur and cur[0] else "")
    if name.endswith("update_plan"):
        if isinstance(inp.get("items"), list):
            cur = [i.get("content") for i in inp["items"] if isinstance(i, dict) and i.get("status") == "in_progress"]
            return "plan: {} steps".format(len(inp["items"])) + (" — now: " + cur[0] if cur and cur[0] else "")
        return "advance plan" if inp.get("advance") else "update plan"
    if name.endswith("wrap_up"):
        return inp.get("recap", "")
    if name.endswith("browser_batch") and isinstance(inp.get("actions"), list):
        acts = inp["actions"]
        return "{} browser steps: ".format(len(acts)) + ", ".join(
            str(a.get("name", "?")) for a in acts[:6] if isinstance(a, dict))
    for k in ("action_summary", "description", "query", "url", "title", "prompt", "skill", "code", "text", "action"):
        v = inp.get(k)
        if isinstance(v, str) and v.strip():
            v = v.strip().split("\n")[0]
            if k == "action" and inp.get("coordinate"):
                v += " {}".format(inp["coordinate"])
            return v
    for v in inp.values():
        if isinstance(v, str) and v.strip():
            return v.strip().split("\n")[0]
    return ""


def result_text(content):
    if isinstance(content, str):
        return content
    out = []
    for c in content or []:
        if not isinstance(c, dict):
            continue
        t = c.get("type")
        if t == "text":
            out.append(c.get("text", ""))
        elif t == "image":
            out.append("[image]")
        elif t == "tool_reference":
            out.append("[loaded tool {}]".format(c.get("tool_name")))
        else:
            out.append("[{}]".format(t))
    return "\n".join(out)


# ================================================================ redaction
_REDACT = [
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.S),
     "[REDACTED PRIVATE KEY]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "[REDACTED JWT]"),
    (re.compile(r"\b(?:sk|rk|pk)-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_-]{16,}"), "[REDACTED KEY]"),
    (re.compile(r"\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{10,}"), "[REDACTED KEY]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}"), "[REDACTED TOKEN]"),
    (re.compile(r"\bglpat-[A-Za-z0-9_-]{16,}"), "[REDACTED TOKEN]"),
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"), "[REDACTED TOKEN]"),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), "[REDACTED KEY]"),
    (re.compile(r"\bhf_[A-Za-z0-9]{30,}"), "[REDACTED TOKEN]"),
    (re.compile(r"\bnpm_[A-Za-z0-9]{30,}"), "[REDACTED TOKEN]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/-]{16,}=*"), r"\1 [REDACTED]"),
    (re.compile(r"(?i)\b([a-z0-9_.-]*(?:api[_-]?key|apikey|token|secret|passw(?:or)?d|pwd|auth|credential)[a-z0-9_.-]*)"
                r"(\"?\s*[:=]\s*[\"']?)([^\s\"',;&}]{6,})"), r"\1\2[REDACTED]"),
    (re.compile(r"(?i)(://[^/\s:@]+:)[^@\s/]+@"), r"\1[REDACTED]@"),       # user:pass@host in URLs
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[email]"),
]


def git_identity():
    """The git user name and email, which often appear in logs (commits, configs)."""
    import subprocess
    terms = []
    for key in ("user.name", "user.email"):
        try:
            v = subprocess.run(["git", "config", "--global", key], capture_output=True, text=True,
                               timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            v = ""
        if v:
            terms.append(v)
            if key == "user.email" and "@" in v:
                terms.append(v.split("@")[0])
    return [t for t in terms if len(t) >= 4]


def make_redactor(extra_terms=(), use_git_identity=True):
    home = str(Path.home())
    user = Path.home().name
    if use_git_identity:
        extra_terms = list(extra_terms) + git_identity()
    # user-given terms first (longest first), so e.g. a full email goes before its local part
    pats = [(re.compile(re.escape(t), re.I), "[REDACTED]")
            for t in sorted({t for t in extra_terms if t}, key=len, reverse=True)]
    pats += list(_REDACT)
    pats.append((re.compile(re.escape(home)), "~"))
    pats.append((re.compile(r"(/home/|/Users/|\\Users\\)[^/\\\s]+"), r"\1<user>"))
    if user and len(user) >= 5:     # long enough to match inside words (catches "\nName" in escaped text)
        pats.append((re.compile(re.escape(user), re.I), "<user>"))
    elif user and len(user) >= 3:
        pats.append((re.compile(r"\b" + re.escape(user) + r"\b", re.I), "<user>"))

    def redact(s):
        for rx, rep in pats:
            s = rx.sub(rep, s)
        return s
    return redact


def redact_tree(obj, redact, skip_keys=("sid", "id", "agent_id", "cat", "kind", "name")):
    if isinstance(obj, dict):
        return {k: (v if k in skip_keys else redact_tree(v, redact, skip_keys)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_tree(v, redact, skip_keys) for v in obj]
    if isinstance(obj, str):
        return redact(obj)
    return obj


# ================================================================ parsing
def parse_log(path, with_turns=True, clip_in=2500, clip_out=2500, clip_text=1500):
    """Read one .jsonl log. Unknown or malformed lines are skipped."""
    turns, calls_by_id = [], {}
    info = {"title": None, "cost": None, "cwd": None, "versions": set(), "models": set(),
            "start": None, "end": None, "skipped": 0}
    seen_usage = set()

    def cur_turn():
        if not turns:
            turns.append({"prompt": "(session start)", "t": info["start"], "kind": "start",
                          "items": [], "out_tokens": 0})
        return turns[-1]

    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                info["skipped"] += 1
                continue
            if not isinstance(d, dict):
                continue
            typ = d.get("type")
            if typ == "custom-title" or typ == "summary":
                info["title"] = d.get("customTitle") or d.get("summary") or info["title"]
                continue
            if typ == "cost-state":
                info["cost"] = d.get("totalCostUSD")
                continue
            if typ not in ("user", "assistant"):
                continue
            if with_turns and d.get("isSidechain"):      # older versions logged subagents inline
                continue
            t = ts(d.get("timestamp"))
            if t:
                info["start"] = info["start"] or t
                info["end"] = t
            info["cwd"] = info["cwd"] or d.get("cwd")
            if d.get("version"):
                info["versions"].add(d["version"])
            msg = d.get("message") if isinstance(d.get("message"), dict) else {}
            content = msg.get("content")

            if typ == "user":
                if isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
                    for c in content:
                        if not (isinstance(c, dict) and c.get("type") == "tool_result"):
                            continue
                        call = calls_by_id.get(c.get("tool_use_id"))
                        if call:
                            call["end"] = t
                            call["error"] = bool(c.get("is_error"))
                            call["output"] = clip(result_text(c.get("content")), clip_out)
                            tur = d.get("toolUseResult")
                            if isinstance(tur, dict) and tur.get("agentId"):
                                call["agent_id"] = tur["agentId"]
                    continue
                if d.get("isMeta") or not with_turns:
                    continue
                if isinstance(content, str):
                    text = content
                else:
                    text = "\n".join(c.get("text", "") for c in content or []
                                     if isinstance(c, dict) and c.get("type") == "text")
                if not text.strip():
                    continue
                kind = (d.get("origin") or {}).get("kind") if isinstance(d.get("origin"), dict) else None
                kind = kind or d.get("turnOrigin") or "human"
                if text.startswith("This session is being continued"):
                    kind, text = "compact", "Context was full: the conversation was summarized and continued."
                elif "forked from another session" in text and "<system-reminder>" in text:
                    kind, text = "fork", "Session forked from another session."
                elif text.lstrip().startswith(("<command-name>", "<local-command-stdout>")):
                    kind = "notify"
                elif kind != "human":
                    kind = "notify"
                turns.append({"prompt": clip(text, 4000), "t": t, "kind": kind, "items": [], "out_tokens": 0})
                continue

            # assistant message: text blocks and tool calls
            usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else {}
            if msg.get("model") and not str(msg["model"]).startswith("<"):
                info["models"].add(msg["model"])
            mid = msg.get("id")
            if usage and mid not in seen_usage:
                seen_usage.add(mid)
                cur_turn()["out_tokens"] += usage.get("output_tokens") or 0
            for c in content if isinstance(content, list) else []:
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "text" and (c.get("text") or "").strip():
                    cur_turn()["items"].append({"kind": "say", "t": t, "text": clip(c["text"].strip(), clip_text)})
                elif c.get("type") in ("tool_use", "server_tool_use"):
                    name = c.get("name") or "?"
                    inp = c.get("input")
                    shown = inp
                    if name == "Bash" and isinstance(inp, dict) and isinstance(inp.get("command"), str):
                        shown = inp["command"]
                    call = {"kind": "call", "id": c.get("id"), "t": t, "end": None, "name": name,
                            "label": short_name(name), "cat": category(name),
                            "sum": clip(summary(name, inp, info["cwd"]), 220),
                            "input": clip(shown, clip_in), "output": None, "error": False}
                    if name == "Bash" and isinstance(inp, dict) and inp.get("run_in_background"):
                        call["sum"] += "  (background)"
                    calls_by_id[call["id"]] = call
                    cur_turn()["items"].append(call)
    info["turns"] = turns
    return info


def attach_subagents(data, session_dir, **clips):
    sub = Path(session_dir) / "subagents"
    if not sub.is_dir():
        return
    for turn in data["turns"]:
        for it in turn["items"]:
            aid = it.get("agent_id") if it.get("kind") == "call" else None
            if not aid:
                continue
            p = sub / "agent-{}.jsonl".format(aid)
            if p.exists():
                sd = parse_log(p, with_turns=False, **clips)
                it["children"] = [x for tt in sd["turns"] for x in tt["items"] if x["kind"] == "call"]


def finish(data):
    for turn in data["turns"]:
        calls = [i for i in turn["items"] if i["kind"] == "call"]
        times = [x for i in turn["items"] for x in (i.get("t"), i.get("end")) if x]
        turn["end"] = max(times) if times else turn["t"]
        turn["n_calls"] = len(calls) + sum(len(c.get("children", [])) for c in calls)
    return data


# ================================================================ sessions
def session_title(project_dir, log):
    tj = project_dir / log.stem / "custom-title.json"
    if tj.exists():
        try:
            t = json.loads(tj.read_text(encoding="utf-8")).get("customTitle")
            if t:
                return t
        except (OSError, ValueError):
            pass
    first_prompt = None
    with open(log, encoding="utf-8", errors="replace") as f:
        for i, line in enumerate(f):
            if i > 400:
                break
            if '"custom-title"' in line or '"type":"summary"' in line:
                try:
                    d = json.loads(line)
                    t = d.get("customTitle") or d.get("summary")
                    if t:
                        return t
                except ValueError:
                    pass
            if first_prompt is None and '"type":"user"' in line:
                try:
                    c = json.loads(line).get("message", {}).get("content")
                    if isinstance(c, str) and not c.startswith("<"):
                        first_prompt = c.strip().split("\n")[0][:70]
                except (ValueError, AttributeError):
                    pass
    return first_prompt or "(untitled)"


def list_sessions(project_dir):
    rows = []
    for p in sorted(project_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True):
        st = p.stat()
        rows.append({"id": p.stem, "path": p, "title": session_title(project_dir, p),
                     "mtime": st.st_mtime, "size": st.st_size})
    return rows


# ================================================================ output
def build_page(data, sid, out_dir, redacted):
    payload = {"sid": sid, "turns": data["turns"], "title": data["title"], "start": data["start"],
               "end": data["end"], "cwd": data["cwd"], "cost": data["cost"],
               "versions": sorted(data["versions"]), "models": sorted(data["models"]),
               "redacted": redacted, "tool": "cc-timeline " + __version__}
    js = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    page = TEMPLATE.replace("__TITLE__", html.escape(data["title"] or sid)).replace("__DATA__", js)
    out = Path(out_dir) / "{}.html".format(sid)
    out.write_text(page, encoding="utf-8")
    return out


def build_one(row, out_dir, redactor=None, clips=None):
    clips = clips or {}
    data = parse_log(row["path"], **clips)
    data["title"] = data["title"] or row["title"]
    attach_subagents(data, row["path"].with_suffix(""), **clips)
    finish(data)
    if redactor:
        data = redact_tree(data, redactor)
        data["versions"], data["models"] = set(data["versions"]), set(data["models"])
    out = build_page(data, row["id"], out_dir, bool(redactor))
    stats = {"title": data["title"], "start": data["start"], "end": data["end"],
             "prompts": sum(t["kind"] == "human" for t in data["turns"]),
             "calls": sum(t["n_calls"] for t in data["turns"]), "redacted": bool(redactor)}
    return out, stats


def build_index(built, out_dir, project_label):
    items = []
    for sid, b in sorted(built.items(), key=lambda kv: kv[1].get("start") or 0, reverse=True):
        when = dt.datetime.fromtimestamp(b["start"]).strftime("%Y-%m-%d %H:%M") if b.get("start") else "?"
        items.append('<a class="row" href="{}.html"><span class="t">{}</span>'
                     '<span class="m">{} · {} requests · {} actions{}</span></a>'.format(
                         html.escape(sid), html.escape(b.get("title") or sid), when, b.get("prompts", 0),
                         b.get("calls", 0), " · redacted" if b.get("redacted") else ""))
    page = (INDEX_TEMPLATE.replace("__PROJECT__", html.escape(project_label))
            .replace("__ROWS__", "\n".join(items) or "<p>No sessions built yet.</p>"))
    out = Path(out_dir) / "index.html"
    if out.exists() and INDEX_MARK not in out.read_text(encoding="utf-8", errors="replace")[:2000]:
        # never overwrite an index.html that cc-timeline did not make (e.g. -o pointed at a website folder)
        out = Path(out_dir) / "cc-timeline-index.html"
    out.write_text(page, encoding="utf-8")
    return out


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "{:.0f} {}".format(n, unit) if unit == "B" else "{:.1f} {}".format(n, unit)
        n /= 1024.0


# ================================================================ cli
def main(argv=None):
    ap = argparse.ArgumentParser(prog="cc-timeline", description=__doc__.split("\n\n")[1],
                                 epilog=__doc__.split("Examples:")[1].split("\n\nOnly")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("session", nargs="?", help="session id, id prefix, or path to a .jsonl log")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--latest", action="store_true", help="build the newest session")
    g.add_argument("--all", action="store_true", help="build every session of the project")
    g.add_argument("--list-projects", action="store_true", help="list every project that has logs")
    ap.add_argument("-p", "--project", help="project folder (your code folder, or its log folder under "
                                            "~/.claude/projects). Default: the current folder")
    ap.add_argument("-o", "--out", help="output folder (default: ~/claude-timelines/<project>)")
    ap.add_argument("--redact", action="store_true",
                    help="hide likely secrets, emails, your user name and home paths (best effort)")
    ap.add_argument("--redact-term", action="append", default=[], metavar="TEXT",
                    help="extra text to hide, e.g. a client name (repeatable; implies --redact)")
    ap.add_argument("--max-chars", type=int, default=2500,
                    help="characters kept from each tool input and output (default 2500)")
    ap.add_argument("--open", action="store_true", help="open the result in your web browser")
    ap.add_argument("-V", "--version", action="version",
                    version="cc-timeline {} (tested with Claude Code {})".format(__version__, TESTED_CLAUDE_CODE))
    a = ap.parse_args(argv)

    root = projects_root()
    if a.list_projects:
        if not root.is_dir():
            sys.exit("No Claude Code logs found at {}".format(root))
        dirs = [d for d in root.iterdir() if d.is_dir() and any(d.glob("*.jsonl"))]
        dirs.sort(key=lambda d: max(p.stat().st_mtime for p in d.glob("*.jsonl")), reverse=True)
        print("Projects in {} (most recent first):".format(root))
        for d in dirs:
            n = len(list(d.glob("*.jsonl")))
            print("  {:4} sessions  {}".format(n, project_cwd(d) or d.name))
        print("\nUse one with:  cc-timeline -p <folder>")
        return 0

    # a direct path to a log file
    if a.session and a.session.endswith(".jsonl") and Path(a.session).is_file():
        log = Path(a.session).resolve()
        project_dir = log.parent
        rows = [{"id": log.stem, "path": log, "title": session_title(project_dir, log),
                 "mtime": log.stat().st_mtime, "size": log.stat().st_size}]
        chosen = rows
    else:
        if a.project:
            pp = Path(a.project).expanduser()
            project_dir = pp if (pp.is_dir() and any(pp.glob("*.jsonl"))) else find_project(pp, root)
        else:
            project_dir = find_project(Path.cwd(), root)
        if not project_dir:
            where = a.project or os.getcwd()
            sys.exit("No Claude Code sessions found for {}.\n"
                     "Run this inside a folder where you used Claude Code, pass -p <folder>,\n"
                     "or see all projects with:  cc-timeline --list-projects".format(where))
        rows = list_sessions(project_dir)
        if not (a.session or a.latest or a.all):
            print("Sessions for {} (newest first):".format(project_cwd(project_dir) or project_dir.name))
            for r in rows:
                when = dt.datetime.fromtimestamp(r["mtime"]).strftime("%Y-%m-%d %H:%M")
                print("  {}  {}  {:>9}  {}".format(r["id"][:8], when, human_size(r["size"]), r["title"]))
            print("\nBuild one with:  cc-timeline <id>   (or --latest / --all)")
            return 0
        if a.all:
            chosen = rows
        elif a.latest:
            chosen = rows[:1]
        else:
            chosen = [r for r in rows if r["id"].startswith(a.session)]
            if not chosen:
                sys.exit("No session id starts with {!r}. Run cc-timeline with no arguments to list them.".format(a.session))
            if len(chosen) > 1:
                sys.exit("{!r} matches {} sessions; give more characters.".format(a.session, len(chosen)))

    label = project_cwd(project_dir) or project_dir.name
    out_dir = Path(a.out).expanduser() if a.out else Path.home() / "claude-timelines" / project_dir.name
    out_dir.mkdir(parents=True, exist_ok=True)
    redactor = make_redactor(a.redact_term) if (a.redact or a.redact_term) else None
    clips = {"clip_in": a.max_chars, "clip_out": a.max_chars, "clip_text": max(a.max_chars // 2, 300)}

    state_file = out_dir / ".cc-timeline.json"
    try:
        built = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        built = {}
    print("Building {} timeline(s) into {}".format(len(chosen), out_dir))
    last = None
    for r in chosen:
        out, stats = build_one(r, out_dir, redactor, clips)
        built[r["id"]] = stats
        last = out
        print("  {}  {:<48}  {:>6} actions  {}".format(r["id"][:8], (stats["title"] or "")[:48],
                                                       stats["calls"], out.name))
    state_file.write_text(json.dumps(built), encoding="utf-8")
    index = build_index(built, out_dir, "[redacted]" if redactor else label)
    print("Index: {}".format(index))
    if len(chosen) == 1:
        print("Page:  {}".format(last))
    if redactor:
        print("Redaction is best effort: look through the page before you share it.")
    if a.open:
        webbrowser.open((last if len(chosen) == 1 else index).resolve().as_uri())
    return 0


# ================================================================ templates
TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__ · Timeline</title>
<style>
:root{--bg:#f6f5f2;--panel:#fff;--ink:#1d1d1b;--mute:#6b6a66;--faint:#9b9993;--line:#e4e2dc;--hover:#f0eee9;--sel:#e8eefc;--accent:#2f6fd6;
--shell:#2f6fd6;--read:#6b7a8f;--edit:#c2410c;--blender:#e08a00;--browser:#0e9f6e;--agent:#8b3fd9;
--web:#0891b2;--app:#a3a19b;--connector:#c0267a;--other:#57534e;--err:#d92d20;--mono:ui-monospace,SFMono-Regular,Menlo,monospace}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#141413;--panel:#1d1d1b;--ink:#ecebe7;--mute:#9a9893;--faint:#6f6d68;--line:#2e2d2a;--hover:#262522;--sel:#1f2a44;--accent:#6aa0ff;
--shell:#6aa0ff;--read:#9aa8bb;--edit:#ff8a4c;--blender:#ffb232;--browser:#34d399;--agent:#b78af5;--web:#38c6e6;--app:#6f6d68;--connector:#f062a8;--other:#a8a29e;--err:#ff6b5e}}
:root[data-theme=dark]{--bg:#141413;--panel:#1d1d1b;--ink:#ecebe7;--mute:#9a9893;--faint:#6f6d68;--line:#2e2d2a;--hover:#262522;--sel:#1f2a44;--accent:#6aa0ff;
--shell:#6aa0ff;--read:#9aa8bb;--edit:#ff8a4c;--blender:#ffb232;--browser:#34d399;--agent:#b78af5;--web:#38c6e6;--app:#6f6d68;--connector:#f062a8;--other:#a8a29e;--err:#ff6b5e}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;display:flex;flex-direction:column}
button{font:inherit;color:inherit;background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:5px 10px;cursor:pointer}
button:hover{background:var(--hover)}
button:disabled{opacity:.4;cursor:default}
button.on{background:var(--ink);color:var(--bg);border-color:var(--ink)}
input[type=search]{font:inherit;color:var(--ink);background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:6px 10px}
kbd{font:11px var(--mono);border:1px solid var(--line);border-bottom-width:2px;border-radius:4px;padding:0 4px;background:var(--panel);color:var(--mute)}
.dot{width:9px;height:9px;border-radius:50%;display:inline-block;flex:none}
.mute{color:var(--mute)}
pre{margin:0;white-space:pre-wrap;word-break:break-word;font:12px/1.45 var(--mono);background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:8px 10px;overflow:auto;color:var(--ink)}
.badge-err{font-size:10.5px;color:#fff;background:var(--err);border-radius:4px;padding:0 5px;font-weight:600}
.pill{font-size:11px;font-weight:600;padding:1px 8px;border-radius:99px;background:var(--hover);border:1px solid var(--line);color:var(--mute)}
.tip{position:fixed;z-index:50;pointer-events:none;background:var(--ink);color:var(--bg);font-size:12px;padding:6px 9px;border-radius:7px;max-width:380px;box-shadow:0 4px 14px rgba(0,0,0,.2);display:none}
/* header + tabs */
header{border-bottom:1px solid var(--line);padding:12px 18px 0;background:var(--bg)}
h1{font-size:17px;margin:0;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.meta{color:var(--mute);font-size:12.5px;margin-top:2px}
.tabs{display:flex;gap:4px;margin-top:10px}
.tab{border:0;border-bottom:2px solid transparent;border-radius:0;background:transparent;padding:6px 12px;font-weight:600;color:var(--mute)}
.tab:hover{background:transparent;color:var(--ink)}
.tab.on{color:var(--ink);border-bottom-color:var(--accent);background:transparent}
.view{flex:1;min-height:0;display:none}
.view.on{display:flex;flex-direction:column}
/* ---------------- overview */
#ov{overflow:auto}
.ovw{max-width:1240px;width:100%;margin:0 auto;padding:16px 16px 60px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:8px}
.kpi{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:11px 14px}
.kpi .v{font-size:23px;font-weight:650;font-variant-numeric:tabular-nums;letter-spacing:-.01em}
.kpi .l{font-size:12px;color:var(--mute)}
.kpi.click{cursor:pointer}.kpi.click:hover{background:var(--hover)}
.filters{display:flex;gap:6px;flex-wrap:wrap;align-items:center;min-height:32px;margin:4px 0 10px;font-size:12.5px}
.fchip{display:inline-flex;gap:6px;align-items:center;background:var(--ink);color:var(--bg);border-radius:99px;padding:3px 6px 3px 11px}
.fchip button{background:transparent;border:0;color:var(--bg);padding:0 4px;opacity:.7}
.grid{display:grid;grid-template-columns:repeat(12,1fr);gap:12px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:12px 14px;min-width:0}
.card h3{margin:0 0 10px;font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--mute);font-weight:600;display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}
.card h3 .x{text-transform:none;letter-spacing:0;font-weight:400}
.c4{grid-column:span 4}.c6{grid-column:span 6}.c8{grid-column:span 8}.c12{grid-column:span 12}
@media (max-width:900px){.c4,.c6,.c8{grid-column:span 12}}
.hb{display:grid;grid-template-columns:minmax(90px,40%) 1fr 58px;gap:8px;align-items:center;padding:3px 4px;border-radius:6px;cursor:pointer;font-size:12.5px}
.hb:hover{background:var(--hover)}
.hb.on{background:var(--sel)}
.hb .k{display:flex;gap:6px;align-items:center;white-space:nowrap;overflow:hidden}
.hb .k span:last-child{overflow:hidden;text-overflow:ellipsis}
.hb .bar{height:10px;border-radius:5px;min-width:2px}
.hb .v{text-align:right;color:var(--mute);font-variant-numeric:tabular-nums}
.hist{display:flex;align-items:flex-end;gap:2px;height:120px;padding-top:6px}
.hist div{flex:1;border-radius:3px 3px 0 0;cursor:pointer;display:flex;flex-direction:column-reverse;min-width:2px;overflow:hidden}
.hist div i{display:block}
.hist div:hover{filter:brightness(1.15)}
.hist div.dim{opacity:.25}
.haxis{display:flex;justify-content:space-between;font-size:11px;color:var(--mute);margin-top:4px}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;font-weight:600;color:var(--mute);font-size:11.5px;padding:6px;border-bottom:1px solid var(--line);cursor:pointer;user-select:none;white-space:nowrap;position:sticky;top:0;background:var(--panel)}
th:hover{color:var(--ink)}
td{padding:5px 6px;border-bottom:1px solid var(--line);vertical-align:top}
td.s{font-family:var(--mono);max-width:0;width:55%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
td.n{white-space:nowrap;font-variant-numeric:tabular-nums}
tr.row{cursor:pointer}tr.row:hover td{background:var(--hover)}
tr.err td.s{color:var(--err)}
.tbl{max-height:540px;overflow:auto}
.modal{position:fixed;inset:0;background:rgba(0,0,0,.38);display:none;align-items:center;justify-content:center;z-index:40;padding:16px}
.modal.on{display:flex}
.modal .box{background:var(--bg);border-radius:14px;max-width:920px;width:100%;max-height:88vh;overflow:auto;padding:16px;box-shadow:0 10px 40px rgba(0,0,0,.3)}
.mnav{display:flex;gap:6px;margin-bottom:10px;align-items:center;flex-wrap:wrap}
.mnav .sp{flex:1}
.det{display:flex;flex-direction:column;gap:8px}
.det .hd{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.det .lab{display:flex;justify-content:space-between;align-items:center;font-size:11px;letter-spacing:.05em;text-transform:uppercase;color:var(--mute)}
.det .lab button{font-size:11px;padding:1px 8px;text-transform:none;letter-spacing:0}
.det pre{max-height:36vh}
/* ---------------- replay */
.stage{flex:1;display:grid;grid-template-columns:minmax(280px,34%) 1fr;min-height:0}
#chat{border-right:1px solid var(--line);overflow:auto;padding:14px;display:flex;flex-direction:column;gap:8px;background:var(--panel)}
.rqhead{font-size:11.5px;color:var(--mute);display:flex;justify-content:space-between;gap:8px}
.msg{max-width:92%;padding:8px 12px;border-radius:14px;white-space:pre-wrap;word-break:break-word;font-size:13px;animation:pop .2s ease}
.msg.you{align-self:flex-end;background:var(--ink);color:var(--bg);border-bottom-right-radius:4px}
.msg.claude{align-self:flex-start;background:var(--hover);border-bottom-left-radius:4px}
.msg.ev{align-self:center;font-size:11.5px;color:var(--mute);background:transparent;border:1px dashed var(--line)}
.msg .w{font-size:10.5px;opacity:.6;display:block;margin-bottom:2px;text-transform:uppercase;letter-spacing:.05em}
.acts{align-self:flex-start;display:flex;flex-wrap:wrap;gap:3px;padding:2px 4px}
.acts i{width:10px;height:10px;border-radius:3px;cursor:pointer}
.acts i.cur{outline:2px solid var(--ink);outline-offset:1px}
@keyframes pop{from{transform:translateY(6px)}to{transform:none}}
#focus{overflow:auto;padding:20px 24px;display:flex;flex-direction:column;gap:14px}
.step{font-size:12px;color:var(--mute);display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.fcard{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:18px 20px;animation:pop .2s ease;display:flex;flex-direction:column;gap:10px}
.fcard .tool{display:flex;gap:10px;align-items:center;font-size:20px;font-weight:650;flex-wrap:wrap}
.fcard .tool .dot{width:14px;height:14px}
.fcard .what{font-size:15px;white-space:pre-wrap;word-break:break-word}
.fcard .meta2{display:flex;gap:14px;color:var(--mute);font-size:12.5px;flex-wrap:wrap}
.fcard pre{max-height:32vh}
.fcard h4{margin:2px 0 -4px;font-size:11px;letter-spacing:.05em;text-transform:uppercase;color:var(--mute)}
.upnext{font-size:12.5px;color:var(--mute)}
.upnext div{padding:3px 0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;opacity:.75;cursor:pointer}
.upnext div:hover{opacity:1;color:var(--ink)}
.ctrl{border-top:1px solid var(--line);padding:10px 16px;display:flex;flex-direction:column;gap:8px;background:var(--bg)}
.row1{display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.row1 .t{font-variant-numeric:tabular-nums;color:var(--mute);font-size:12.5px;min-width:120px;margin-left:6px}
.row1 .sp{flex:1}
.row1 label,.row1 .lbl{font-size:12.5px;color:var(--mute)}
#play{min-width:88px;font-weight:600}
#scrub{position:relative;height:40px;background:var(--panel);border:1px solid var(--line);border-radius:8px;cursor:pointer;overflow:hidden}
#scrub canvas{position:absolute;inset:0;width:100%;height:100%}
#scrub .done{position:absolute;top:0;bottom:0;left:0;background:var(--accent);opacity:.09;pointer-events:none}
#scrub .head{position:absolute;top:0;bottom:0;width:2px;background:var(--accent);pointer-events:none}
.keys{font-size:11.5px;color:var(--mute);display:flex;gap:10px;flex-wrap:wrap}
.gen{color:var(--faint);font-size:11.5px;margin-top:18px}
@media (max-width:760px){.stage{grid-template-columns:1fr;grid-template-rows:38% 62%}#chat{border-right:0;border-bottom:1px solid var(--line)}#focus{padding:14px}.keys{display:none}}
</style></head><body>
<header>
  <h1 id="title"></h1>
  <div class="meta" id="meta"></div>
  <div class="tabs"><button class="tab on" data-v="ov">Overview</button><button class="tab" data-v="rp">Replay</button></div>
</header>

<section class="view on" id="ov"><div class="ovw">
  <div class="kpis" id="kpis"></div>
  <div class="filters" id="filters"></div>
  <div class="grid">
    <div class="card c8"><h3><span>Activity over time</span><span class="x" id="bucketlab"></span></h3><div class="hist" id="hist"></div><div class="haxis" id="haxis"></div></div>
    <div class="card c4"><h3>Actions by type</h3><div id="bycat"></div></div>
    <div class="card c4"><h3>Time spent by type</h3><div id="bytime"></div></div>
    <div class="card c4"><h3>Most used tools</h3><div id="bytool"></div></div>
    <div class="card c4"><h3>Most touched files</h3><div id="byfile"></div></div>
    <div class="card c6"><h3>Slowest actions</h3><div id="slow"></div></div>
    <div class="card c6"><h3><span>Requests by effort</span><span class="x">click to filter, ▶ to replay</span></h3><div id="byreq"></div></div>
    <div class="card c12"><h3><span id="tcount">Actions</span><input type="search" id="q" placeholder="Search commands, files, output…"></h3><div class="tbl"><table id="tbl"></table></div></div>
  </div>
  <div class="gen" id="gen"></div>
</div></section>

<section class="view" id="rp">
  <div class="stage"><div id="chat"></div><div id="focus"></div></div>
  <div class="ctrl">
    <div class="row1">
      <button id="bFirst" title="Start (Home)">⏮</button>
      <button id="bPrevR" title="Previous request ([)">⏪</button>
      <button id="bPrev" title="Previous step (←)">◀</button>
      <button id="play" title="Play / pause (Space)">▶ Play</button>
      <button id="bNext" title="Next step (→)">▶</button>
      <button id="bNextR" title="Next request (])">⏩</button>
      <span class="t" id="pos"></span>
      <span class="sp"></span>
      <label><input type="checkbox" id="skipApp" checked> skip bookkeeping</label>
      <label><input type="checkbox" id="onlyFail"> failures only</label>
      <span class="lbl">Speed</span>
      <button class="spd on" data-s="1">1×</button><button class="spd" data-s="3">3×</button><button class="spd" data-s="10">10×</button>
    </div>
    <div id="scrub"><canvas></canvas><div class="done"></div><div class="head"></div></div>
    <div class="keys"><span><kbd>Space</kbd> play/pause</span><span><kbd>←</kbd><kbd>→</kbd> step</span><span><kbd>[</kbd><kbd>]</kbd> request</span><span><kbd>Home</kbd><kbd>End</kbd> start/end</span><span><kbd>O</kbd> overview</span></div>
  </div>
</section>

<div class="modal" id="modal"><div class="box" id="mbox"></div></div>
<div class="tip" id="tip"></div>
<script id="data" type="application/json">__DATA__</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent);
const CATS = {shell:'Shell commands',read:'Read & search',edit:'Edit & write',blender:'Blender',browser:'Browser',
  agent:'Subagents',web:'Web',connector:'Connectors',app:'App bookkeeping',other:'Other'};
const css = n => getComputedStyle(document.documentElement).getPropertyValue('--'+n).trim();
const $ = (t, cls, txt) => { const e = document.createElement(t); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; };
const fmtT = s => s ? new Date(s*1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false}) : '';
const fmtDay = s => s ? new Date(s*1000).toLocaleDateString([], {month:'short',day:'numeric'}) : '';
const fmtD = s => s == null ? '–' : s < 1 ? '<1s' : s < 60 ? Math.round(s)+'s' : s < 3600 ? Math.floor(s/60)+'m '+String(Math.round(s%60)).padStart(2,'0')+'s' : Math.floor(s/3600)+'h '+Math.round(s%3600/60)+'m';
const one = (s, n=90) => { s = (s||'').trim().split('\n')[0]; return s.length > n ? s.slice(0, n-1)+'…' : s; };
const esc = s => String(s==null?'':s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const COL = {}; Object.keys(CATS).concat(['err','accent','ink','mute','line']).forEach(k => COL[k] = css(k));
const tip = document.getElementById('tip');
function showTip(h, x, y) { tip.innerHTML = h; tip.style.display = 'block'; const r = tip.getBoundingClientRect();
  tip.style.left = Math.min(x + 14, innerWidth - r.width - 8) + 'px'; tip.style.top = Math.max(8, Math.min(y + 14, innerHeight - r.height - 8)) + 'px'; }
const hideTip = () => tip.style.display = 'none';

// ================= data
const TURNS = D.turns.map((t, i) => Object.assign(t, {i}));
const CALLS = [];
let reqNo = 0;
TURNS.forEach(t => {
  if (t.kind === 'human') t.no = ++reqNo;
  t.items.forEach(it => {
    if (it.kind !== 'call') return;
    it.turn = t.i; it.dur = it.end && it.t ? it.end - it.t : null; CALLS.push(it);
    (it.children||[]).forEach(c => { c.turn = t.i; c.parent = it; c.dur = c.end && c.t ? c.end - c.t : null; CALLS.push(c); });
  });
  t.dur = (t.end||t.t) - t.t;
});
CALLS.forEach((c, i) => c.gi = i);
const NREQ = reqNo;
const turnName = t => t.kind === 'human' ? `Request ${t.no}` : t.kind === 'compact' ? 'Context summarized' : t.kind === 'start' ? 'Session start' : 'Event';

// ================= header
const h1 = document.getElementById('title'); h1.append(D.title || D.sid);
if (D.redacted) h1.append($('span', 'pill', 'redacted'));
const NFAIL = CALLS.filter(c => c.error).length;
document.getElementById('meta').textContent = (D.start ? `${new Date(D.start*1000).toLocaleString()} → ${new Date(D.end*1000).toLocaleString()} · ` : '') +
  `${NREQ} requests · ${CALLS.length.toLocaleString()} actions · ${NFAIL} failed`;
document.getElementById('gen').textContent = `Made with ${D.tool}` + (D.versions.length ? ` · Claude Code ${D.versions.join(', ')}` : '') + (D.models.length ? ` · ${D.models.join(', ')}` : '');

// ================= tabs + routing
let VIEW = 'ov';
function show(v) {
  VIEW = v; document.querySelectorAll('.tab').forEach(b => b.classList.toggle('on', b.dataset.v === v));
  document.querySelectorAll('.view').forEach(s => s.classList.toggle('on', s.id === v));
  if (v === 'rp') { drawScrub(); renderReplay(); } else { toggle(false); setHash(); }
}
document.querySelectorAll('.tab').forEach(b => b.onclick = () => show(b.dataset.v));
function setHash() { history.replaceState(null, '', VIEW === 'rp' && STEPS[pos] ? '#' + stepKey(STEPS[pos]) : '#overview'); }

// ================= detail block (modal)
function detail(c) {
  const w = $('div', 'det');
  const hd = $('div', 'hd'); const d = $('span','dot'); d.style.background = COL[c.cat];
  hd.append(d, $('b', null, c.label), $('span','mute', `${fmtDay(c.t)} ${fmtT(c.t)} · took ${fmtD(c.dur)}`));
  if (c.error) hd.append($('span','badge-err','failed'));
  w.append(hd, $('div', null, c.sum || ''));
  const t = TURNS[c.turn]; w.append($('div', 'mute', `${turnName(t)}: ${one(t.prompt, 120)}` + (c.parent ? ` · inside subagent "${one(c.parent.sum, 40)}"` : '')));
  [['Input', c.input], [c.error ? 'Output (error)' : 'Output', c.output == null ? '(no result recorded)' : c.output || '(empty)']].forEach(([lab, txt]) => {
    const h = $('div', 'lab'); const cp = $('button', null, 'Copy');
    cp.onclick = e => { e.stopPropagation(); if (navigator.clipboard) navigator.clipboard.writeText(txt||''); cp.textContent = 'Copied'; setTimeout(() => cp.textContent = 'Copy', 1200); };
    h.append(lab, cp); w.append(h, $('pre', null, txt || ''));
  });
  return w;
}
let mlist = [], mc = null;
function openModal(c, arr) { mlist = arr; mc = c; document.getElementById('modal').classList.add('on'); drawModal(); }
function drawModal() {
  const B = document.getElementById('mbox'); B.innerHTML = '';
  const nav = $('div', 'mnav'); const i = mlist.indexOf(mc);
  const p = $('button', null, '← Prev'), n = $('button', null, 'Next →'), r = $('button', null, '▶ Show in replay'), x = $('button', null, '✕');
  p.disabled = i <= 0; n.disabled = i < 0 || i >= mlist.length - 1;
  p.onclick = () => { mc = mlist[i-1]; drawModal(); }; n.onclick = () => { mc = mlist[i+1]; drawModal(); };
  r.onclick = () => { closeModal(); replayCall(mc); }; x.onclick = closeModal;
  nav.append(p, n, $('span', 'mute', i >= 0 ? `${i+1} of ${mlist.length}` : ''), $('span', 'sp'), r, x);
  B.append(nav, detail(mc));
}
function closeModal() { document.getElementById('modal').classList.remove('on'); }
const modalOn = () => document.getElementById('modal').classList.contains('on');
document.getElementById('modal').onclick = e => { if (e.target.id === 'modal') closeModal(); };

// ================= overview (dashboard)
const F = {cat:null, tool:null, file:null, bucket:null, req:null, err:false, q:''};
const FL = {cat:'Type', tool:'Tool', file:'File', bucket:'Time', req:'Request', err:'Failures only'};
let sort = {k:'t', d:1}, list = [];
const BUCKETS = [[900,'15 min'],[3600,'hour'],[3*3600,'3 hours'],[6*3600,'6 hours'],[86400,'day'],[7*86400,'week']];
const span = Math.max(1, (D.end||0) - (D.start||0));
const [BK, BKL] = BUCKETS.find(([s]) => span / s <= 72) || BUCKETS[BUCKETS.length-1];
const tz = new Date().getTimezoneOffset() * 60;
const bucketOf = t => Math.floor((t - tz) / BK) * BK + tz;
const bucketLabel = b => BK >= 86400 ? fmtDay(b) : `${fmtDay(b)} ${new Date(b*1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',hour12:false})}`;
const fileOf = c => ['Read','Edit','Write','MultiEdit','NotebookEdit'].includes(c.name) ? c.sum : null;
const pass = (c, skip) => (skip==='cat' || !F.cat || c.cat === F.cat) && (skip==='tool' || !F.tool || c.label === F.tool) &&
  (skip==='file' || !F.file || fileOf(c) === F.file) && (skip==='bucket' || F.bucket == null || bucketOf(c.t) === F.bucket) &&
  (skip==='req' || F.req == null || c.turn === F.req) && (!F.err || c.error) &&
  (!F.q || (c._hay || (c._hay = (c.sum+' '+c.label+' '+(c.input||'')+' '+(c.output||'')).toLowerCase())).includes(F.q));
const setF = (k, v) => { F[k] = F[k] === v ? (k==='err' ? false : null) : v; renderOverview(); };
function group(arr, kf, vf) { const m = new Map(); arr.forEach(c => { const k = kf(c); if (k == null) return; m.set(k, (m.get(k)||0) + (vf ? vf(c) : 1)); }); return [...m].map(([k,v]) => ({k, v})).sort((a,b) => b.v - a.v); }
function hbars(el, rows, onClick, fmt, color, isOn, extra) {
  el.innerHTML = ''; const max = Math.max(1e-9, ...rows.map(r => r.v));
  rows.forEach(r => {
    const h = $('div', 'hb' + (isOn && isOn(r) ? ' on' : '')); const k = $('div', 'k');
    if (color) { const d = $('span','dot'); d.style.background = color(r); k.append(d); }
    if (extra) k.append(extra(r));
    k.append($('span', null, r.label || r.k)); h.title = r.label || r.k;
    const bw = $('div'); const b = $('div', 'bar'); b.style.width = (100 * r.v / max) + '%'; b.style.background = color ? color(r) : COL.accent; bw.append(b);
    h.append(k, bw, $('div', 'v', fmt ? fmt(r.v) : r.v));
    h.onclick = () => onClick(r); el.append(h);
  });
  if (!rows.length) el.append($('div', 'mute', 'Nothing here with these filters.'));
}
function renderOverview() {
  const all = CALLS.filter(c => pass(c));
  const K = document.getElementById('kpis'); K.innerHTML = '';
  const reqs = new Set(all.map(c => c.turn).filter(i => TURNS[i].kind === 'human')).size;
  const tool = all.reduce((a,c) => a + (c.dur||0), 0), fails = all.filter(c => c.error).length;
  const tok = TURNS.reduce((a,t) => a + (t.out_tokens||0), 0);
  [[reqs, 'requests'], [all.length.toLocaleString(), 'actions'], [fmtD(tool), 'tool run time'], [fmtD(span), 'session span'],
   [fails, F.err ? 'failed · showing only these' : 'failed · click to show', () => setF('err', true)],
   [D.cost ? '$' + D.cost.toFixed(2) : tok.toLocaleString(), D.cost ? 'API-price estimate' : 'tokens written']].forEach(([v, l, fn]) => {
    const k = $('div', 'kpi' + (fn ? ' click' : '')); const vv = $('div', 'v', v); if (fn && fails) vv.style.color = COL.err;
    k.append(vv, $('div', 'l', l)); if (fn) k.onclick = fn; K.append(k);
  });
  const FE = document.getElementById('filters'); FE.innerHTML = '';
  Object.keys(FL).forEach(k => { if (F[k] == null || F[k] === false) return;
    let v = F[k]; if (k==='cat') v = CATS[v]; if (k==='bucket') v = bucketLabel(v); if (k==='req') v = one(TURNS[v].prompt, 40); if (k==='err') v = 'yes';
    const c = $('span', 'fchip', `${FL[k]}: ${v}`); const x = $('button', null, '✕'); x.title = 'Remove filter';
    x.onclick = () => { F[k] = k==='err' ? false : null; renderOverview(); }; c.append(x); FE.append(c); });
  if (FE.children.length) {
    const cl = $('button', null, 'Clear all'); cl.onclick = () => { Object.assign(F, {cat:null,tool:null,file:null,bucket:null,req:null,err:false}); renderOverview(); }; FE.append(cl);
    if (all.length) { const rp = $('button', null, `▶ Replay these ${all.length.toLocaleString()} actions`); rp.onclick = () => replayList(all); FE.append(rp); }
  } else FE.append($('span', 'mute', 'Tip: click any bar, tool, file or request to filter the whole page. Click a table row for details.'));
  // histogram
  document.getElementById('bucketlab').textContent = `one bar per ${BKL} · click to filter`;
  const H = document.getElementById('hist'); H.innerHTML = '';
  const b0 = bucketOf(D.start), b1 = bucketOf(D.end), by = new Map();
  for (let b = b0; b <= b1; b += BK) by.set(b, {});
  CALLS.forEach(c => { if (!pass(c, 'bucket')) return; const o = by.get(bucketOf(c.t)); if (o) o[c.cat] = (o[c.cat]||0) + 1; });
  const tot = o => { let n = 0; for (const k in o) n += o[k]; return n; };
  const mx = Math.max(1, ...[...by.values()].map(tot));
  by.forEach((o, b) => { const n = tot(o);
    const col = $('div', F.bucket != null && F.bucket !== b ? 'dim' : ''); col.style.height = (100 * n / mx) + '%';
    Object.entries(o).sort((a,b) => b[1]-a[1]).forEach(([k,v]) => { const i = $('i'); i.style.cssText = `flex:${v};background:${COL[k]}`; col.append(i); });
    col.onmousemove = e => showTip(`<b>${esc(bucketLabel(b))}</b><br>${n} actions`, e.clientX, e.clientY);
    col.onmouseleave = hideTip; col.onclick = () => n && setF('bucket', b); H.append(col); });
  document.getElementById('haxis').innerHTML = `<span>${esc(bucketLabel(b0))}</span><span>${esc(bucketLabel(b1))}</span>`;
  const catRows = arr => arr.map(r => Object.assign(r, {label: CATS[r.k]}));
  const pc = CALLS.filter(c => pass(c, 'cat'));
  hbars(document.getElementById('bycat'), catRows(group(pc, c => c.cat)), r => setF('cat', r.k), null, r => COL[r.k], r => F.cat === r.k);
  hbars(document.getElementById('bytime'), catRows(group(pc, c => c.cat, c => c.dur||0)), r => setF('cat', r.k), fmtD, r => COL[r.k], r => F.cat === r.k);
  const tcat = {}; CALLS.forEach(c => tcat[c.label] = c.cat);
  hbars(document.getElementById('bytool'), group(CALLS.filter(c => pass(c,'tool')), c => c.label).slice(0, 8), r => setF('tool', r.k), null, r => COL[tcat[r.k]], r => F.tool === r.k);
  hbars(document.getElementById('byfile'), group(CALLS.filter(c => pass(c,'file')), fileOf).slice(0, 8), r => setF('file', r.k), v => v + '×', null, r => F.file === r.k);
  const slow = all.filter(c => c.dur).sort((a,b) => b.dur - a.dur).slice(0, 8);
  hbars(document.getElementById('slow'), slow.map(c => ({k: c.gi, v: c.dur, label: c.label + ' · ' + one(c.sum, 60), c})), r => openModal(r.c, slow), fmtD, r => COL[r.c.cat]);
  const rq = group(CALLS.filter(c => pass(c,'req')), c => c.turn).slice(0, 8).map(r => Object.assign(r, {label: `${TURNS[r.k].no ? TURNS[r.k].no + '. ' : ''}${one(TURNS[r.k].prompt, 70)}`}));
  hbars(document.getElementById('byreq'), rq, r => setF('req', r.k), v => v + ' acts', null, r => F.req === r.k, r => {
    const b = $('button', null, '▶'); b.title = 'Replay this request'; b.style.cssText = 'padding:0 6px;font-size:11px;flex:none';
    b.onclick = e => { e.stopPropagation(); replayTurn(r.k); }; return b; });
  // table
  const key = {t: c => c.t, label: c => c.label, sum: c => c.sum, dur: c => c.dur || 0}[sort.k];
  list = all.slice().sort((a,b) => { const va = key(a), vb = key(b); return (va > vb ? 1 : va < vb ? -1 : 0) * sort.d; });
  document.getElementById('tcount').textContent = `Actions (${list.length.toLocaleString()})`;
  const T = document.getElementById('tbl'); T.innerHTML = '';
  const hr = $('tr'); [['t','Time'],['label','Tool'],['sum','What'],['dur','Duration']].forEach(([k,l]) => {
    const th = $('th', null, l + (sort.k===k ? (sort.d>0 ? ' ▲' : ' ▼') : '')); th.onclick = () => { sort = {k, d: sort.k===k ? -sort.d : (k==='dur' ? -1 : 1)}; renderOverview(); }; hr.append(th); });
  T.append(hr);
  const LIM = 500;
  list.slice(0, LIM).forEach(c => { const tr = $('tr', 'row' + (c.error ? ' err' : ''));
    const tk = $('td', 'n'); const d = $('span','dot'); d.style.background = COL[c.cat]; tk.append(d, ' ', c.label);
    tr.append($('td', 'n', fmtDay(c.t) + ' ' + fmtT(c.t)), tk, $('td', 's', c.sum || '—'), $('td', 'n', fmtD(c.dur)));
    tr.title = c.sum; tr.onclick = () => openModal(c, list); T.append(tr); });
  if (list.length > LIM) { const tr = $('tr'); const td = $('td', 'mute', `Showing ${LIM} of ${list.length.toLocaleString()}. Add a filter or search to narrow it down.`); td.colSpan = 4; tr.append(td); T.append(tr); }
}
let qT; document.getElementById('q').oninput = e => { clearTimeout(qT); qT = setTimeout(() => { F.q = e.target.value.trim().toLowerCase(); renderOverview(); }, 150); };

// ================= replay
let STEPS = [], pos = 0, playing = false, speed = 1, timer = null, segs = [], total = 1, ONLY = null;
const stepKey = s => s.type === 'call' ? 'a' + s.it.gi : s.type === 'req' ? 'r' + s.turn.i : 's' + s.turn.i + '-' + s.idx;
function buildSteps() {
  const skip = document.getElementById('skipApp').checked, fails = document.getElementById('onlyFail').checked;
  const keep = c => !(skip && c.cat === 'app') && (!fails || c.error) && (!ONLY || ONLY.has(c));
  STEPS = [];
  TURNS.forEach(t => {
    const sub = [];
    t.items.forEach((it, idx) => {
      if (it.kind === 'say') { if (!fails && !ONLY) sub.push({type: 'say', t: it.t, turn: t, it, idx}); return; }
      if (keep(it)) sub.push({type: 'call', t: it.t, turn: t, it});
      (it.children||[]).forEach(k => { if (keep(k)) sub.push({type: 'call', t: k.t, turn: t, it: k}); });
    });
    if (sub.length || (!fails && !ONLY)) STEPS.push({type: 'req', t: t.t, turn: t}, ...sub);
  });
  if (!STEPS.length) STEPS.push({type: 'req', t: TURNS[0] && TURNS[0].t, turn: TURNS[0] || {prompt: '(empty)', items: [], i: 0}});
  const GAP = 600; segs = []; let acc = 0, prev = null;
  STEPS.forEach(s => { const p = s.t || prev || D.start; if (prev != null) acc += Math.min(Math.max(0, p - prev), GAP) + 1; segs.push(acc); prev = p; });
  total = acc || 1;
}
function drawScrub() {
  const S = document.getElementById('scrub'), cv = S.querySelector('canvas'), dpr = devicePixelRatio || 1;
  const W = S.clientWidth, H = S.clientHeight; if (!W) return;
  cv.width = W * dpr; cv.height = H * dpr; const g = cv.getContext('2d'); g.scale(dpr, dpr); g.clearRect(0, 0, W, H);
  STEPS.forEach((s, i) => { const x = Math.round(segs[i] / total * (W - 2)) + 0.5;
    if (s.type === 'req' && s.turn.kind === 'human') { g.globalAlpha = .35; g.fillStyle = COL.ink; g.fillRect(x, 0, 1, H); g.globalAlpha = 1; }
    else if (s.type === 'call') { const h = s.it.dur ? Math.min(H - 10, 6 + Math.log10(1 + s.it.dur) * 9) : 5; g.fillStyle = s.it.error ? COL.err : COL[s.it.cat]; g.fillRect(x, H - 4 - h, 2, h); } });
  updScrub();
}
function updScrub() { const S = document.getElementById('scrub'), x = (segs[pos] || 0) / total * 100; S.querySelector('.done').style.width = x + '%'; S.querySelector('.head').style.left = `calc(${x}% - 1px)`; }
function stepAt(clientX) { const S = document.getElementById('scrub'), f = (clientX - S.getBoundingClientRect().left) / S.clientWidth * total;
  let lo = 0, hi = segs.length - 1; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (segs[m] <= f) lo = m; else hi = m - 1; } return lo; }

function renderReplay() {
  if (VIEW !== 'rp') return;
  const s = STEPS[pos], t = s.turn;
  // chat: the current request, from its start up to this step
  const C = document.getElementById('chat'); C.innerHTML = '';
  let start = pos; while (start > 0 && STEPS[start].type !== 'req') start--;
  const hd = $('div', 'rqhead'); hd.append($('span', null, ONLY ? 'Replaying a filtered selection' : `${turnName(t)}${t.no ? ' of ' + NREQ : ''}`), $('span', null, fmtDay(t.t) + ' ' + fmtT(t.t)));
  C.append(hd);
  let acts = null;
  for (let i = start; i <= pos; i++) {
    const x = STEPS[i];
    if (x.type === 'req') { acts = null; const human = x.turn.kind === 'human';
      const m = $('div', 'msg ' + (human ? 'you' : 'ev')); if (human) m.append($('span', 'w', 'You'));
      m.append(human ? x.turn.prompt.slice(0, 1500) : one(x.turn.prompt, 120)); C.append(m); }
    else if (x.type === 'say') { acts = null; const m = $('div', 'msg claude'); m.append($('span', 'w', 'Claude · ' + fmtT(x.t)), x.it.text.slice(0, 1200)); C.append(m); }
    else { if (!acts) { acts = $('div', 'acts'); C.append(acts); }
      const b = $('i', i === pos ? 'cur' : ''); b.style.background = x.it.error ? COL.err : COL[x.it.cat]; b.title = x.it.label + ': ' + one(x.it.sum, 60);
      const j = i; b.onclick = () => go(j); acts.append(b); }
  }
  C.scrollTop = C.scrollHeight;
  // focus card
  const Fo = document.getElementById('focus'); Fo.innerHTML = '';
  const st = $('div', 'step'); st.append($('span', null, `Step ${pos+1} of ${STEPS.length.toLocaleString()}`), $('span', null, '·'), $('span', null, `${turnName(t)}: ${one(t.prompt, 70)}`));
  if (ONLY) { const x = $('button', null, '✕ Show the whole session'); x.style.cssText = 'font-size:11.5px;padding:1px 8px'; x.onclick = () => { const cur = STEPS[pos]; ONLY = null; buildSteps(); drawScrub(); jumpTo(cur); }; st.append(x); }
  Fo.append(st);
  const card = $('div', 'fcard');
  if (s.type === 'call') {
    const c = s.it, tl = $('div', 'tool'), d = $('span', 'dot'); d.style.background = COL[c.cat];
    tl.append(d, c.label); if (c.error) tl.append($('span', 'badge-err', 'failed'));
    const m2 = $('div', 'meta2'); [CATS[c.cat], fmtT(c.t), 'took ' + fmtD(c.dur)].forEach(x => m2.append($('span', null, x)));
    if (c.parent) m2.append($('span', null, 'inside subagent: ' + one(c.parent.sum, 50)));
    const inLab = $('h4', null, 'Input'), outLab = $('h4', null, c.error ? 'Output (error)' : 'Output');
    card.append(tl, $('div', 'what', c.sum || ''), m2, inLab, $('pre', null, c.input || ''), outLab, $('pre', null, c.output == null ? '(no result recorded)' : c.output || '(empty)'));
  } else if (s.type === 'say') {
    card.append($('div', 'tool', 'Claude says'), $('div', 'what', s.it.text));
  } else {
    const m2 = $('div', 'meta2'); [fmtDay(s.t) + ' ' + fmtT(s.t), `${t.n_calls} actions`, `took ${fmtD(t.dur)}`, `${(t.out_tokens||0).toLocaleString()} tokens written`].forEach(x => m2.append($('span', null, x)));
    card.append($('div', 'tool', t.kind === 'human' ? 'New request' : turnName(t)), $('div', 'what', t.prompt.slice(0, 3000)), m2);
  }
  Fo.append(card);
  const up = STEPS.slice(pos + 1, pos + 5);
  if (up.length) { const nx = $('div', 'upnext'); nx.append($('b', null, 'Up next'));
    up.forEach((u, k) => { const r = $('div', null, u.type === 'call' ? `${u.it.label} — ${one(u.it.sum, 90)}` : u.type === 'say' ? `Claude: ${one(u.it.text, 90)}` : `${turnName(u.turn)}: ${one(u.turn.prompt, 90)}`);
      r.onclick = () => go(pos + 1 + k); nx.append(r); });
    Fo.append(nx); }
  document.getElementById('pos').textContent = `${fmtDay(s.t)} ${fmtT(s.t)}`;
  updScrub(); setHash();
}
function go(i) { pos = Math.max(0, Math.min(STEPS.length - 1, i)); renderReplay(); }
function jumpTo(target) { // keep position near a step after rebuilding
  let i = STEPS.findIndex(s => s.type === target.type && stepKey(s) === stepKey(target));
  if (i < 0) i = Math.max(0, STEPS.findIndex(s => (s.t||0) >= (target.t||0)));
  go(i);
}
function tick() {
  if (!playing) return;
  if (pos >= STEPS.length - 1) { toggle(false); return; }
  go(pos + 1);
  const s = STEPS[pos];
  const ms = s.type === 'req' ? 2600 : s.type === 'say' ? 2000 : 700 + Math.min(1500, (s.it.dur||0) * 25);
  timer = setTimeout(tick, ms / speed);
}
function toggle(on) { playing = on == null ? !playing : on; document.getElementById('play').textContent = playing ? '❚❚ Pause' : '▶ Play'; clearTimeout(timer); if (playing) timer = setTimeout(tick, 300); }
function jumpReq(d) { let i = pos; do { i += d; } while (STEPS[i] && STEPS[i].type !== 'req'); go(STEPS[i] ? i : (d > 0 ? STEPS.length - 1 : 0)); }
function replayCall(c) { ONLY = null; document.getElementById('onlyFail').checked = document.getElementById('onlyFail').checked && c.error;
  if (c.cat === 'app') document.getElementById('skipApp').checked = false; buildSteps(); show('rp'); drawScrub();
  go(Math.max(0, STEPS.findIndex(s => s.type === 'call' && s.it === c))); }
function replayTurn(ti) { ONLY = null; buildSteps(); show('rp'); drawScrub(); go(Math.max(0, STEPS.findIndex(s => s.type === 'req' && s.turn.i === ti))); }
function replayList(arr) { ONLY = new Set(arr); document.getElementById('onlyFail').checked = false; if (arr.some(c => c.cat === 'app')) document.getElementById('skipApp').checked = false;
  buildSteps(); show('rp'); drawScrub(); go(0); }
document.getElementById('play').onclick = () => toggle();
document.getElementById('bNext').onclick = () => go(pos + 1);
document.getElementById('bPrev').onclick = () => go(pos - 1);
document.getElementById('bFirst').onclick = () => go(0);
document.getElementById('bNextR').onclick = () => jumpReq(1);
document.getElementById('bPrevR').onclick = () => jumpReq(-1);
document.querySelectorAll('.spd').forEach(b => b.onclick = () => { speed = +b.dataset.s; document.querySelectorAll('.spd').forEach(x => x.classList.toggle('on', x === b)); });
['skipApp', 'onlyFail'].forEach(id => document.getElementById(id).onchange = () => { const cur = STEPS[pos]; buildSteps(); drawScrub(); jumpTo(cur); });
const S = document.getElementById('scrub');
let dragging = false;
S.onmousedown = e => { dragging = true; go(stepAt(e.clientX)); };
addEventListener('mousemove', e => { if (dragging) go(stepAt(e.clientX)); });
addEventListener('mouseup', () => dragging = false);
S.addEventListener('mousemove', e => { const s = STEPS[stepAt(e.clientX)];
  showTip(s.type === 'call' ? `<b>${esc(s.it.label)}</b>${s.it.error ? ' · failed' : ''}<br>${esc(one(s.it.sum, 90))}` : s.type === 'say' ? 'Claude message' : `<b>${esc(turnName(s.turn))}</b><br>${esc(one(s.turn.prompt, 90))}`, e.clientX, e.clientY - 70); });
S.addEventListener('mouseleave', hideTip);
S.addEventListener('touchstart', e => { go(stepAt(e.touches[0].clientX)); }, {passive:true});
S.addEventListener('touchmove', e => { go(stepAt(e.touches[0].clientX)); }, {passive:true});
let rT; addEventListener('resize', () => { clearTimeout(rT); rT = setTimeout(() => VIEW === 'rp' && drawScrub(), 100); });

// ================= keyboard
addEventListener('keydown', e => {
  if (e.target.tagName === 'INPUT' && e.target.type === 'search') { if (e.key === 'Escape') e.target.blur(); return; }
  if (modalOn()) { const i = mlist.indexOf(mc);
    if (e.key === 'Escape') closeModal();
    else if (e.key === 'ArrowRight' && i < mlist.length - 1) { mc = mlist[i+1]; drawModal(); }
    else if (e.key === 'ArrowLeft' && i > 0) { mc = mlist[i-1]; drawModal(); }
    return; }
  if (VIEW === 'rp') {
    if (e.key === ' ') { e.preventDefault(); toggle(); }
    else if (e.key === 'ArrowRight') go(pos + 1); else if (e.key === 'ArrowLeft') go(pos - 1);
    else if (e.key === ']') jumpReq(1); else if (e.key === '[') jumpReq(-1);
    else if (e.key === 'Home') go(0); else if (e.key === 'End') go(STEPS.length - 1);
    else if (e.key === 'o' || e.key === 'O') show('ov');
  } else if (e.key === '/') { e.preventDefault(); document.getElementById('q').focus(); }
  else if (e.key === 'r' || e.key === 'R') show('rp');
});

// ================= start
buildSteps();
renderOverview();
(() => { const h = location.hash.slice(1);
  if (!h || h === 'overview') return;
  let i = STEPS.findIndex(s => stepKey(s) === h);
  if (i < 0 && h[0] === 'a') { const c = CALLS[+h.slice(1)]; if (c) { replayCall(c); return; } }
  show('rp'); drawScrub(); go(Math.max(0, i)); })();
</script></body></html>
"""

INDEX_MARK = "<!-- made by cc-timeline -->"
INDEX_TEMPLATE = r"""<!doctype html>
<!-- made by cc-timeline -->
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Session Timelines</title>
<style>
:root{--bg:#f6f5f2;--panel:#fff;--ink:#1d1d1b;--mute:#6b6a66;--line:#e4e2dc;--hover:#f0eee9}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#141413;--panel:#1d1d1b;--ink:#ecebe7;--mute:#9a9893;--line:#2e2d2a;--hover:#262522}}
:root[data-theme=dark]{--bg:#141413;--panel:#1d1d1b;--ink:#ecebe7;--mute:#9a9893;--line:#2e2d2a;--hover:#262522}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,sans-serif}
main{max-width:760px;margin:0 auto;padding:28px 16px}
h1{font-size:20px;margin:0 0 4px}.sub{color:var(--mute);margin:0 0 18px;font-size:13px;word-break:break-all}
.row{display:flex;flex-direction:column;gap:2px;padding:12px 16px;background:var(--panel);border:1px solid var(--line);border-radius:10px;margin-bottom:10px;text-decoration:none;color:inherit}
.row:hover{background:var(--hover)}
.t{font-weight:600}.m{color:var(--mute);font-size:13px}
</style></head><body><main><h1>Claude Code session timelines</h1><p class="sub">__PROJECT__</p>
__ROWS__
</main></body></html>
"""

if __name__ == "__main__":
    sys.exit(main())
