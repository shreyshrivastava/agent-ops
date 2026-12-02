"""`agent-ops factory`: clarify the goal with the user, confirm a definition of done, loop until every item is
verified by a real check, then report.

Phase 1 (clarify) is the only time the user is asked anything. Phase 2 runs the agent item by item and checks
each item with its own command. An item that fails 2 iterations in a row has its approach recorded as failed
and undone; after 3 failed approaches, or 25 iterations, the loop stops and asks. Everything is kept in
.agent-ops/progress.json, so re-running the same goal resumes instead of starting over.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable

from .agent import MAX_APPROACHES, RETRY_LIMIT, SYSTEM_PROMPT, Chat, run_agent, switch_approach
from .progress import Progress
from .tools import Workspace
from .trace import Trace

MAX_ITERATIONS = 25

CLARIFY_PROMPT = """You are starting a software factory run. Before any work, ask the user only the questions
whose answers materially change the result: what the final product is, the deliverables and where they live,
how we will know it is done, constraints (language, stack, what to avoid), and anything you cannot decide alone.
Reply with a short numbered list of questions and nothing else."""

CHECKLIST_PROMPT = """Write the definition of done as a JSON array, and nothing else. Each element is
{"item": "<one concrete, verifiable deliverable>", "check": "<one command that proves it, or empty>"}.
A check must be a single command starting with python, python3, pytest, ls, cat, grep or git, run from the
repository root with no cd, pipes or shell syntax. Prefer the project's tests, run with `python3 -m unittest`
unless the project already uses something else. A check must fail before the work is done and pass after it, so
a command that only prints or imports is not a check. Use only tools already installed; never plan to add code
just so a check can run. Keep the list short."""

FACTORY_RULES = """
Factory mode: do not ask the user questions. If you are blocked, make the most reasonable choice, call
record_decision with the decision starting "Assumption:" and why, and continue."""

Ask = Callable[[str], str]


def parse_checklist(text: str) -> list[dict]:
    """The model's checklist: a JSON array if it gave one, otherwise numbered lines ("1. item — check: cmd")."""
    start, end = text.find("["), text.rfind("]")
    if start != -1 and end > start:
        try:
            items = json.loads(text[start:end + 1])
            return [{"item": str(i.get("item", "")).strip(), "check": str(i.get("check") or "").strip(), "status": "open"}
                    for i in items if isinstance(i, dict) and str(i.get("item", "")).strip()]
        except json.JSONDecodeError:
            pass
    items = []
    for line in text.splitlines():
        if match := re.match(r"\s*\d+[.)]\s*(.+)", line):
            item, _, check = match.group(1).partition("check:")
            if item.strip().endswith("?"):  # a numbered list of questions is not a definition of done
                continue
            items.append({"item": item.strip(" -—"), "check": check.strip(" `"), "status": "open"})
    return items


def render_checklist(checklist: list[dict]) -> str:
    marks = {"verified": "x", "manual": "?", "open": " "}
    return "\n".join(f"{n}. [{marks.get(c['status'], ' ')}] {c['item']}" + (f"  (check: {c['check']})" if c["check"] else "  (no check: review by hand)")
                     for n, c in enumerate(checklist, 1))


def clarify(goal: str, chat: Chat, ask: Ask, log: Callable[[str], None]) -> list[dict]:
    """Phase 1: questions → answers → numbered definition of done, confirmed by the user."""
    messages = [{"role": "system", "content": CLARIFY_PROMPT}, {"role": "user", "content": f"Goal: {goal}"}]
    questions = chat(messages).get("content", "").strip()
    messages.append({"role": "assistant", "content": questions})
    log(f"\nBefore I start:\n{questions}")
    messages.append({"role": "user", "content": f"My answers:\n{ask('Your answers (empty line to finish):')}\n\n{CHECKLIST_PROMPT}"})
    invalid = 0
    while True:
        reply = chat(messages).get("content", "")
        messages.append({"role": "assistant", "content": reply})
        checklist = parse_checklist(reply)
        if not checklist:
            invalid += 1
            if invalid >= 3:
                raise ValueError("The model did not produce a usable definition of done after 3 tries.")
            messages.append({"role": "user", "content": f"That was not a valid checklist. {CHECKLIST_PROMPT}"})
            continue
        log(f"\nDefinition of done:\n{render_checklist(checklist)}")
        answer = ask("Start the loop with this? [y, or say what to change]:").strip()
        if answer.lower() in ("y", "yes"):
            return checklist
        messages.append({"role": "user", "content": f"Change it: {answer}\n\n{CHECKLIST_PROMPT}"})


def verify(workspace: Workspace, item: dict) -> tuple[bool | None, str]:
    """Run an item's check. True/False when it ran, None when there is no check or it could not run."""
    if not item["check"]:
        return None, "no check command"
    result = workspace.run_command(item["check"])
    if not result.startswith("exit=") or "No module named" in result:  # refused, or its tool isn't installed here
        return None, result
    return result.startswith("exit=0"), result


