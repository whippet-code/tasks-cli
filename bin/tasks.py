#!/usr/bin/env python3
"""
tasks.py — Personal task CLI

Usage:
  tasks sync [--date YYYY-MM-DD]       Archive completed, regenerate week overview
  tasks add "text" [flags]             Add a new task to tasks.md
  tasks <query>                        Filter tasks and print to terminal

Add flags:
  -pj / --project   PROJECT            Tag with #proj/PROJECT
  -pr / --priority  high|med|low       Set priority
  -due / --due      YYYY-MM-DD         Set due date
  -rep / --repeat   Mon-Sun            Set as weekly repeating on that day
  -st / --status    hold|backburner    Set status

Query keywords:
  today        Tasks due today
  overdue      Tasks past their due date
  high         All p:high tasks
  med          All p:med tasks
  low          All p:low tasks
  week         This week's overview (stdout)
  next         Next week's preview (stdout, no file written)
  hold         Tasks with status:hold
  backburner   Tasks with status:backburner
  <anything>   Treated as a project name filter (case-insensitive)

Global flags:
  --base PATH    Directory containing tasks.md (default: repo root)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import sys
from collections import defaultdict
from typing import Dict, List, Optional

# ── Patterns ──────────────────────────────────────────────────────────────────

TASK_RE = re.compile(r"^- \[( |x)\] (.+)", re.IGNORECASE)
DUE_RE = re.compile(r"due:(\d{4}-\d{2}-\d{2})", re.IGNORECASE)
PRIORITY_RE = re.compile(r"p:(high|med|low)", re.IGNORECASE)
PROJECT_RE = re.compile(r"#proj/([A-Za-z0-9_-]+)")
REPEAT_WEEKLY_RE = re.compile(r"repeat:weekly", re.IGNORECASE)
DAY_RE = re.compile(r"day:(mon|tue|wed|thu|fri|sat|sun)", re.IGNORECASE)
STATUS_RE = re.compile(r"status:(hold|backburner)", re.IGNORECASE)

DAY_TO_INDEX: Dict[str, int] = {
    "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
}
PRIORITY_ORDER: Dict[Optional[str], int] = {"high": 0, "med": 1, "low": 2, None: 3}

# ── Task ──────────────────────────────────────────────────────────────────────


class Task:
    __slots__ = (
        "raw_line", "text", "checked", "due", "priority",
        "project", "repeat_weekly", "repeat_day_index", "status",
    )

    def __init__(
        self,
        raw_line: str,
        text: str,
        checked: bool,
        due: Optional[dt.date],
        priority: Optional[str],
        project: Optional[str],
        repeat_weekly: bool,
        repeat_day_index: Optional[int],
        status: Optional[str],
    ):
        self.raw_line = raw_line
        self.text = text
        self.checked = checked
        self.due = due
        self.priority = priority
        self.project = project
        self.repeat_weekly = repeat_weekly
        self.repeat_day_index = repeat_day_index
        self.status = status


def parse_task_line(line: str) -> Optional[Task]:
    m = TASK_RE.match(line.strip())
    if not m:
        return None
    checked = m.group(1).lower() == "x"
    text = m.group(2)

    due: Optional[dt.date] = None
    m2 = DUE_RE.search(text)
    if m2:
        try:
            due = dt.date.fromisoformat(m2.group(1))
        except ValueError:
            pass

    priority: Optional[str] = None
    m3 = PRIORITY_RE.search(text)
    if m3:
        priority = m3.group(1).lower()

    project: Optional[str] = None
    m4 = PROJECT_RE.search(text)
    if m4:
        project = m4.group(1)

    repeat_weekly = bool(REPEAT_WEEKLY_RE.search(text))
    repeat_day_index: Optional[int] = None
    m5 = DAY_RE.search(text)
    if m5:
        repeat_day_index = DAY_TO_INDEX.get(m5.group(1).lower())

    status: Optional[str] = None
    m6 = STATUS_RE.search(text)
    if m6:
        status = m6.group(1).lower()

    return Task(
        raw_line=line,
        text=text,
        checked=checked,
        due=due,
        priority=priority,
        project=project,
        repeat_weekly=repeat_weekly,
        repeat_day_index=repeat_day_index,
        status=status,
    )

# ── File I/O ──────────────────────────────────────────────────────────────────


def load_lines(path: pathlib.Path) -> List[str]:
    return path.read_text().splitlines() if path.exists() else []


def load_week_state(path: pathlib.Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text())
        except (json.JSONDecodeError, ValueError):
            pass
    return {"week_start": None, "completed": []}


def save_week_state(path: pathlib.Path, state: dict) -> None:
    path.write_text(json.dumps(state, indent=2) + "\n")

# ── Dates ─────────────────────────────────────────────────────────────────────


def week_start_for(date: dt.date) -> dt.date:
    return date - dt.timedelta(days=date.weekday())

# ── Archive ───────────────────────────────────────────────────────────────────


def _ensure_archive_header(lines: List[str]) -> List[str]:
    if not lines:
        return [
            "# Archive",
            "Completed tasks are appended here by tasks.py. Do not edit manually.",
            "",
        ]
    return lines


def archive_tasks(tasks: List[Task], archive_path: pathlib.Path, today: dt.date) -> None:
    if not tasks:
        return
    lines = _ensure_archive_header(load_lines(archive_path))
    lines.append(f"## {today.isoformat()}")
    for t in tasks:
        lines.append(f"- [x] {t.text} (completed {today.isoformat()})")
    lines.append("")
    archive_path.write_text("\n".join(lines))

# ── Week overview ─────────────────────────────────────────────────────────────


def render_week_overview(
    open_tasks: List[Task],
    ref_date: dt.date,
    completed_this_week: List[dict],
) -> List[str]:
    """Render week overview lines. ref_date determines the Mon–Sun window."""
    w_start = week_start_for(ref_date)
    w_end = w_start + dt.timedelta(days=6)
    week_map: Dict[dt.date, List[Task]] = defaultdict(list)
    all_dated: List[Task] = []
    all_high: List[Task] = []

    for t in open_tasks:
        if t.due:
            all_dated.append(t)
            if w_start <= t.due <= w_end:
                week_map[t.due].append(t)
        if t.repeat_weekly and t.repeat_day_index is not None and t.repeat_day_index < 5:
            day_date = w_start + dt.timedelta(days=t.repeat_day_index)
            week_map[day_date].append(t)
        if t.priority == "high":
            all_high.append(t)

    out: List[str] = [
        "# Week Overview (generated)",
        f"Week of {w_start.isoformat()} to {w_end.isoformat()}",
        f"Generated: {dt.date.today().isoformat()}",
        "",
    ]

    for i in range(5):  # Mon–Fri
        day = w_start + dt.timedelta(days=i)
        out.append(f"## {day:%A} {day.isoformat()}")
        day_tasks = week_map.get(day, [])
        if day_tasks:
            for t in day_tasks:
                out.append(f"- [ ] {t.text}")
        else:
            out.append("- (none)")
        out.append("")

    if all_dated:
        out.append("## All Tasks with Due Dates")
        for t in sorted(all_dated, key=lambda x: x.due or ref_date):
            out.append(f"- [ ] {t.text}")
        out.append("")

    if all_high:
        out.append("## All High Priority Tasks")
        for t in all_high:
            out.append(f"- [ ] {t.text}")
        out.append("")

    if completed_this_week:
        out.append("## Completed This Week")
        for entry in completed_this_week:
            out.append(f"- [x] {entry['text']}  _(completed {entry['completed_on']})_")
        out.append("")

    out.append("Source: tasks.md — do not edit this file manually.")
    return out

# ── sync ──────────────────────────────────────────────────────────────────────


def cmd_sync(base_dir: pathlib.Path, today: dt.date) -> None:
    tasks_path = base_dir / "tasks.md"
    archive_path = base_dir / "archive.md"
    week_path = base_dir / "week_overview.md"
    state_path = base_dir / "week_state.json"

    state = load_week_state(state_path)
    w_start = week_start_for(today)
    is_new_week = state.get("week_start") != w_start.isoformat()

    # Parse tasks.md
    raw_lines = load_lines(tasks_path)
    kept_lines: List[str] = []
    completed: List[Task] = []
    open_tasks: List[Task] = []

    for line in raw_lines:
        task = parse_task_line(line)
        if not task:
            kept_lines.append(line)
            continue
        if task.checked:
            completed.append(task)
            if task.repeat_weekly:
                # Reset repeating tasks to unchecked so they reappear next week
                kept_lines.append(f"- [ ] {task.text}")
            # Non-repeating completed tasks are removed from tasks.md (archived below)
        else:
            open_tasks.append(task)
            kept_lines.append(line)

    tasks_path.write_text("\n".join(kept_lines) + "\n")

    # Archive non-repeating completed tasks
    non_repeating = [t for t in completed if not t.repeat_weekly]
    archive_tasks(non_repeating, archive_path, today)

    # Update week state
    new_entries = [
        {"text": t.text, "completed_on": today.isoformat()}
        for t in completed
    ]
    if is_new_week:
        state = {"week_start": w_start.isoformat(), "completed": new_entries}
        print(f"New week — {w_start.isoformat()}. Fresh overview generated.")
    else:
        state["completed"] = state.get("completed", []) + new_entries

    save_week_state(state_path, state)

    # Write week overview
    overview_lines = render_week_overview(open_tasks, today, state["completed"])
    week_path.write_text("\n".join(overview_lines) + "\n")

    reset_count = len(completed) - len(non_repeating)
    print(
        f"Archived {len(non_repeating)}, "
        f"reset {reset_count} repeating, "
        f"{len(open_tasks)} open tasks."
    )

# ── add ───────────────────────────────────────────────────────────────────────


def _get_known_projects(lines: List[str]) -> List[str]:
    """Extract project names from ### headings in tasks.md."""
    projects = []
    for line in lines:
        m = re.match(r"^###\s+(.+)", line.strip())
        if m:
            projects.append(m.group(1).strip())
    return projects


