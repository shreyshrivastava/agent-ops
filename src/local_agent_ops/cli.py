"""Command-line interface: `code`, `fix`, `explain`, `review`, `runs`, `replay` and `audit`."""

from __future__ import annotations

import argparse
import contextlib
import json
import subprocess
import sys
from pathlib import Path

from .agent import DEFAULT_HOST, DEFAULT_MODEL, EXPLAIN_PROMPT, MAX_APPROACHES, RETRY_LIMIT, ollama_chat, run_agent
from .audit import audit_manifest
from .factory import MAX_ITERATIONS, report, run_factory
from .fix import TEST_FILES, fix_tests
from .progress import Progress, render_changes
from .review import review_diff
from .tools import MAX_DIFF, READ_ONLY_TOOLS, Workspace
from .trace import Trace, explain_run, find_run, list_runs, load, render


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agent-ops", description="Local, approval-gated coding agent and manifest auditor.")
    commands = parser.add_subparsers(dest="command", required=True)

    audit = commands.add_parser("audit", help="Audit a sanitized JSON manifest before sharing it.")
    audit.add_argument("manifest", type=Path)
    audit.add_argument("--format", choices=("text", "markdown"), default="text")

    code = commands.add_parser("code", help="Run the local coding agent on a task.")
    code.add_argument("task")
    fix = commands.add_parser("fix", help="Run the tests and let the agent fix failures, up to --rounds times.")
    fix.add_argument("--test-cmd", default="python3 -m unittest")
    fix.add_argument("--rounds", type=int, default=6)
    fix.add_argument("--fresh", action="store_true", help="Ignore saved progress and failed approaches from earlier runs.")
    fix.add_argument("--json", action="store_true", help="Print only the result as JSON on stdout; progress goes to stderr.")
    factory = commands.add_parser("factory", help="Clarify the goal, confirm a definition of done, then loop until every item is verified.")
    factory.add_argument("goal")
    factory.add_argument("--max-iterations", type=int, default=MAX_ITERATIONS)
    factory.add_argument("--fresh", action="store_true", help="Ignore the saved definition of done and progress for this goal.")
    for sub in (code, fix, factory):
        sub.add_argument("--workspace", type=Path, default=Path("."))
        sub.add_argument("--model", default=DEFAULT_MODEL)
        sub.add_argument("--host", default=DEFAULT_HOST)
        sub.add_argument("--max-steps", type=int, default=15)
        sub.add_argument("--dry-run", action="store_true", help="Show intended writes and commands without doing them.")
        sub.add_argument("--yes", action="store_true", help="Approve every write and command (use only in a throwaway workspace).")
        sub.add_argument("--max-diff", type=int, default=MAX_DIFF,
                         help="Most lines one edit may change in an existing file, to keep fixes minimal (0 = no limit).")
        sub.add_argument("--retry-limit", type=int, default=RETRY_LIMIT,
                         help="Failed tries of one approach before the agent must undo it and try another way.")
        sub.add_argument("--max-approaches", type=int, default=MAX_APPROACHES, help="Different approaches to try before giving up.")
    code.add_argument("--no-trace", action="store_true", help="Do not save a run trace.")
    code.add_argument("--fresh", action="store_true",
                      help="Ignore saved progress. By default, re-running the same task continues where the last run stopped.")

    explain = commands.add_parser("explain", help="Explain code step by step, or explain what a past run changed and why.")
    explain.add_argument("target", help="A file or folder in the workspace, or a run name from `agent-ops runs`.")
    explain.add_argument("--question", default="", help="A specific question, e.g. 'why is the lock needed?'")
    explain.add_argument("--workspace", type=Path, default=Path("."))
    explain.add_argument("--model", default=DEFAULT_MODEL)
    explain.add_argument("--host", default=DEFAULT_HOST)
    explain.add_argument("--max-steps", type=int, default=10)

    review = commands.add_parser("review", help="Review `git diff BASE` without changing anything.")
    review.add_argument("--base", default="HEAD", help="What to diff against, e.g. main (default: HEAD, uncommitted changes).")
    review.add_argument("--workspace", type=Path, default=Path("."))
    review.add_argument("--model", default=DEFAULT_MODEL)
    review.add_argument("--host", default=DEFAULT_HOST)
    review.add_argument("--max-steps", type=int, default=10)

    runs = commands.add_parser("runs", help="List saved run traces.")
    replay = commands.add_parser("replay", help="Show a saved run step by step.")
    replay.add_argument("run", help="Run name from `agent-ops runs`, or a path to a .jsonl trace.")
    for sub in (runs, replay):
        sub.add_argument("--workspace", type=Path, default=Path("."))

    args = parser.parse_args(argv)
    handlers = {"audit": lambda: _audit(args, parser), "code": lambda: _code(args), "fix": lambda: _fix(args),
                "explain": lambda: _explain(args), "review": lambda: _review(args), "factory": lambda: _factory(args),
                "runs": lambda: _runs(args), "replay": lambda: _replay(args)}
    return handlers[args.command]()


