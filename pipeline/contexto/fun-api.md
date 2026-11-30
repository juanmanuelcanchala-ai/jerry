# fun-api: what a complete solution means here

Scope set by Juan on 2026-11-14: complete for the issue. Source: the maintainer's review of 22 Jerry PRs (bundle #373, corrections F1-F8 and F3b; #354 on hold; #356 refused) and his "Still open" lists. Facts: main 3.131.0, 2026-11-13.

## 1. How this repo is run

- One maintainer (Guilherme) writes, reviews, releases and operates it. What you skip becomes his work; "left for Juan" reaches nobody who can act.
- The issue says WHAT is done; the spec says HOW. The spec's table «Pedidos del issue» lists every ask with a status; an ask missing from the table is still in scope.
- Read first: AGENTS.md, CLAUDE.md and what they mandate for your area: `docs/scalability/AGENT_GUARDRAILS.md` and `.claude/specs/005-api-scalability-ha/`; for the Manager, `docs/manager/AGENT_GUARDRAILS.md`, `.claude/specs/006-manager-control-plane-realtime/` and `.claude/rules/manager-i18n.md` (copy in pt-BR, en, es); `docs/testing/README.md`; the matching `docs/operations/` file. Code and `.github/workflows/ci.yml` win over docs.
- Spec against a fresh `origin/main`; re-locate every `file:line` the issue quotes.
- He cherry-picks one commit per PR; the pipeline delivers one commit per card. The commit type sets the release (feat = minor; fix, perf, refactor = patch; docs, test, chore = none).

## 2. Scope: complete for the issue, nothing beyond it

