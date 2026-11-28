---
name: session-timeline
description: Build an HTML timeline of what Claude did in a Claude Code session — every request, tool call, shell command, file edit, browser step and subagent, with timing, inputs and outputs. Use when the user asks to see, visualize, review, audit or replay what Claude did in this or a past session, which commands ran, where time went, or what failed, or wants a shareable (redacted) record of a session.
---

# Session timeline

The bundled script `scripts/cc_timeline.py` (in this skill's folder) reads Claude Code's own session logs (`~/.claude/projects/<project>/*.jsonl`) and writes a self-contained HTML page per session, plus an `index.html`. It uses only the Python standard library and runs in seconds even on logs of several hundred MB, so run it; do not read or parse the logs yourself.

## Steps

1. **Pick the command.** If `cc-timeline` is on PATH, use it. Otherwise run `python3 <this skill's folder>/scripts/cc_timeline.py`. Both take the same arguments.
2. **Pick the session.**
   - "this session" / "what you just did" → `--latest` (the current session is the newest log).
   - A past session → run with no arguments first; it lists sessions (id prefix, date, size, title). Choose the one matching the user's words, then pass its id prefix.
   - "all sessions" → `--all`.
   - Another project → add `-p <that project's folder>`; `--list-projects` lists every project with logs.
3. **Redaction.** If the user will share the page with anyone, add `--redact` (hides likely API keys, tokens, passwords, emails, their user name and home path). Add `--redact-term "<text>"` for anything else they name, such as a client or project name. Tell them redaction is best effort and they should skim the page before sharing.
4. **Run it**, e.g. `cc-timeline --latest` or `python3 .../cc_timeline.py --latest --redact`. Run from the project folder, or pass `-p`. Output goes to `~/claude-timelines/<project>/` unless `-o <folder>` is given.
5. **Report** the page path and the one-line stats the script printed (requests, actions). Don't open a web browser unless the user asks for it. If they do, use `--open` or open the printed path in the tool they asked for.

## What the page shows

Two tabs:

- **Overview:** totals (requests, actions, tool time, failures, cost), activity over time, breakdowns by type, tool, file and request, slowest actions, and a searchable, sortable table of actions. Clicking any chart filters the whole page; "▶ Replay these" plays back just the filtered actions.
- **Replay:** plays the session back step by step. The chat builds up on the left while each action shows as a large card with its input and output. It has play/pause, speed control, a scrubber, and "failures only" and "skip bookkeeping" switches.

The address bar tracks the current action, so a link with `#a<number>` opens the page at that action. When telling the user about the page, mention the keys: Space play/pause, ←/→ step, `[` `]` previous/next request, `R`/`O` switch tabs, `/` search.

## Limits

- Inputs and outputs are cut to 2,500 characters each (`--max-chars N` to change). Images show as `[image]`.
- The page is a snapshot. Run it again to include newer activity.
- The log format is internal to Claude Code and can change. If a page looks empty or wrong on a newer Claude Code version, say so rather than guessing, and mention the version printed at the bottom of the page.
