"""Task state per project: projects/<p>/work/tasks/T-NNN-slug.md, closed -> work/done/."""
from __future__ import annotations

import re
from pathlib import Path

from .core import Project, die, today

STATUSES = ["in-progress", "blocked", "todo", "done"]
PRIORITIES = ["critical", "high", "medium", "low"]
FM_RE = re.compile(r"^---\n(.*?)\n---\n", re.S)


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:50].rstrip("-") or "task"


def parse(path: Path) -> dict:
    meta: dict = {"path": path}
    m = FM_RE.match(path.read_text(encoding="utf-8"))
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
    return meta


def set_fields(path: Path, **fields) -> None:
    text = path.read_text(encoding="utf-8")
    m = FM_RE.match(text)
    if not m:
        die(f"{path}: no frontmatter")
    fm = m.group(1)
    for key, val in fields.items():
        if re.search(rf"^{key}:", fm, re.M):
            fm = re.sub(rf"^{key}:.*$", lambda _m, k=key, v=val: f"{k}: {v}", fm, flags=re.M)
        else:
            fm += f"\n{key}: {val}"
    path.write_text(f"---\n{fm}\n---\n" + text[m.end():], encoding="utf-8")


def append_log(path: Path, message: str) -> None:
    text = path.read_text(encoding="utf-8").rstrip("\n")
    if "## Log" not in text:
        text += "\n\n## Log"
    path.write_text(f"{text}\n- {today()}: {message}\n", encoding="utf-8")


def all_tasks(p: Project, include_done: bool = False) -> list[dict]:
    out = []
    for d in [p.tasks_dir] + ([p.done_dir] if include_done else []):
        if d.is_dir():
            out += [parse(f) for f in sorted(d.glob("T-*.md"))]
    return out


def find(p: Project, task_id: str) -> Path:
    tid = task_id.upper()
    if re.fullmatch(r"\d+", tid):
        tid = f"T-{int(tid):03d}"
    for d in (p.tasks_dir, p.done_dir):
        hits = sorted(d.glob(f"{tid}-*.md")) + sorted(d.glob(f"{tid}.md"))
        if hits:
            return hits[0]
    die(f"task {task_id} not found in project {p.name}")


def next_id(p: Project) -> str:
    nums = [int(m.group(1)) for d in (p.tasks_dir, p.done_dir) if d.is_dir()
            for f in d.glob("T-*.md") if (m := re.match(r"T-(\d+)", f.name))]
    return f"T-{(max(nums) + 1) if nums else 1:03d}"


def sort_key(t: dict):
    st, pr = t.get("status", "todo"), t.get("priority", "medium")
    return (STATUSES.index(st) if st in STATUSES else 9,
            PRIORITIES.index(pr) if pr in PRIORITIES else 9, t.get("id", ""))


def create(p: Project, title: str, priority: str = "medium", area: str = "", ticket: str = "",
           body: dict | None = None, source: str = "") -> Path:
    p.tasks_dir.mkdir(parents=True, exist_ok=True)
    tid = next_id(p)
    path = p.tasks_dir / f"{tid}-{slugify(title)}.md"
    tpl = p.tasks_dir / "_TEMPLATE.md"
    path.write_text(tpl.read_text(encoding="utf-8") if tpl.exists() else
                    "---\nid:\ntitle:\nstatus: todo\n---\n## Goal\n\n## Next\n\n## Findings / gotchas\n\n## Log\n",
                    encoding="utf-8")
    areas = ", ".join(x.strip() for x in area.split(",") if x.strip())
    set_fields(path, id=tid, title=title, status="todo", priority=priority, area=f"[{areas}]",
               created=today(), updated=today(), ticket=ticket, source=source)
    if body:
        text = path.read_text(encoding="utf-8")
        for section, content in body.items():
            text = re.sub(rf"(## {re.escape(section)}\n)(<!--.*?-->\n)?",
                          lambda m, c=content: m.group(1) + c.rstrip() + "\n", text, count=1, flags=re.S)
        path.write_text(text, encoding="utf-8")
    append_log(path, "created" + (f" by {source}" if source else ""))
    return path


def exists_with_title(p: Project, title: str) -> bool:
    return any(t.get("title") == title for t in all_tasks(p, include_done=True))


