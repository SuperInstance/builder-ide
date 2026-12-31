# BRIEF: core-doors: what the MCP server found missing in the core

You are on branch `core-doors` of builder-ide (a ProArt worktree of main). The new MCP server (`/home/proart/lm-wt/thor-world-repo`, `docs/design.md` there, especially §8.5) is a pure client of the core's HTTP doors, and building it found four things. Read `CLAUDE.md`, `docs/design/core-spec.md`, `core/store*`, `core/svc/`, and the auth/token code first.

1. **The store race (a real bug, fix it first).** Concurrent store-reading GETs collide on the core's single SQLite connection: `sqlite3.InterfaceError` in `core.store.count_events`, about 1 run in 3, when two GETs hit the threadpool in the same tick. Write a failing test that reproduces it (concurrent GETs through the real ASGI app), then fix it with per-thread connections, or a connection per request in WAL mode, or a lock. Pick by measured contention and say why. Keep the single writer.
2. **Agent identity.** Tokens carry an actor but not an agent, so the MCP server's name rides in tool results instead of the audit log. Add per-agent tokens (actor plus agent), so every ledger row records which agent acted for whom. A1 is permissive: record it, don't gate on it.
3. **A recipe read door.** `GET /v1/recipe/{version}` (and the diff between two versions), so agents can diff recipes without a filesystem on the Thor.
4. **Plan intentions from agents.** A `/v1/tasks` kind that lets an agent (a cloud tile author) propose an item for the night's plan slate. It is priced by the cost model like everything else.

Tests first for each. Make a local venv here to run the suite (`pip install -e .[dev]`, or whatever `pyproject.toml` defines). Commit small, well-messaged commits on this branch; do not push; don't edit the top README.md; keep package READMEs current. No system installs; no sub-agents. End with a short summary: commits, test counts, anything for Casey.