def _find_insert_idx(lines: List[str], project: Optional[str]) -> int:
    """Return the line index to insert a new task (after the project heading)."""
    if project:
        target = f"### {project}".lower()
        for i, line in enumerate(lines):
            if line.strip().lower().startswith(target):
                return i + 1
    # Fall back: after ## Incoming/Potential heading
    for i, line in enumerate(lines):
        if re.match(r"^##\s+incoming", line.strip(), re.IGNORECASE):
            return i + 1
    # Last resort: end of file
    return len(lines)


def _validate_project(project: str, known: List[str]) -> Optional[str]:
    """Case-insensitive exact match; on mismatch show suggestions and confirm."""
    for k in known:
        if k.lower() == project.lower():
            return k  # return canonical casing
    # Suggest anything that starts with or contains the input
    suggestions = [k for k in known if project.lower() in k.lower() or k.lower().startswith(project.lower()[:3])]
    if suggestions:
        print(f"  Project '{project}' not found. Did you mean:")
        for i, s in enumerate(suggestions, 1):
            print(f"    {i}. {s}")
        print(f"    {len(suggestions) + 1}. Keep '{project}' as-is (falls back to Incoming if not matched)")
        raw = input(f"  Choice [1-{len(suggestions) + 1}]: ").strip()
        try:
            idx = int(raw) - 1
            if 0 <= idx < len(suggestions):
                return suggestions[idx]
        except ValueError:
            pass
    else:
        print(f"  Warning: '{project}' not found — task will go to Incoming/Potential.")
    return project


