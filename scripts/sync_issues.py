"""Create GitHub labels, milestones and issues from docs/tasks.yaml.

Idempotent: skips labels, milestones and issues (matched by "[Txx]" title prefix) that already exist.

Usage:
    gh auth login            # once
    python scripts/sync_issues.py OWNER/REPO
"""

import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

LABEL_COLORS = {
    "discovery": "c5def5",
    "leagues": "bfdadc",
    "privacy": "d93f0b",
    "ai": "5319e7",
    "pdf": "fbca04",
    "validation": "0e8a16",
    "setup": "ededed",
    "telegram": "1d76db",
    "email": "006b75",
    "ci": "ededed",
    "mvp": "b60205",
    "quality": "c2e0c6",
    "audit": "f9d0c4",
    "deploy": "0052cc",
    "enhancement": "a2eeef",
}


def gh(*args: str, data: dict | None = None):
    cmd = ["gh", "api", *args]
    if data is not None:
        cmd += ["--input", "-"]
    out = subprocess.run(
        cmd, input=json.dumps(data) if data else None, capture_output=True, text=True, check=True
    ).stdout
    return json.loads(out) if out.strip() else None


def main(repo: str) -> None:
    plan = yaml.safe_load((ROOT / "docs" / "tasks.yaml").read_text(encoding="utf-8"))

    existing_labels = {lbl["name"] for lbl in gh(f"repos/{repo}/labels?per_page=100")}
    for name, color in LABEL_COLORS.items():
        if name not in existing_labels:
            gh("-X", "POST", f"repos/{repo}/labels", data={"name": name, "color": color})

    milestones = {m["title"]: m["number"] for m in gh(f"repos/{repo}/milestones?state=all&per_page=100")}
    existing_issues = {i["title"].split("]")[0] + "]" for i in gh(f"repos/{repo}/issues?state=all&per_page=100")}

    created = 0
    for phase in plan["phases"]:
        if phase["name"] not in milestones:
            m = gh(
                "-X", "POST", f"repos/{repo}/milestones", data={"title": phase["name"], "description": phase["goal"]}
            )
            milestones[phase["name"]] = m["number"]
        for task in phase["tasks"]:
            key = f"[{task['id']}]"
            if key in existing_issues:
                continue
            gh(
                "-X",
                "POST",
                f"repos/{repo}/issues",
                data={
                    "title": f"{key} {task['title']}",
                    "body": task.get("body", "").strip(),
                    "labels": task.get("labels", []),
                    "milestone": milestones[phase["name"]],
                },
            )
            created += 1
    print(f"Created {created} issues in {repo}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python scripts/sync_issues.py OWNER/REPO")
    main(sys.argv[1])