def run_factory(goal: str, workspace: Workspace, chat: Chat, ask: Ask, model: str = "", max_steps: int = 15,
                max_iterations: int = MAX_ITERATIONS, retry_limit: int = RETRY_LIMIT, max_approaches: int = MAX_APPROACHES,
                fresh: bool = False, log: Callable[[str], None] = print) -> dict:
    progress = Progress(workspace.root)
    if progress.begin(f"factory: {goal}", fresh=fresh) and progress.checklist:
        log(f"Resuming. Definition of done:\n{render_checklist(progress.checklist)}")
    else:
        progress.checklist = clarify(goal, chat, ask, log)
        progress.decide("Confirmed the definition of done", "; ".join(c["item"] for c in progress.checklist))
        progress.save()

    checklist, stop = progress.checklist, ""
    misses: dict[int, int] = {}
    for iteration in range(1, max_iterations + 1):
        index = next((i for i, c in enumerate(checklist) if c["status"] == "open"), None)
        if index is None:
            break
        item = checklist[index]
        others = "\n".join(f"- [{c['status']}] {c['item']}" for c in checklist)
        task = (f"Goal: {goal}\nDefinition of done:\n{others}\n\nWork on item {index + 1} now: {item['item']}\n"
                + (f"It is verified by: `{item['check']}`" if item["check"] else "It has no automatic check."))
        start = len(workspace.changes)
        progress.check_command = item["check"]  # the completion gate enforces this item's own check
        run_agent(task, workspace, chat, max_steps, log=log, system=SYSTEM_PROMPT + FACTORY_RULES,
                  trace=Trace(workspace.root, task, model), progress=progress,
                  retry_limit=retry_limit, max_approaches=max_approaches)
        passed, output = verify(workspace, item)
        if passed is None:
            item["status"] = "manual"  # can't be proven automatically: never reported as verified
        elif passed:
            item["status"], misses[index] = "verified", 0
        else:
            misses[index] = misses.get(index, 0) + 1
            if misses[index] >= retry_limit:  # this approach keeps failing the check: undo it, try another
                switch_approach(workspace, progress, start, output[-300:], log)
                misses[index] = 0
                if len(progress.failed) >= max_approaches:
                    stop = f"item {index + 1} failed {max_approaches} different approaches: {item['item']}"
        status = {"verified": "verified", "manual": "done, needs your review"}.get(item["status"], f"check failed ({misses.get(index, 0)}x)")
        line = f"iteration {iteration}: item {index + 1} {status}; next: " + next(
            (c["item"] for c in checklist if c["status"] == "open"), "report")
        log(line)
        progress.note(line)
        progress.save()
        if stop:
            break
    else:
        if any(c["status"] == "open" for c in checklist):
            stop = f"reached {max_iterations} iterations"

    if not stop and any(c["status"] == "manual" for c in checklist):
        stop = "every automatic check passes, but some items have no check and need your review"
    return {"finished": not stop and all(c["status"] == "verified" for c in checklist), "stopped": stop,
            "checklist": checklist, "assumptions": _assumptions(progress), "changes": workspace.changes}


def _assumptions(progress: Progress) -> list[str]:
    if not progress.log_path.exists():
        return []
    found = [line.split("** ", 1)[-1] for line in progress.log_path.read_text(encoding="utf-8").splitlines()
             if "Assumption:" in line]
    return list(dict.fromkeys(found))  # the same assumption can be logged by several iterations


def report(result: dict, root: str) -> str:
    """Phase 3: what was built, the checklist, assumptions, what to review, how to look at it."""
    checklist = result["checklist"]
    review = [c["item"] for c in checklist if c["status"] == "manual"]
    lines = ["FINISHED" if result["finished"] else f"STOPPED: {result['stopped'] or 'unfinished'}",
             f"\nWhere: {root}", "\nDefinition of done (x = verified by its check, ? = needs your review):",
             render_checklist(checklist), "\nAssumptions:", *([f"- {a}" for a in result["assumptions"]] or ["- none"]),
             "\nPlease review:", *([f"- {r}" for r in review] or ["- nothing beyond the diffs you approved"])]
    if result["stopped"]:
        lines.append("- the loop stopped early; re-run the same command to continue, or change the goal")
    changed = [f"- {c['path']}: {c['reason'] or 'no reason given'}" for c in result["changes"]] or ["- none"]
    lines += ["\nFiles changed and why:", *changed,
              f"\nHow to check it yourself: run the check commands above in {root}.",
              "Full history: .agent-ops/DECISIONS.md, and `agent-ops runs` / `agent-ops explain <run>`."]
    return "\n".join(lines)