def _workspace(args: argparse.Namespace, read_only: tuple[str, ...] = ()) -> Workspace:
    def approve(prompt: str) -> bool:
        print(f"\n{prompt}")
        if args.yes:
            print("[auto-approved]")
            return True
        return input("Approve? [y/N] ").strip().lower() == "y"

    workspace = Workspace(args.workspace, approve, dry_run=args.dry_run, read_only=read_only, max_diff=args.max_diff)
    print(f"agent-ops · model={args.model} · workspace={workspace.root}")
    return workspace


def _code(args: argparse.Namespace) -> int:
    workspace = _workspace(args)
    trace = None if args.no_trace else Trace(workspace.root, args.task, args.model)
    progress = None if args.dry_run else Progress(workspace.root)
    if progress and progress.begin(args.task, fresh=args.fresh):
        print(f"Resuming: {sum(i['status'] == 'done' for i in progress.plan)}/{len(progress.plan)} plan steps done, "
              f"{len(progress.changes)} earlier changes. Use --fresh to start over.")
    try:
        summary = run_agent(args.task, workspace, ollama_chat(args.model, args.host), args.max_steps,
                            trace=trace, progress=progress, retry_limit=args.retry_limit,
                            max_approaches=args.max_approaches)
    except OSError as error:
        print(f"Cannot reach Ollama at {args.host}: {error}", file=sys.stderr)
        return 2
    added, removed = workspace.net_lines()
    if progress:
        print(f"decision log: {progress.log_path}")
    print(f"\n{summary}\n\nWhat changed and why:\n{render_changes(workspace.changes)}\n\nnet: +{added} -{removed} lines")
    if trace:
        print(f"trace: agent-ops replay {trace.path.stem} --workspace {args.workspace}")
    return 0


def _fix(args: argparse.Namespace) -> int:
    with contextlib.redirect_stdout(sys.stderr if args.json else sys.stdout):  # --json: keep stdout for the result
        workspace = _workspace(args, read_only=TEST_FILES)
        try:
            result = fix_tests(workspace, ollama_chat(args.model, args.host), args.test_cmd, args.rounds,
                               args.max_steps, args.model, fresh=args.fresh, retry_limit=args.retry_limit,
                               max_approaches=args.max_approaches)
        except OSError as error:
            print(f"Cannot reach Ollama at {args.host}: {error}", file=sys.stderr)
            return 2
    if args.json:
        print(json.dumps(result))
        return 0 if result["passed"] else 1
    print(f"\nWhat changed and why:\n{render_changes(result['changes'])}")
    history = " → ".join("?" if n is None else str(n) for n in result["failing"])
    print(f"\n{'PASS' if result['passed'] else 'FAIL'}: {result['reason']} · failing tests {history} · "
          f"net +{result['added']} -{result['removed']} lines")
    for name in result["traces"]:
        print(f"trace: agent-ops replay {Path(name).stem} --workspace {args.workspace}")
    return 0 if result["passed"] else 1


