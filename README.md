# cc-timeline

See what Claude actually did in a Claude Code session.

**Overview:** totals, charts, and filters that apply to the whole page

![Overview tab: charts of the session's actions, with clicks that filter the page and open an action's details](docs/overview.gif)

**Replay:** play the session back step by step

![Replay tab: the conversation builds up on the left while each action plays as a card, with play, speed and a scrubber](docs/replay.gif)

<sub>The GIFs show a made-up demo session ("todo-app"), not a real one.</sub>

Claude Code saves every session as a log file. `cc-timeline` turns those logs into a single HTML page per session. The page shows every request you made, followed by each action Claude took: shell commands, file reads and edits, browser steps, web searches and subagents, each with its timing, full input and output.

It comes two ways, built from the same script:

- **`cc-timeline` command.** Runs anywhere with Python 3.8+. It needs no dependencies and no Claude.
- **`cc-timeline` plugin (skill).** Ask Claude "show me a timeline of this session" and it runs the script for you.

## What the page shows

Each page has two tabs.

**Overview**: the big picture.
- **Totals:** requests, actions, tool run time, session span, failures, and the cost estimate the log recorded.
- **Activity over time:** one bar per 15 min, hour, day or week, depending on the session's length. Each bar is colored by action type.
- **Breakdowns:** actions and time by type, most used tools, most touched files, slowest actions, and the requests that took the most work.
- **Cross-filtering:** click any bar, tool, file or request to filter the whole page. Active filters show as chips you can remove. "▶ Replay these" plays back just the filtered actions.
- **Actions table:** searchable and sortable by time, tool or duration. Click a row for the full input and output. Step through with ←/→, or jump to that moment in the replay.

**Replay**: play the session back like a video.
- **Layout:** the conversation for the current request builds up on the left while each action appears as a large card with its input and output. The next few steps are listed below the card.
- **Controls:** play or pause, choose 1×, 3× or 10× speed, step one action at a time, jump between requests, or drag the scrubber. On the scrubber each tick is one action: its color is the action type, its height is how long it took, and red means it failed.
- **Options:** "failures only" and "skip bookkeeping" (task lists, tool loading).
- **Subagents:** their actions are included and marked "inside subagent".
- **Links:** the address bar updates as you move, so a link opens the page at that exact action.

**Keys:** Space play/pause · ←/→ step · `[` `]` previous/next request · Home/End · `R` replay · `O` overview · `/` search.

The page is one self-contained HTML file with no network requests. It works in light and dark mode and on phones. It stays fast on large sessions: a 485 MB log with 12,500 actions builds in about 4 s and opens in under a second.

## Install

### Command line

```bash
pipx install git+https://github.com/sagorbrur/claude-timeline
```

You can also skip installing it. It is one file:

```bash
python3 plugin/skills/timeline/scripts/cc_timeline.py --help
```

### Claude Code plugin (skill)

```
/plugin marketplace add sagorbrur/claude-timeline
/plugin install cc-timeline@cc-timeline
```

Then ask Claude for a timeline in your own words, or run `/cc-timeline:timeline`.

If you installed an earlier version under the old name (`session-timeline@claude-session-timeline`), uninstall it and remove that marketplace first.

Or copy `plugin/skills/timeline/` into `~/.claude/skills/` (for all projects) or `<project>/.claude/skills/` (for one project).

## Use

Run these inside a folder where you have used Claude Code.

| Command | What it does |
|---|---|
| `cc-timeline` | list this project's sessions (id, date, size, title) |
| `cc-timeline --latest` | build the newest session |
| `cc-timeline 279727dc` | build one session by id prefix |
| `cc-timeline path/to/session.jsonl` | build from a log file directly |
| `cc-timeline --all` | build every session, plus an index page |
| `cc-timeline --list-projects` | list every project that has logs |
| `cc-timeline -p ~/code/other --latest` | use another project |
| `cc-timeline --latest --open` | also open the page in your browser |

### Which sessions it finds

Claude Code files each session under the folder it was **started in**. Its logs go to `~/.claude/projects/<that folder's path, with every non-letter/digit turned into "-">/`.

- **Without `-p`:** cc-timeline uses the sessions of the folder you run it in. If that folder has none, it tries the nearest parent folder that does. If none of them have sessions, it stops and says so; it does not guess another project.
- **With `-p <folder>`:** it uses that folder's sessions. You can pass your project folder, or the log folder under `~/.claude/projects/` directly.
- **A `.jsonl` path** works too, for any single session.

