# BRIEF: thor-admit: a Rust memory-admission daemon for the Thor (the first Rust component)

You are on branch `thor-admit` of builder-ide (a Thor worktree of main). Read `CLAUDE.md` and `docs/design/core-spec.md` (the scheduler's per-model load cap, admission before spend).

**Why, measured today.** At 13:22 the Thor hit a global OOM and rebooted. Several seats ran heavy GPU/model work at once (TRELLIS at 55–68 GB peak, FP4 GEMM sweeps, d1 llama-servers, motion training, Infinigen sweep workers) in 122 GB of **unified** memory with **no swap**. The OOM killer took the small services first (`oom_score_adj=200`: thor-index, gpu-queue), not the hogs. The stopgap is `flock ~/lm-wt/heavy.lock` plus "keep 25 GB free". Replace it with a real admission controller. It is not a leak problem; it is co-scheduling with no shared view of memory.

## Build (Rust, `tools/thor-admit/`, a cargo workspace member or standalone crate; `source ~/.cargo/env`)
- **A small resident daemon** (user-level; **do not install or enable a systemd unit**, just document one) with a client CLI:
  - `thor-admit run --peak 40G --label trellis -- <command>` blocks until admitted, runs the command, and releases on exit, including on crash. It uses kernel-held locks (flock/fd), so a dead client can never leak a lease.
  - `thor-admit status` shows the leases, the free memory and the queue.
- **Admission** reads `MemAvailable` from `/proc/meminfo` (and the GPU's view if the Tegra exposes one; investigate `tegrastats` and `/sys` nvmap counters). It admits only if `available − peak ≥ floor` (default floor 25 GB; all knobs are parameters with defaults) and orders the queue FIFO with priorities.
- **Watchdog:** it samples memory every 250 ms. If `available` falls below an emergency floor (default 8 GB), it SIGSTOPs, or as a last resort SIGTERMs, the **largest admitted** lease's process group, never the small services, and logs it. Measure that it reacts before the kernel OOM does.
- **Learned peaks:** it records each label's measured peak RSS (and the GPU's peak if visible), so a later `--peak auto` uses the p95 of the history. This is the cost model's memory column; write it in a form `core/night/cost` can read (JSON lines).
- **A Python shim** (`thor_admit.lease(peak, label)` as a context manager) for seats and the core.

## Prove it (box state beside every number)
- Unit tests, plus an integration test with synthetic memory hogs (a test binary that allocates N GB, on CPU only).
- The daemon serialises three 30 GB hogs safely.
- The watchdog stops a runaway hog before `MemAvailable` reaches 2 GB.
- Daemon overhead: CPU % and RSS (expect a few MB).

**Do not exhaust the real box while testing:** cap every test hog so total use stays under 60 GB, and take `flock ~/lm-wt/heavy.lock` around your heavy tests until your own daemon replaces it.

Write the crate README and `docs/design/thor-admit.md`. Commit small, well-messaged commits on this branch; do not push; don't edit the top README. No system installs (cargo deps from crates.io are fine; record licences); no sub-agents.

## TOOL: Groq for fast, cheap LLM calls inside your Python runs (Casey, 2026-10-31)
`gq.py` (Thor: `~/lm-tools/gq.py`; ProArt: `~/lm-ops/gq.py`) calls Groq. The key is read from `~/.config/last-mile/secrets.env`; never print it.
- Command line: `python3 gq.py -m 20b "instruction" < input`.
- From Python: `sys.path.insert(0, <dir>); from gq import ask; answer, usage = ask("120b", instruction, text)`; `usage` carries tokens, seconds and cost.
- Models:
  - `20b` (gpt-oss-20b): ~0.3 s, about $0.0001 a call; for bulk labelling, classification and summaries;
  - `120b` (gpt-oss-120b): stronger, still cheap; a cloud judge or teacher, or the "cloud improver" proposing harness edits;
  - `guard` (llama-prompt-guard-2-86m): an injection screen;
  - `qwen` (qwen3.8-27b).
- Groq also serves `whisper-large-v3(-turbo)` and Orpheus TTS (`canopylabs/orpheus-v1-english`).
- This is cloud, not the Thor, so it is consistent with B2. Log every call's cost beside your numbers, and keep a run under $2 unless the brief says otherwise.

## DOCUMENTATION RULE (Casey, 2026-10-31): explain mechanisms, never claim
In every README and doc you write, **never** use "breakthrough", "ah-ha", "game-changer" or similar labels, verdict lines included (rewrite e.g. "Verdict: BREAKTHROUGH" as a plain finding). Let engineers reach that understanding themselves. For each result, explain:
1. **the hardware fact** (e.g. sm_110 tensor cores take e2m1 with per-16 UE4M3 block scales);
2. **why the previous path could not use it** (e.g. it dequantised to BF16 first and never touched the FP4 units);
3. **what the new path does differently;**
4. **the measured numbers,** with the box state beside them;
5. **what it makes possible,** built up to the concrete applications in our products.

## PRESENCE SCHEDULER (Casey, 2026-10-31): "The Thor is always at full presence. Whether it seizes the moment is up to us. Like a human, the main thing it has finite is time."
Measured at 20:38: the GPU at idle power (VDD_GPU 3.1 W), 12 of 14 cores near 0 %, ~80 GB free, while the seats waited on cloud LLMs. The box was mostly waiting.

Extend thor-admit with a **presence queue**: a resident, low-priority queue of useful work that runs whenever live work leaves room, and is pre-empted at once by live leases (memory) and higher stream priority (GPU). Priority tiers:
1. **live:** nights, previews, first-mile requests;
2. **preparation:** pre-generating likely-needed assets, refreshing keyframes;
3. **practice:** retraining choosers, recalibrating confidence, FP4-aware training, replaying proposed changes against recorded inputs;
4. **study:** the Infinigen sweep, hardware experiment batches, parity and benchmark suites.

Jobs are registered as commands with a tier, an estimated peak and a resumability flag; pre-empted jobs resume.

Measure it with a **time ledger**: utilisation by tier per hour (GPU power and busy share from tegrastats; CPU per core), and the share of time idle without a reason. The target is near zero.

## CONTINUE (director, 2026-10-31 22:15): put the real workload under the daemon
Your round 7 is merged to main (9e02958). At 22:09 the box fell to **8 GB available**, which is what thor-admit exists to prevent. The load was three Infinigen sweep workers (w5, w7, w8; renders of 23 and 15 GB), Hunyuan3D-2 (18 GB, the coldshelf bake-off) and three llama-servers (two of them d1-2B, from different seats). The director stopped w7 and w8 by hand.
1. **Sweep under thor-admit.** Wrap each scene step in `~/src/infinigen-thor/thor/sweep-worker.sh` so it runs as a **study-tier** lease with a learned peak per (biome, task). Then w5/w7/w8 can all be registered and the daemon admits them only when there is room. Edit that script on a branch in `~/src/infinigen-thor` (commit, don't push), not in place.
2. **A drop-in for seats.** Write `thor-admit run --tier live --peak 20G -- <cmd>` usage into `~/lm-wt/MEMORY-RULE.md` as the replacement for the bare `flock heavy.lock`, keeping the flock fallback when the daemon is down. The director will point every brief at it.
3. **Shared model servers.** Two seats each started a d1-2B llama-server. Propose a registry, e.g. `thor-admit serve d1-2B` returning an existing port, so a model is loaded once per box. Build it only if it's small.
4. **Fix the integration tests** so they pass in parallel under load (7 of 14 failed at load 38; serial 14/14). Use unique sockets and ports per test, and tolerances for timing.
5. Measure for one hour with the sweep under the daemon: the ledger's tier split, the minimum MemAvailable, and any refusals.
Commit with full messages. Do not push.

- Read REVIEW-HY4.md (Hy4 adversarial review of the design, 22:45): fold its five failure modes into round 8 (memory pre-emption never by SIGSTOP; reserve max(p95, last, requested) and log lease.underreserved; track cudaMemGetInfo / pinned memory beside MemAvailable; and the rest).

## CONTINUE (director, 2026-10-31 23:00): now on zcode (mcode's quota ran out mid-round)
mcode stopped partway through round 8 (the CONTINUE of 22:15 above, plus REVIEW-HY4.md). Check `git log` and `git status` to see what it finished. It may have started a `thor-sweep-admit` branch in `~/src/infinigen-thor`. Then finish round 8: items 1–4 and the Hy4 fixes.
- **Hold item 5** (the one-hour measurement with the sweep under the daemon) until the director says the MIG quiet window is over (`~/lm-ops/QUIET-WINDOW.md`). Do not start new GPU work before then; the tests allocate nothing, so they are fine.
Commit with full messages. Do not push.

- **Director, 23:30:** the MIG quiet window is over (MIG reverted). Item 5, the one-hour measurement, may run now.

- PRESENCE-JOBS.md: DeepSeek library proposal for the first 12 presence jobs (ranked by value per GPU-hour). Register the cheapest 3 as examples in presence.json when you finish round 8, and report them in the ledger hour.

## CONTINUE (director, 2026-11-01 ~01:35): round 9
Round 8 is merged to main. These come from the director's watch overnight:
  (a) learn peaks only from runs that exit 0 and last more than a few seconds, or ratchet (never let one short run lower the reserve);
  (b) the one-hour measurement (item 5) with w7a leased: the daemon has run in tmux last-mile:admitd since 00:45;
  (c) a lease's reserve shown as 3.6M for an Infinigen coarse stage, from no-op runs: add a test for it.
  (d) REVIEW-HY4-GAPS.md: design-vs-implementation gaps against three-minds (a default presence.json, a by-label ledger, a flow.json signal for the autopilot window, a presence_cue op). Do the smallest ones; correct the design where the daemon should not own it.
  (e) serve dedupes by name only: three d1-2B servers ran as d1-2B, d1-2B-baseline and d1-2B-batch at 01:19. Key the registry on the model file (path + hash) plus a config tuple, and let the seat ask for a variant only when its flags really differ.

- **Live state:** the daemon has run in tmux `last-mile:admitd` since 00:45, from the binary copied to `~/lm-tools/thor-admit`. Seats now take leases (6 at 01:19). The director removed 25 bogus `infinigen.*` records (<5 s, <512 MiB) from `peaks.jsonl` at 00:50, but the running daemon may still hold them in memory. Restart it only when `status` shows no leases, or build in a reload (SIGHUP or a reload op) and use that.
- **Ship it:** after the tests pass, copy the new binary to `~/lm-tools/thor-admit` the same way (write a temp file, then mv), so running clients keep the old inode.
- Then **item 5, the one-hour measurement**, with the real load (9 seats plus the sweep): the ledger's tier split, the minimum MemAvailable, refusals and pre-emptions. Put it in the lab note.

Commit with full messages. Do not push.

## CONTINUE (director, 2026-11-01 ~04:30): round 10
Round 9 is merged to main (efef41f), and the daemon now runs your round-9 binary with `--gpu-floor 0` (tmux last-mile:admitd). These come from tonight's operation:
  (a) the GPU floor: on Tegra unified memory, tegrastats' lfb is a contiguous-block figure, not the GPU's headroom; the 2 GiB default blocked 21 requests for over an hour with ~100 GB free. The director now runs --gpu-floor 0. Make the default sane on this box (0, or a metric that means GPU headroom here), and let leases promising zero device memory skip it (design §11.8).
  (b) an auto-started daemon (spawned by a client at 04:15 after the director stopped the old one) hung in futex_wait_queue holding the socket lock, never bound the socket, and left a stale socket file; clients then got "connection refused" and could not start another. Reproduce it in a test and fix it (bind before taking the long-held lock, or time out startup).
  (c) clients queued at a daemon restart exit with an error: consider retrying the connect for queued requests (as the heartbeat already does).

- **Do not restart the live daemon** to test. Use per-test sockets and state dirs, as the suite does. If a fix needs the live daemon swapped, ship the binary (temp file + mv) and leave the swap to the director, with a note.
Commit with full messages. Do not push.