def _review(args: argparse.Namespace) -> int:
    """Exit 0 when clean, 1 when there are findings, 2 when the review could not run."""
    try:
        text = review_diff(args.workspace.resolve(), args.base,
                           ollama_chat(args.model, args.host, READ_ONLY_TOOLS), args.max_steps)
    except subprocess.CalledProcessError as error:
        print(f"git diff {args.base} failed: {(error.stderr.strip().splitlines() or ['?'])[0]}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"Cannot reach Ollama at {args.host}: {error}", file=sys.stderr)
        return 2
    print(text)
    # shortcut: relies on the prompt's exact "No problems found." wording; a rephrased all-clear counts as findings
    return 0 if text.startswith("No changes") or "no problems found" in text.lower() else 1


def _factory(args: argparse.Namespace) -> int:
    workspace = _workspace(args)

    def ask(prompt: str) -> str:
        print(f"\n{prompt}")
        lines = []
        while (line := input()).strip():
            lines.append(line)
            if prompt.rstrip().endswith("]:"):  # a yes/no style prompt takes one line
                break
        return "\n".join(lines)

    try:
        result = run_factory(args.goal, workspace, ollama_chat(args.model, args.host), ask, args.model, args.max_steps,
                             args.max_iterations, args.retry_limit, args.max_approaches, args.fresh)
    except OSError as error:
        print(f"Cannot reach Ollama at {args.host}: {error}", file=sys.stderr)
        return 2
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    print("\n" + report(result, str(workspace.root)))
    return 0 if result["finished"] else 1


def _explain(args: argparse.Namespace) -> int:
    root = args.workspace.resolve()
    if not (root / args.target).exists():  # not a file: try a saved run, which needs no model
        try:
            print(explain_run(load(find_run(root, args.target))))
            return 0
        except FileNotFoundError:
            print(f"{args.target} is neither a file in {root} nor a saved run.", file=sys.stderr)
            return 1
    workspace = Workspace(root, lambda _: False, dry_run=True)  # explaining never writes or runs anything
    task = f"Explain `{args.target}` step by step." + (f" Focus on this question: {args.question}" if args.question else "")
    try:
        print(run_agent(task, workspace, ollama_chat(args.model, args.host, READ_ONLY_TOOLS), args.max_steps,
                        system=EXPLAIN_PROMPT, tools=READ_ONLY_TOOLS))
    except OSError as error:
        print(f"Cannot reach Ollama at {args.host}: {error}", file=sys.stderr)
        return 2
    return 0


def _runs(args: argparse.Namespace) -> int:
    rows = list_runs(args.workspace.resolve())
    if not rows:
        print("No runs yet.")
    for row in rows:
        print(f"{row['run']}  {row['outcome']:<11} {row['steps']:>3} steps {row['seconds']:>7.1f}s  {row['task'][:70]!r}")
    return 0


def _replay(args: argparse.Namespace) -> int:
    try:
        print(render(load(find_run(args.workspace.resolve(), args.run))))
    except FileNotFoundError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def _audit(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        parser.error(f"Cannot read JSON manifest: {error}")

    result = audit_manifest(manifest)
    print(_render(result, args.format))
    return 1 if result["errors"] else 0


def _render(result: dict[str, list[str]], output_format: str) -> str:
    if output_format == "markdown":
        lines = ["# Agent deployment audit", ""]
        for heading, items in (("Errors", result["errors"]), ("Warnings", result["warnings"])):
            lines.extend((f"## {heading}", *([f"- {item}" for item in items] or ["- None"]), ""))
        return "\n".join(lines).rstrip()

    lines = ["Agent deployment audit"]
    for label, items in (("ERROR", result["errors"]), ("WARNING", result["warnings"])):
        lines.extend(f"{label}: {item}" for item in items)
    return "\n".join(lines + (["PASS: no blocking findings"] if not result["errors"] else []))