- List every ask: proposals, checkboxes, "Tests"/"Docs" entries, acceptance checks, constraints (verbatim), and the maintainer's "Still open" / "Next step" lists in the comments. Each gets one status: IN SCOPE (in the spec; DONE once delivered); NEEDS MAINTAINER DECISION; NEEDS PRODUCTION DATA; FORBIDDEN PATH; EXCLUDED BY THE ISSUE; OBSERVATION, NO FIX PRESCRIBED (written proposal, no code); ALREADY ON MAIN (file:line); TRACKED IN #N (his open issue); CANNOT REPRODUCE HERE (exact steps). "Not minimal", "separate issue" and "ops work" are not statuses.
- Tests, docs and one-line comments the issue lists always go in.
- The issue prescribes the fix: do that fix. "X, or at least Y": Y is the floor, X stays in the table (#299). Deviate only with a reason in code (file:line), saying what replaces it (#331).
- If the issue's literal definition makes its own goal fail, implement what makes the goal work, keep the literal value as a separate series, and declare it (#332).
- Partner-visible = HTTP status or body of the API; number, order or content of webhooks and callbacks. "Decide", "evaluate", options A/B, or behaviour described with no fix: do not implement; deliver the uncontested part, the options with their cost, and the question (#260 is on hold: the PO chose). "Find out why": the hypotheses and the confirming read-only query are the deliverable.
- A verification the issue lists (browser check, live proof) is an acceptance criterion. If it cannot run: exact manual steps, NOT VERIFIED.
- Counts in an issue are samples: cover every caller and writer of what you guard (#289 left 11 out).
- Size is not a reason to drop an ask. A large issue is still one card: order the work as tests and docs, metrics, behaviour, and say in the notes in which order to read it.
- Nothing beyond: no refactors or renames. A small guard in a neighbouring package that closes a race you opened IS in scope (F3).
- Never: flip a default from off to on, edit the Git ConfigMap, add a dependency, write a migration (`api/migrations/`, `manager-funnelchat/prisma/`: production applies them at the next rollout). An issue that needs one stops at the spec; no silent metrics-only reduction (#299).

## 3. Production facts

- API: StatefulSet, HPA 3-40; 11 pods, ~700 sessions on 2026-11-13. Every replica starts every loop in `main.go`. A loop runs once for the fleet only under a Redis lock or leader election (retention janitor, proxy autoscaler); otherwise its work, memory and thresholds are per replica: each sees ~1/N of the fleet, and "one Sentry event" becomes N.
- The CD patches image fields only (policy `application`, a repository variable; the workflow default, `certified`, applies the full composition, rules included). The code default of a new env var is what production runs; rules are applied by hand after the release.
- NATS pods have no `nats` CLI: read `/jsz`.
- An `unhealthy` instance has its sends paused: holding a heal keeps a customer from sending.
- No NetworkPolicy is enforced: a manifest under `deploy/` may describe a target; read its README.

## 4. Done, by kind of change

- **Metric meant for alerting.** Write what it reads in each producer state (healthy, persistent fault, loop stopped, PostgreSQL mode) and evaluate the issue's alert expression against each: it keeps firing while the fault lasts, every retry path adds to the same `failed` counter (#332), and 0 must not also mean "producer dead" (#336).
- **Alert rule or panel.** `deploy/` is off-limits for this pipeline: the maintainer applies rules by hand after the release. When the issue asks for one, deliver it as text in the notes: the expression, `for`, `severity: warning`, the promtool case (including "metric absent") and the panel, naming the files they belong in (`prometheusrules.yaml`, `prometheusrules_test.yaml`, an existing dashboard). Never propose renaming or deleting an alert; change an expression only to the maintainer's literal one, keeping the old as backstop unless he says otherwise (#336). If a Go test pins rule text (`deploy/oci-oke/test_proxy_region_static.py` does), say so.
- **New env var.** Its default-when-absent goes in the note and in `api/.env.example`. A new sweep that deletes or rewrites shared state on its own schedule ships OFF, with a test fixing that (F2). A fix in an existing path or a bounded guard shipped on (#360, #368 + F1): add an off switch when cheap.
- **Background loop.** One pass per interval for the fleet: hold the lock for its TTL, cursor in Redis. First run delayed with jitter; deletions capped per cycle. State the steady cost: replicas x items x requests / interval (#298).
- **Hold, breaker or pause.** Configurable maximum duration, then the previous behaviour resumes (F1). Grep every caller of the guarded action (#291 missed `OnInstanceFlapping`). Size minimum thresholds per replica, against the smallest region; a Sentry event gets a minimum interval per key.
- **Limit or rejection.** None that a large legitimate account can hit: the maintainer refused any cap on app state contacts (#248; ~438k records). Ask for the production maximum first; without it, only a per-record guard, raised as a question.
- **Two deadlines where one must end first.** Never equal: add a margin and test the edge (F7).
- **Scale-dependent change** (connect, send, dispatch path). The reproduction harness and its measurement come first (#328).
- **Log line.** No phone, JID or content; no `err.Error()` of a whatsmeow error: a fixed `error_class` (#374). Mask digits in third-party text (F5). A key ending in header, text, body, message... prints `[redacted]`: test new lines through `logging.NewRedactingHandler`.
- **Async teardown.** Test "teardown, then reconnect on the same pod before the goroutine runs" (F3); list who else waits on a lock you take more often (F3b).
- **Manager.** A header unit test does not prove a browser feature; `e2e/` has no Calls scenario: write the browser check (Chromium, fake media devices) or give manual steps (#272).
- **Docs.** Operational queries go in `docs/operations/`; `api/docs/` is the partner contract (#299).

## 5. Tests

- The gates run the CI "Test" job: Go from the go.mod `toolchain` (1.27.4), `go test -p 1 -race -count=1` with PostgreSQL 16 and the CI's TEST_* variables, Redis 7, the PgBouncer pooler and ffmpeg. On main that is 21,042 tests and subtests passing and 2 skipped (the declared debt of calls/mlow). Before 2026-11-14 this pipeline had no PostgreSQL and skipped 1,436 of them: a PR that was green here could still fail his CI.
- Red, as in his CI: a failing test, a data race, a new lint finding on what you changed (gofmt, `goimports -local go.mau.fi/whatsmeow`, go vet, golangci-lint v2.13.2, `go mod tidy`, the pre-commit hooks) and a new skipped test or subtest (`scripts/testing/audit-go-tests.py` rejects undeclared skips). Never `t.Skip`: PostgreSQL and Redis are there, use the repo's helpers (`api/internal/testutil`).
- One test file: `~/pipeline/repo-tests/fun-api.sh . origin/main puntual dir/x_test.go` (about 25 s for a small package, 2-6 min for api/internal/proxy). The full suite takes 23-25 min; while working, run only the packages you touch.
- A test that proves a bug must fail on origin/main by an assertion (fail-to-pass runs it there). Test through the API that already exists when you can; a test that only compiles against new symbols proves nothing on main. Helpers in `testdata/` or `testutil/` stay with the test.
- The CI also builds with Go 1.26 (go.mod: `go 1.26.0`): nothing from the standard library newer than 1.26.
- Not run here: manager-funnelchat/ (bun, e2e), deploy/ (promtool, Python unittest), scripts/, workflow-support/ and the Go 1.26 build. Those, and every `[no-verificado]` line the gate prints, go to "Not verified" with the reason.

## 6. Notes for the maintainer (English, section `## NOTES FOR THE MAINTAINER` of the programmer's answer)

- The item table with final statuses. Deviations: "the issue asked X; not done because Y (file:line); instead Z". `Refs #N`, never `Closes`.
- "Not verified": concrete, skips included. Never "nothing".
- A risk you found with a cheap conservative fix (bound, cooldown, mask): implement it; do not leave it "for your call" (F1, F5).
- "How to verify in production": literal metric names and log lines that must appear or vanish (#269).
- Open questions: the exact question or read-only command he must run (#331).
