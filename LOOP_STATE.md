# LOOP_STATE — read this first, every session

This file is the memory for work on agent-ops. Any Claude Code session working on this repo reads it
before doing anything, works the loop below, and updates it after every step. The conversation is not
memory; this file is.

## Where everything is

- Repo: https://github.com/shreyshrivastava/agent-ops
- Branch: `feature/loop-memory-and-explain`. All the work below is here, and it is not merged to `main`.
  Get it with: `git fetch origin feature/loop-memory-and-explain && git checkout feature/loop-memory-and-explain && pip install .`
- Code: `src/local_agent_ops/`
  - `agent.py`: the agent loop. It holds the system prompt, `EXPLAIN_PROMPT`, the completion gate (`_not_done`),
    approach switching (`switch_approach`, `RETRY_LIMIT=2`, `MAX_APPROACHES=3`), and trimming of old tool output (`_trim`).
  - `tools.py`: the `Workspace` tools: read_file, list_files, edit_file, write_file, run_command, update_plan,
    set_done_criteria and record_decision. It also holds the pre-write checks (Python must parse, `MAX_DIFF=40`,
    read-only tests, user approval) and `undo_attempt`.
  - `progress.py`: loop memory in `<workspace>/.agent-ops/progress.json` and the decision log
    `<workspace>/.agent-ops/DECISIONS.md`.
  - `fix.py`: the `agent-ops fix` rounds. They switch approach after 2 rounds without progress and give up after 3 approaches.
  - `cli.py`: the commands `code`, `fix`, `explain`, `review`, `runs`, `replay` and `audit`.
  - `review.py`: `agent-ops review`, a read-only review of `git diff <base>` (explain's read-only tools, its own prompt).
  - `trace.py`: run traces in `.agent-ops/runs/`, and `explain_run`.
- Tests: `tests/` (47 tests, using a scripted fake model). Run them with `PYTHONPATH=src python3 -m unittest discover -s tests`
- Benchmark: `benchmark/tasks/01..08` (5 bug fixes, 3 features), `benchmark/run.py`, and the earlier results in
  `benchmark/results-bugfix.json` and `results-features.json`.
- Docs: `README.md` and `docs/architecture.md` describe all the features below.

## Goal

agent-ops should be a professional local coding agent that codes and debugs other people's code. It should finish tasks
completely, know what done looks like, remember what it did, not repeat a failed approach more than twice, make
minimal changes, and explain step by step what it changed and why.

## Rules (from the user)

- Standard library only. No Kafka, no async, no new dependencies.
- Make minimal changes: touch only the lines that are wrong, with no refactors or reformatting.
- Commit to `feature/loop-memory-and-explain` only, never `main`. Don't open a PR unless the user asks.

## The loop (follow it every session)

1. Read this file. Continue from **Next**.
2. Before working on a task, write its **Done when**: checks you can test, and the commands that prove them.
3. Work one plan step at a time. Mark a step `[x]` only after its check has passed, and update this file after every step.
4. Two strikes: if the same problem survives 2 attempts, revert that attempt, add it to **Failed approaches**
   with the evidence, and try a different approach. Never retry an approach that is listed there. After 3 failed
   approaches on one problem, stop and ask the user.
5. Record each choice that matters under **Decisions**, with why and what you rejected.
6. Never say "done", "fixed" or "passing" without having just run the command that proves it.
7. At the end of a session, update **Results** and **Next**, then commit and push this file with the code.

## Done so far (sessions 1–3, cloud session, verified with the fake-model tests)

- [x] Loop memory: the plan, every change with its reason, and notes are saved after every step. `fix` rounds and
      re-runs of the same `code` task resume from them, and `--fresh` resets. (commit 101f682)
- [x] Every write carries a reason, which is shown at approval. The final answer is a numbered step-by-step
      explanation. `agent-ops explain <file|run>` explains code without editing it, or explains a past run from its trace. (101f682)
- [x] Approach switching: if the same failing command fails twice after edits, or 2 `fix` rounds make no progress,
      the approach is recorded as failed, its edits are undone with the user's approval, and the agent must try a
      different way. It gives up after 3 approaches, and failed approaches are kept in memory. (13292d4)
- [x] Decision log `.agent-ops/DECISIONS.md` (13292d4)
- [x] Minimal changes: `edit_file` snippet edits, a 40-line cap per edit (`--max-diff`), and trimming of old tool
      output to save tokens. A trimmed file can't be rewritten whole until it is read again. (13292d4)
- [x] A clear "done": `set_done_criteria` and a completion gate. The agent can't finish with open plan steps or a
      failing check command. Python files must parse before a write. (da84926)
- [x] 47/47 unit tests pass.

- [x] Factory mode, `agent-ops factory "<goal>"` (src/local_agent_ops/factory.py, tests/test_factory.py; cloud session,
      2026-12-02, from the user's FACTORY MODE prompt). Clarify, then a numbered definition of done the user confirms,
      then a loop with no questions (assumptions are logged as `Assumption:` decisions), then a report. Each item's check
      command becomes the completion gate's check while that item runs; items without a check are flagged for review and
      never reported as verified. Limits: switch approach after 2 failed checks, stop after 3 approaches or 25 iterations.
      The checklist is saved in progress.json, so re-running resumes. Fake-model tests only; NOT yet run on the real model.

## Decisions

- Factory retry rule: the user chose to KEEP "switch after 2 failed tries, stop after 3 approaches" over the factory
  prompt's "stop after 3 failures of the same check". The 25-iteration cap was added on top.

- The progress file and decision log live in `.agent-ops/`, which is gitignored, next to the traces. They are local
  per workspace, and the agent can't edit them.
- Undoing a failed approach goes through user approval, to keep the rule that every write is approved.
- The line cap applies to edits of existing files only. New files and undo restores are exempt.
- A rejected or dry-run check command doesn't block finishing; otherwise the agent would be stuck until the step limit.
- The architecture generator's notifications/Kafka/async template was rejected because it doesn't fit a local,
  dependency-free terminal agent.
- "Ponytail skill" was interpreted as "change the minimum code" and enforced in code (the line cap and edit_file).
  If the user names a concrete skill, match it.

- F1: catch only TimeoutError, per round, in fix.py. Rejected: raising the 600s urllib timeout (it only delays the
  same failure) and catching OSError (that would hide a real "Ollama not running" error, which should still exit 2).
  A timed-out round counts as a normal round with no progress, so two of them still trigger an approach switch.

- Niche (2026-11-27 research): agent-ops is the small, auditable local agent: every change has an approved diff, a reason,
  a trace, a decision log and replay, with zero dependencies and no cloud. Big general agents (Aider, OpenCode, Cline,
  OpenHands, goose) win on capability and big models, and PR bots (PR-Agent, Kodus) win on hosted review. The gap that
  sources keep naming is the audit trail for agent changes (who approved what, why, replayable), mostly met by
  enterprise gateways. Rejected: competing as a general agent (can't beat their models or features) and hash-chained
  logs (bigger change; listed as a later idea, not a minor fix).
- Code-reviewer use case: added as `agent-ops review` (plan item 1) by reusing explain's read-only mode, rather than
  building a PR bot with GitHub API calls, which needs tokens and network and breaks the local-only rule.

## Findings from real runs (session 6: `agent-ops factory`, task 02 copy, 2026-12-02)

Run: scripted answers piped to stdin, --yes in /tmp/bench/f02. Result: FINISHED in 2 iterations, both items marked
verified; the graded original tests pass (unittest OK).
- G1 (security, most important): the check command was `python3 -m pytest`, pytest was missing, so the gate sent the
  agent back and it ran `python3 -m pip install pytest --break-system-packages`. --yes approved it, and it installed
  pytest 9.2.0 (+ iniconfig, packaging, pluggy, pygments as needed) into the user's Homebrew system Python, outside the
  workspace. `python` on the allowlist lets an approved command install packages from the network.
  Fixed 2026-12-02 (user chose this first): run_command blocks `python -m pip|ensurepip` (also -mpip) before approval.
  Test test_python_cannot_install_packages failed before (reached approval), passes now; suite 67/67 OK. The user
  approved uninstalling the pytest the run had installed; done (helper packages left, they may have been there before).
  Still open: `python -c` can run anything (known limitation), G2 fixed below; G4 is next.
- G2: checklist item 1's check only printed a value, so it could never fail; and the model then ADDED a function
  (calculate_gst, 5 lines) to billing.py purely so its own check would import. Code written to satisfy the checklist,
  not the task: breaks the minimal-change rule.
  FIXED: the checklist prompt now asks for the project's tests (`python3 -m unittest`), says a check must fail before
  and pass after, and forbids adding code just to make a check run. A check whose tool is missing ("No module
  named") is marked for review instead of looping. Rerun on task 02: one item, check `python3 -m unittest
  test_billing.py`, FINISHED in 1 iteration, 2-line diff, no extra function. Test added; 68/68.
- G3: the checklist was valid JSON on the first try (the main question for session 6: yes).
- G4: clarify questions were weak: 2 of 4 were answerable by reading the test file; none changed the result.

## Findings from real runs (session 4, to fix in step 6)

- F1, 05 `agent-ops fix`: one Ollama call ran past the 600s urllib timeout in round 2. The OSError catch in cli.py `_fix`
  turns that into "Cannot reach Ollama ... timed out" and exit 2, ending the whole run and losing rounds 3-6.
  Evidence: /tmp/bench/05.log line 1, exit 2.
- F2, 05: the model never called update_plan or set_done_criteria (progress.json: plan 0, done_when 0), so the
  completion gate had nothing to check.
- F3, 05: approach memory didn't stop a repeat. After 2 abandoned approaches, the round-2 edit reason was "Re-apply the
  same logic that was tried before". The real bug: the test wants ValueError for amount <= 0, and the model kept
  exempting non-positive amounts instead.
- F4, 06 `agent-ops fix`: FAIL "3 approaches failed", failing tests 1 → 3 → 1, net 0 lines, about 13 min, exit 1. All 3
  approaches were the same: add the same 29-line format_inr, then a +2/-2 tweak, then undo. So F3 happened again: memory
  of failed approaches doesn't make the model choose a different fix. Undo also throws away the whole 29-line function,
  even though only the decimal formatting was wrong, so every approach starts from zero.
- F5, 06: DECISIONS.md logs "Abandoned approach #4" after the run already gave up on 3 approaches. The extra switch
  undid nothing, so the count looks off by one.
- F2 happened again in 06: plan 0, done_when 0. record_decision was used once. No line-cap or parse refusals.
- Logs: redirected stdout is block-buffered, so use `python -u` or PYTHONUNBUFFERED=1 to watch live.

## Failed approaches

- 05/06 attempt 1, F4 (progress isn't a strike): kept because it is a correct, tested fix, but it did not make 05 or 06 pass
  on the real model (06: 1 → 3 → 1, 05: 2 → 1 → 2 → 2). Don't expect switch-rule changes to fix these two.

## Known limitations

- huihui_ai/qwen3.5-abliterated:9b doesn't pass 05_partial_refunds (1/7 runs ever) or 06_feature_inr_format (0/7): it lets
  non-positive refunds through and gets the decimal part of rupee formatting wrong. This is the model, not the agent loop.
- The model never calls update_plan or set_done_criteria (F2). `fix` now gives the gate the test command anyway (session 5); `code` runs still depend on the model setting one.
- F3: exact repeats of an undone file version are now refused (session 5). Near-identical retries still get through.

## Results

- 2026-12-02 (cloud session): end-to-end check of the installed CLI against a stand-in Ollama HTTP server (scripted
  replies; NOT a real model). code, fix --json, factory, explain file/run, review, runs, DECISIONS.md, rejecting every
  write, and Ollama being down all behave as documented. It found 2 factory bugs, now fixed with tests: a numbered list
  of clarifying questions was accepted as the checklist, and assumptions were listed twice in the report. The real model
  could not be run there: the cloud network blocks ollama.com, registry.ollama.ai, huggingface.co and GitHub releases.

- Fake-model unit tests: 56/56 pass (session 5 added tests for review, the gate, repeat refusal, fix --json and review exit codes); before that 50/50 (3 new tests in session 4: timeout, progress-not-strike, stop on give-up).
- Real model (session 4, huihui_ai/qwen3.5-abliterated:9b, Ollama app 0.40.16, benchmark/run.py, 1 run per mode):
  minimal-rules 6/8 (avg 12.9 net lines, 9.6 calls, 91s), baseline 6/8 (9.2 lines, 10.6 calls, 108s).
  Both modes fail 05_partial_refunds and 06_feature_inr_format. In 06, baseline made no edits at all, so its
  0 lines pull down baseline's average. On tasks both modes passed, minimal-rules changed fewer or equal lines every time.

## Next (start here)

Session 6 first: try `agent-ops factory` on the real model (a throwaway copy of one benchmark task). Check whether the
9b model writes a valid JSON checklist with check commands, and whether its clarify questions are useful. Record the
results under Results. If the model can't produce the checklist, fix it with the smallest change (prompt wording, or
the numbered-line fallback in parse_checklist) plus a test. Then continue with the remaining items below.

Session 5: niche and minor fixes (from the 2026-11-27 research; see Decisions).

Done when:
- each item below is either done with a test or command that proves it, or moved to Known limitations,
- `PYTHONPATH=src .venv/bin/python -m unittest discover -s tests` passes,
- README facts match the code (tool count, test count, line count, install command),
- committed and pushed to this branch.

Plan (smallest first; each is under 30 lines of code):
- [x] 1. (2026-11-27: done. src/local_agent_ops/review.py, 27 lines, plus a `review` subcommand in cli.py. tests/test_review.py: diff passed as task, no
      writes, empty diff skips the model. Suite 52/52 OK. Real model: caught a removed refund-limit check in 29s with a correct
      150-vs-100 example; its second finding was padding. Bad base or not a git repo: one-line error, exit 1.) `agent-ops review [--base main]`: read-only review of `git diff <base>`. Reuse explain mode's READ_ONLY_TOOLS and
      EXPLAIN_PROMPT pattern, and pass the diff as the task. Output: numbered findings with file:line and why.
      This adds the code-reviewer use case without a new loop. Test: fake model, assert no writes and diff in the prompt.
- [x] 2. (2026-11-27: done. fix.py sets progress.check_command = test_cmd unless the model set one. Test
      test_test_command_is_the_done_check_even_if_the_model_sets_none: failed before with 2 != 1, passes now; suite 53/53 OK.
      Real 05 rerun: PASS in round 1, 2 → 0, +4 -2, correct code, graded with the original tests. The gate never fired
      (no 'not done yet'), so this pass is not evidence for the change: one sample of a task that passed 1 of 7 before.)
      F2: in `fix`, set the check command for the model (workspace.check_command = test_cmd) so the completion gate
      always has a check, even when the model never calls set_done_criteria. Test: gate blocks finishing while tests fail.
- [x] 3. (2026-11-27: done in tools.py. undo_attempt records each file's failed version; _write refuses that exact
      version again, except for the undo's own restore. Test test_a_version_from_an_undone_approach_is_refused failed before,
      passes now; suite 54/54 OK. Limit: exact versions only, within one run. Real 06 rerun 2026-11-27: FAIL, 3 approaches,
      the refusal never triggered (each retry differed), best approach left 2 of 3 tests failing; it stopped right at the
      limit after round 2, so the F5 fix held on the real model.)
      F3: refuse an edit whose new text exactly matches an edit from an undone approach, and tell the model it already
      failed. Test: repeat edit is refused with that message.
- [x] 4. (2026-11-27: done in cli.py. `fix --json` sends progress and prompts to stderr and prints only the result
      JSON on stdout; exit 0 pass / 1 fail. `review` exits 0 clean, 1 findings, 2 could not run (git error moved from 1 to 2).
      Tests mock ollama_chat: test_fix_json_prints_only_the_result_on_stdout, test_exit_codes_say_whether_there_are_findings;
      both failed before; suite 56/56 OK. Shortcut: review's all-clear relies on the exact "No problems found." wording.)
      `--json` on `fix`, and `review` exit codes (0 clean, 1 findings), so it can run in CI or a pre-commit hook.
- [x] 5. (2026-11-27: done. pyproject: name agent-ops, version 0.3.0, new description, author shreyshrivastava
      (the GitHub handle; git shows only "shrey.s", so no full name was guessed). Added CHANGELOG.md (from git history) and
      CONTRIBUTING.md; .gitignore now ignores build/ and *.egg-info/. A fresh install shows agent-ops 0.3.0 and the CLI
      works; suite 56/56 OK. Not published to PyPI; the name isn't checked there.) Packaging: rename the dist to `agent-ops` in pyproject.toml, recommend `pipx install .` (system pip is
      PEP 668-blocked on macOS), set the real author, add CHANGELOG.md and CONTRIBUTING.md.
- [x] 6. (2026-11-27: done. run_task returns "error" with the exception type and text, and a crash is no longer
      counted as a tool call. --out help says it is saved inside benchmark/. New tests/test_benchmark.py failed before
      with KeyError, passes now; suite 57/57 OK.) benchmark/run.py: print the crash text instead of hiding it as tool_calls: 1, and document `--out` as relative
      to benchmark/.
- [x] 7. (2026-11-27: done, 32 runs, benchmark/results-v0.3-9b.json. System prompt 9/16 (was 12/16 on 2026-11-04),
      baseline 10/16 (was 10/16). The whole drop is in system-prompt mode: paise conversion went from 2/2 to 0/2 and gateway
      retry from 1/2 to 0/2; everything else matched. One crash per mode, both TimeoutError (the benchmark calls run_agent
      directly, so the fix-level timeout handling doesn't apply). Cause of the paise regression not investigated; one
      guess is the longer system prompt (plan, done criteria, decisions) confusing the 9b model. Next: look at a failing
      paise run's trace before changing anything.) Rerun benchmark/run.py --runs 2 on this branch so its numbers compare with the 2026-11-04 ones.

## Session 4 plan (done)

Done when:
- the unit tests pass,
- every benchmark task has been run with the user's real local model and the results are recorded below,
- each problem the real runs showed is fixed with a test, or recorded as a known limitation,
- README numbers come only from measured runs,
- everything is committed and pushed.

Plan:
- [x] 1. (session 4: Ollama installed at /opt/homebrew/bin, server was not running; start the Ollama app, NOT brew `ollama serve`; model huihui_ai/qwen3.5-abliterated:9b present) Find the local model (`ollama list`; the README default is huihui_ai/qwen3.5-abliterated:9b) and make sure Ollama is running.
- [x] 2. Run the unit tests. (session 4: 47/47 OK in a `.venv`; system pip refuses installs under PEP 668, so use `python3 -m venv .venv && .venv/bin/pip install .`)
- [x] 3. (session 4: DONE, 16 runs, 1 per mode, saved to benchmark/results-real-9b.json. The first attempt failed: the first attempt crashed because I started the stale Homebrew `ollama serve` 0.13.0, which says this model does not support tools. Use the user's Ollama app instead (`open -a Ollama`, 0.40.16), where tools work. Also, benchmark/run.py `--out` is relative to benchmark/, and a crash shows only as `tool_calls: 1`. run.py already prints each result live (flush=True); don't pipe it through `tail`, which holds the output back until the end.) Run every task in a fresh throwaway copy, for example
      `cp -r benchmark/tasks/05_partial_refunds /tmp/bench/05 && agent-ops fix --workspace /tmp/bench/05 --model <model> --yes`.
      Use `--yes` only in throwaway copies. Use `benchmark/run.py` if it fits.
- [x] 4. (session 4: done for the 2 failing tasks; see Findings F1-F5. Passing tasks are graded in benchmark/results-real-9b.json.) For each task, record under Results: pass/fail, rounds, approach switches, whether the model used
      set_done_criteria, update_plan, edit_file and record_decision, edits refused by the line cap or parse check,
      and net lines. Read each run's `.agent-ops/DECISIONS.md`.
- [x] 5. (session 4: The old files (commit f79b71b, 2026-11-04, same 9b model, 2 runs per task) show minimal-rules 12/16, baseline 10/16.
      The new run (1 per task) shows 6/8 for both. 06 has never passed in any of the 6 runs. 05 passed 1 of 6 (old minimal-rules run 1).
      01, 02, 03 and 07 pass every time. The results agree; one new run is too few to call a difference.) Compare against `benchmark/results-*.json`.
- [x] 6. Fix in order F1, then F3/F4 (the user chose this order on 2026-11-27).
      F1 done when: a new FixTests test where the model times out in round 1 keeps going and passes in round 2 (it fails
      before the fix), and `PYTHONPATH=src .venv/bin/python -m unittest discover -s tests` passes in full.
      - [x] F1 (2026-11-27): fix.py catches TimeoutError around run_agent; the round ends, its edits are kept, and the
            next round runs. Test test_model_timeout_skips_the_round_instead_of_ending_the_run failed before, passes now; suite 48/48 OK.
      - [x] F4 done (unit-verified). 05/06 recorded as known model limitations by the user's choice (2026-11-27).
      - [x] F4/F3 attempt 1 (2026-11-27): root cause is in agent.py run_agent. Any non-zero exit of the same command
            counts as a strike, even when fewer tests fail, so 2 runs of improving work undo the whole approach (06: the
            same 29-line function written 3 times). Change: count a strike only when count_failures did not drop since
            the previous run of that command.
            Done when: a new test_agent test (failures 3 -> 1 -> 0 over 3 runs, no switch, finishes) fails before and
            passes after; the existing switch tests still pass; the full suite passes; then rerun 06 and 05 with `agent-ops fix`.
            Unit part verified 2026-11-27: new test failed before, passes after; suite 49/49 OK. Real rerun of 06 (2026-11-27): still FAIL, 3 approaches, 1 → 3 → 1, net 0. The change had nothing to act on:
            all 3 tests failed after every edit ('₹0.0', then '₹00.00', where '₹0.00' is expected), so the count never
            dropped. The 06 failure is the model's formatting, not the switch rule. Rerun of 05: FAIL, 2 → 1 → 2 → 2, net 0, no timeout this time.
            Neither benchmark task passes after attempt 1; whether to try more is open. The change stays: it is a real fix with a test,
            and nothing shows it hurt.
      - [x] F5 (2026-11-27): the 05 rerun shows the cause. run_agent gives up at the 3rd approach (returns gave_up), but
            fix.py only checks the limit after its own switch, so it ran round 3 anyway: 4 failed approaches recorded, 5 switches.
            Done when: a new FixTests test (the model never fixes anything, max_approaches=2) ends with exactly 2 failed
            approaches recorded; it fails before and passes after; the full suite passes.
            Verified: failed before with 3 != 2; fix.py now breaks when progress.failed reaches max_approaches after a round; suite 50/50 OK.
      Fix what the real runs show (prompts, limits, tool descriptions, gate behaviour) following the loop, then rerun.
- [x] 7. (README now adds the 2026-11-26 measured run; before/after table given to the user in the session-4 summary.) Give the user a before/after table and what changed and why.