def _build_task_line(text: str, project: Optional[str], priority: Optional[str],
                     due: Optional[str], repeat: Optional[str], status: Optional[str]) -> str:
    parts = [text]
    if project:
        parts.append(f"#proj/{project}")
    if priority:
        parts.append(f"p:{priority}")
    if due:
        parts.append(f"due:{due}")
    if repeat:
        parts.append(f"repeat:weekly day:{repeat.capitalize()}")
    if status:
        parts.append(f"status:{status}")
    return "- [ ] " + " ".join(parts)


def _interactive_add(base_dir: pathlib.Path) -> None:
    """Guided step-by-step task creation."""
    tasks_path = base_dir / "tasks.md"
    lines = load_lines(tasks_path)
    known = _get_known_projects(lines)

    print("\nNew task")
    print("─" * 24)

    # 1. Description
    text = input("Description: ").strip()
    if not text:
        print("Cancelled.")
        return

    # 2. Project
    project: Optional[str] = None
    print("\nProject:")
    for i, p in enumerate(known, 1):
        print(f"  {i}. {p}")
    print(f"  {len(known) + 1}. (none — goes to Incoming)")
    raw = input(f"Choice [1-{len(known) + 1}] or type a name: ").strip()
    if raw and raw != str(len(known) + 1):
        try:
            idx = int(raw) - 1
            if 0 <= idx < len(known):
                project = known[idx]
            else:
                project = None
        except ValueError:
            project = raw  # typed a name directly

    # 3. Priority
    priorities = ["high", "med", "low"]
    priority: Optional[str] = None
    print("\nPriority:")
    for i, p in enumerate(priorities, 1):
        print(f"  {i}. {p}")
    print("  4. (none)")
    raw = input("Choice [1-4]: ").strip()
    try:
        idx = int(raw) - 1
        if 0 <= idx < len(priorities):
            priority = priorities[idx]
    except ValueError:
        pass

    # 4. Due date
    due: Optional[str] = None
    while True:
        raw = input("\nDue date (YYYY-MM-DD, blank to skip): ").strip()
        if not raw:
            break
        try:
            dt.date.fromisoformat(raw)
            due = raw
            break
        except ValueError:
            print("  Invalid format — use YYYY-MM-DD")

    # 5. Status
    status: Optional[str] = None
    print("\nStatus:")
    print("  1. hold")
    print("  2. backburner")
    print("  3. (none)")
    raw = input("Choice [1-3]: ").strip()
    if raw == "1":
        status = "hold"
    elif raw == "2":
        status = "backburner"

    # Preview and confirm
    preview = _build_task_line(text, project, priority, due, None, status)
    print(f"\n{'─' * 24}")
    print(f"  {preview}")
    confirm = input("Add this task? [Y/n]: ").strip().lower()
    if confirm in ("", "y", "yes"):
        cmd_add(base_dir, text, project, priority, due, None, status)
    else:
        print("Cancelled.")


