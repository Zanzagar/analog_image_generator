# AGENTS.md — analog_image_generator (geologic analog research tooling; adoption matrix §1 "RESEARCH")

Standing rules every session (Claude, Codex, human) loads. The harness standard is
`~/projects/claude-harness` (https://github.com/Zanzagar/claude-harness): `docs/git-hygiene.md` is the
git standard, `docs/adr/0001-verification-precedence.md` the workflow precedence, `docs/adoption-matrix.md`
this project's row. Adopted here 2026-09-24; everything it points at is on harness `main` since 988476b (the gate
branch merged the same evening).
The Codex + Task Master guide that used to be this file is `docs/legacy/AGENTS-codex-taskmaster-2025.md`,
reference only: task-master is retired and pending tasks live in `tasks.md`.

## Project standard (harness adoption matrix §1)

- domain-modeling formalizes the home-grown rule↔code anchor pattern (`docs/GEOLOGIC_RULES.md` +
  `scripts/validate_geo_anchors.py`); a `CONTEXT.md` pointing at GEOLOGIC_RULES.md is the missing piece.
  Grill the PRD phase of a new environment (aeolian, estuarine) before generating tasks for it.
- `.cursor/`, `.codex/`, `.taskmaster/` and `docs/CODEX_RUNBOOK.md` are inert archive, not instructions.

## Workflow precedence (harness ADR 0001)

1. **Pocock's skills are the default workflow**: grilling before creative or scope-changing
   work, domain-modeling for `CONTEXT.md` and ADRs, tdd for code that must stay correct,
   verification-before-completion before any "done", handoff saved in-repo (`docs/handoffs/`). Invoked on
   judgment, except where a gate says otherwise.
2. **Codex adversarial review is the check on any diff that matters** (`/codex:adversarial-review`,
   `/code-review`): flag-only, on demand; findings are claims to verify, never auto-applied. The stop-time
   review gate stays disabled.

## Multi-agent runs (claude-harness ADR 0001 `#amendment-2026-12-23-breadth-and-checking`)

- **Breadth is an ordinary tool.** Searching, reading, building and comparing may use as many agents as there are
  different questions or tasks, side by side. Never two agents on the same brief.
- **Checking is capped: one checker for each question**, on the claim that would cost the most if it were wrong. The
  entry-point claim gets its own, first.
- **One checking wave at a time, never concurrent.** Run it through `.claude/workflows/question-fanout-audit.js`. An
  inline `Workflow` script written to get past the cap is a rule violation. Ultracode does not lift it.
- **A claim that had no check of its own may be used, worded as unchecked, with what would settle it.** It is never
  passed on as checked.
- **Say what a run will spawn before launching it**, in the reply the owner reads, and launch it. Nothing asks him for a
  click (the owner, 2026-12-25), so that line is his only notice.
- **No subagent runs a cheaper model than its session's own unless the owner asks.** Leave `model` unset. If usage is
  tight, put the trade-off to him before launching. Enforced per machine by claude-harness
  `hooks/session-model-floor.mjs` (`node tools/install-model-floor.mjs` there).
- Checkers write nothing; premises in a brief are hypotheses (claude-harness `docs/multi-agent-field-rules.md`).

## Git

- Follow claude-harness `docs/git-hygiene.md` (floor amended 2026-09-24): commit as work completes and push
  after every commit, `main` included. Take a `<track>/<subject>` branch when the work might be abandoned
  or a diff that matters wants its Codex review first, and merge it yourself; no human step. Never make
  published history unrecoverable: no force-push, no deleting `main`, no rewriting pushed commits; a goof
  is fixed with `git revert`. The one exception to merging your own PR (rule 14, "Changes to the gate
  itself"): a change to the grilling gate's own files lands in a PR by itself and merges only on the
  owner's explicit go. The checked-in `.claude/settings.json` carries the deny/ask rules.
- **Grilling gate:** every commit ends with a `Decided: <path>#<anchor>` trailer (the recorded decision it implements) or a `Fix:`/`Docs:`/`Chore:`/`Test:` trailer saying why; rule 14 of claude-harness `docs/git-hygiene.md`. `.githooks/commit-msg` refuses anything else once a clone has run `git config core.hooksPath .githooks` (once per clone), and `.github/workflows/grill-gate.yml` re-checks every new commit, and a pull request's description, in CI. <!-- grill-gate:pointer -->
