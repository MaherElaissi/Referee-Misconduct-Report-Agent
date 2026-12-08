"""Generate ROADMAP.md from docs/tasks.yaml.

Usage: python scripts/build_roadmap.py
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    plan = yaml.safe_load((ROOT / "docs" / "tasks.yaml").read_text(encoding="utf-8"))
    total = sum(len(p["tasks"]) for p in plan["phases"])
    lines = [
        "# Roadmap",
        "",
        f"{total} tasks in {len(plan['phases'])} phases. Generated from `docs/tasks.yaml`; "
        "edit that file, then run `python scripts/build_roadmap.py`.",
        "Each phase is a GitHub milestone and each task a GitHub issue (`python scripts/sync_issues.py`).",
        "",
    ]
    for phase in plan["phases"]:
        lines += [f"## {phase['name']}", "", f"Goal: {phase['goal']}", ""]
        for task in phase["tasks"]:
            labels = ", ".join(task.get("labels", []))
            lines.append(f"- [ ] **{task['id']}** {task['title']} _({labels})_")
        lines.append("")
    (ROOT / "ROADMAP.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote ROADMAP.md with {total} tasks")


if __name__ == "__main__":
    main()