def set_status(p: Project, task_id: str, status: str, note: str | None = None) -> Path:
    path = find(p, task_id)
    set_fields(path, status=status, updated=today())
    append_log(path, f"status -> {status}" + (f": {note}" if note else ""))
    if status == "done" and path.parent != p.done_dir:
        p.done_dir.mkdir(parents=True, exist_ok=True)
        target = p.done_dir / path.name
        path.rename(target)
        path = target
    return path


def counts(p: Project) -> dict:
    c = {s: 0 for s in STATUSES}
    for t in all_tasks(p):
        c[t.get("status", "todo")] = c.get(t.get("status", "todo"), 0) + 1
    return c


# ---------------------------------------------------------------- CLI

def register(sub):
    t = sub.add_parser("task", help="manage tasks")
    ts = t.add_subparsers(dest="action", required=True)

    s = ts.add_parser("new"); s.add_argument("title")
    s.add_argument("--priority", default="medium", choices=PRIORITIES)
    s.add_argument("--area", default=""); s.add_argument("--ticket", default="")
    s = ts.add_parser("list"); s.add_argument("--status"); s.add_argument("--all", action="store_true")
    s.add_argument("--compact", action="store_true")
    ts.add_parser("next")
    for name in ("show", "start", "todo"):
        ts.add_parser(name).add_argument("id")
    s = ts.add_parser("block"); s.add_argument("id"); s.add_argument("note")
    s = ts.add_parser("log"); s.add_argument("id"); s.add_argument("message")
    s = ts.add_parser("close"); s.add_argument("id"); s.add_argument("--note")
    t.set_defaults(func=main)


def main(a, p: Project) -> int:
    rel = lambda path: path.relative_to(p.dir)  # noqa: E731
    if a.action == "new":
        print(f"{p.name}: {rel(create(p, a.title, a.priority, a.area, a.ticket))}")
    elif a.action == "list":
        tasks = all_tasks(p, include_done=a.all)
        if a.status:
            wanted = {s.strip() for s in a.status.split(",")}
            tasks = [t for t in tasks if t.get("status") in wanted]
        tasks.sort(key=sort_key)
        if not tasks:
            print("(no tasks)")
        for t in tasks:
            if a.compact:
                print(f"{t.get('id')} [{t.get('status')}] {t.get('title')}")
            else:
                print(f"{t.get('id', '?'):<6} {t.get('status', '?'):<12} {t.get('priority', '?'):<9} "
                      f"{t.get('updated', ''):<11} {t.get('title', '')}")
    elif a.action == "next":
        open_ = sorted([t for t in all_tasks(p) if t.get("status") in {"in-progress", "todo"}], key=sort_key)
        blocked = [t for t in all_tasks(p) if t.get("status") == "blocked"]
        if not open_:
            print("Nothing in progress or todo.")
        else:
            t = open_[0]
            print(f"Next: {t['id']} [{t['status']}, {t.get('priority')}] {t.get('title')}\nFile: {rel(t['path'])}")
            m = re.search(r"## Next\n(.*?)(\n## |\Z)", t["path"].read_text(encoding="utf-8"), re.S)
            if m and re.sub(r"<!--.*?-->|- \[ \]\s*$", "", m.group(1), flags=re.S | re.M).strip():
                print("Open items:\n" + m.group(1).strip())
        if blocked:
            print("Blocked: " + ", ".join(f"{t['id']} {t.get('title')}" for t in blocked))
    elif a.action == "show":
        print(find(p, a.id).read_text(encoding="utf-8"))
    elif a.action in {"start", "todo", "block"}:
        status = {"start": "in-progress", "todo": "todo", "block": "blocked"}[a.action]
        print(f"{rel(set_status(p, a.id, status, getattr(a, 'note', None)))} -> {status}")
    elif a.action == "log":
        path = find(p, a.id)
        set_fields(path, updated=today())
        append_log(path, a.message)
        print(f"logged to {rel(path)}")
    elif a.action == "close":
        path = set_status(p, a.id, "done", a.note)
        print(f"closed -> {rel(path)}")
        m = re.search(r"## Findings / gotchas\n(.*?)(\n## |\Z)", path.read_text(encoding="utf-8"), re.S)
        if m and re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S).strip():
            print("Reminder: task has findings – promote reusable ones to a runbook or ADR.")
    return 0