def cmd_add(
    base_dir: pathlib.Path,
    text: str,
    project: Optional[str],
    priority: Optional[str],
    due: Optional[str],
    repeat: Optional[str],
    status: Optional[str],
) -> None:
    tasks_path = base_dir / "tasks.md"
    lines = load_lines(tasks_path)
    new_line = _build_task_line(text, project, priority, due, repeat, status)
    idx = _find_insert_idx(lines, project)
    lines.insert(idx, new_line)
    tasks_path.write_text("\n".join(lines) + "\n")
    print(f"Added: {new_line}")

# ── query ─────────────────────────────────────────────────────────────────────


def _print_list(title: str, tasks: List[Task]) -> None:
    print(f"\n{title}")
    print("─" * max(len(title), 24))
    if tasks:
        for t in tasks:
            print(f"  - [ ] {t.text}")
    else:
        print("  (none)")
    print()


def cmd_query(base_dir: pathlib.Path, query: str, today: dt.date) -> None:
    raw_lines = load_lines(base_dir / "tasks.md")
    open_tasks: List[Task] = []
    for line in raw_lines:
        t = parse_task_line(line)
        if t and not t.checked:
            open_tasks.append(t)

    q = query.lower()

    if q == "today":
        _print_list(
            f"Due Today — {today.isoformat()}",
            [t for t in open_tasks if t.due == today],
        )

    elif q == "overdue":
        results = sorted(
            [t for t in open_tasks if t.due and t.due < today],
            key=lambda t: t.due,  # type: ignore[return-value]
        )
        _print_list("Overdue", results)

    elif q in ("high", "med", "low"):
        _print_list(f"Priority: {q}", [t for t in open_tasks if t.priority == q])

    elif q == "hold":
        _print_list("On Hold", [t for t in open_tasks if t.status == "hold"])

    elif q == "backburner":
        _print_list("Backburner", [t for t in open_tasks if t.status == "backburner"])

    elif q == "week":
        state = load_week_state(base_dir / "week_state.json")
        print("\n".join(render_week_overview(open_tasks, today, state.get("completed", []))))

    elif q == "next":
        next_mon = week_start_for(today) + dt.timedelta(days=7)
        print("\n".join(render_week_overview(open_tasks, next_mon, [])))

    else:
        # Project name filter
        results = sorted(
            [t for t in open_tasks if t.project and t.project.lower() == q],
            key=lambda t: (PRIORITY_ORDER.get(t.priority, 3), t.due or dt.date.max),
        )
        _print_list(f"#proj/{query.capitalize()}", results)

# ── entry point ───────────────────────────────────────────────────────────────


def _usage() -> None:
    print(__doc__)


def main() -> None:
    # First pass: extract --base global flag only
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument(
        "--base",
        type=pathlib.Path,
        default=pathlib.Path(__file__).resolve().parent.parent,
    )
    pre_args, argv = pre.parse_known_args()
    base_dir = pre_args.base

    if not argv or argv[0] in ("-h", "--help"):
        _usage()
        return

    command = argv[0]
    rest = argv[1:]

    if command == "sync":
        p = argparse.ArgumentParser(prog="tasks sync")
        p.add_argument("--date", default=dt.date.today().isoformat())
        a = p.parse_args(rest)
        cmd_sync(base_dir, dt.date.fromisoformat(a.date))

    elif command == "add":
        if not rest:
            # No arguments — guided interactive mode
            _interactive_add(base_dir)
        else:
            p = argparse.ArgumentParser(prog="tasks add")
            p.add_argument("text", help="Task description")
            p.add_argument("-pj", "--project", help="Project name")
            p.add_argument("-pr", "--priority", choices=["high", "med", "low"])
            p.add_argument("-due", "--due", help="Due date YYYY-MM-DD")
            p.add_argument("-rep", "--repeat", help="Repeat day Mon–Sun")
            p.add_argument("-st", "--status", choices=["hold", "backburner"])
            a = p.parse_args(rest)
            # Validate project name against known sections
            if a.project:
                known = _get_known_projects(load_lines(base_dir / "tasks.md"))
                a.project = _validate_project(a.project, known)
            cmd_add(base_dir, a.text, a.project, a.priority, a.due, a.repeat, a.status)

    else:
        cmd_query(base_dir, command, dt.date.today())


if __name__ == "__main__":
    main()