For example, if you started Claude Code in `~/code/my-app` but you're now in another folder:

```bash
cc-timeline --list-projects                 # find the folder
cc-timeline -p ~/code/my-app                # list its sessions
cc-timeline -p ~/code/my-app --latest       # build the newest one
cc-timeline -p ~/.claude/projects/-home-me-code-my-app --all   # same project, by log folder
```

If you run the script from this repo (`python3 plugin/skills/timeline/scripts/cc_timeline.py …`), you'll usually need `-p`, because this repo's folder is rarely where your sessions were started.

### Output

Pages go to `~/claude-timelines/<project>/` by default; change it with `-o DIR`. `--max-chars N` sets how much of each input and output is kept (default 2,500 characters). Images show as `[image]`.

With the skill installed, you can instead say "visualize what you did in this session", "make a redacted timeline of yesterday's session I can share", or "which commands failed in my last session?"

## Privacy and safety

### Your data stays on your computer

cc-timeline only reads your local Claude Code logs and writes HTML files. Nothing else happens to your data.

- **Logs are read only.** It reads the session logs in `~/.claude/projects/` and never changes, moves or deletes them.
- **Writes stay in the output folder.** By default that's `~/claude-timelines/<project>/`, or the folder you pass with `-o`. It writes one `<session-id>.html` per session, an `index.html` and a small `.cc-timeline.json` that tracks what it has built. It never overwrites an `index.html` it didn't make; in that case it writes `cc-timeline-index.html` instead.
- **No network.** Neither the script nor the pages it makes send data anywhere or load anything from the internet. Everything works offline.
- **Nothing is deleted.** The tool has no code that deletes files.
- **Runs no other programs**, except `git config --global` with `--redact` (to read your git name and email so they can be hidden) and your default browser with `--open`.

### Safe to install and run

- **Small and readable.** It's one Python file using only the standard library, with no dependencies to install. You can read all of it before running it.
- **Nothing runs in the background.** The plugin adds a skill and nothing else: no hooks, no background servers, nothing that runs automatically. Claude runs the script only when you ask for a timeline.
- **Pages are static and self-contained.** Text from your sessions is shown as plain text, so HTML or scripts that appear in a session can't run in the page.
- **Building a page and opening it is safe;** the only risk is in sharing it (see below).

### Sharing a timeline

A timeline contains everything in the session, including commands, file contents, page text and tool output. That can include API keys, passwords, emails and private data. **Don't share an unredacted page.**

```bash
cc-timeline --latest --redact --redact-term "Your Full Name" --redact-term "Client Co"
```

`--redact` hides, as far as it can:

- API keys and tokens (Anthropic, OpenAI, GitHub, GitLab, Slack, AWS, Google, Hugging Face, npm, Stripe), JWTs, Bearer tokens and private key blocks
- `password=`, `token:`, `api_key=`-style values, and passwords in URLs (`user:pass@host`)
- email addresses
- your home folder path and your system user name
- your git `user.name` and `user.email`

Anything else, such as your full name, a client's name or a project codename, needs `--redact-term`. Redaction works by pattern matching, so it will miss some things. **Read through the page before you share it.**

## How it works

Claude Code writes each session to `~/.claude/projects/<project-path-with-dashes>/<session-id>.jsonl`, and subagents to `<session-id>/subagents/agent-*.jsonl`. `CLAUDE_CONFIG_DIR` is respected. The script reads the file line by line, so memory stays low on large logs. It pairs each tool call with its result to get the duration and output, groups the calls under the request that triggered them, and embeds the result as JSON in the page.

**Compatibility:** the log format is internal to Claude Code and not a stable API. This was tested with Claude Code 2.1.x. Unknown entries and malformed lines are skipped. The Claude Code version each page was built from is printed at its bottom. If a newer version breaks something, please open an issue with that version.

## Development

```bash
python3 -m unittest discover -s tests
```

The CLI and the skill share one file, `plugin/skills/timeline/scripts/cc_timeline.py`; `pyproject.toml` installs it as the `cc-timeline` command.

The repo layout: `plugin/` is the Claude Code plugin (manifest, icon, skill and script), `.claude-plugin/marketplace.json` lists it, and `docs/`, `tests/` and `pyproject.toml` stay outside the plugin folder.

## License

MIT
