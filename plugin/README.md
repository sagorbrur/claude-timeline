# cc-timeline

A Claude Code plugin that shows what Claude did in a session. Ask Claude "show me a timeline of this session", or run `/cc-timeline:timeline`, and it builds one self-contained HTML page with two tabs:

- **Overview:** totals, activity over time, the most used tools and files, failures, and a searchable table of every action, with filters that apply to the whole page.
- **Replay:** plays the session back step by step, showing each request, each tool call with its input and output, and subagent actions.

## Install

```
/plugin marketplace add sagorbrur/claude-timeline
/plugin install cc-timeline@cc-timeline
```

## What it runs

The skill runs one bundled Python script, `skills/timeline/scripts/cc_timeline.py`. It uses only the Python standard library (3.8+).

- It **reads** your Claude Code session logs in `~/.claude/projects/` and never changes, moves or deletes them.
- It **writes** HTML pages to `~/claude-timelines/<project>/`, or to the folder you pass with `-o`.
- It makes **no network requests**, and the pages it makes load nothing from the internet.
- It runs no other programs, except `git config --global` with `--redact` (to hide your git name and email) and your browser with `--open`.
- The plugin adds no hooks, MCP servers or background processes.

Pages contain everything in the session. Use `--redact` before sharing one.

Full documentation, screenshots and the standalone command line tool: https://github.com/sagorbrur/claude-timeline

## License

MIT
