"""The Mac's half of the brief (launchd runs this every 30 minutes).

1. If you answered prediction-log questions on the page, commit data/answers.json.
2. Rebase onto GitHub (new editions and database arrive here).
3. Push the answers commit, so the next GitHub build counts your calls.

Only data/answers.json is ever committed from the Mac; the database and
editions belong to GitHub's build. Run by hand: uv run python ops/sync.py
"""
from __future__ import annotations

import subprocess
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ANSWERS = "data/answers.json"


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=check)


def log(msg: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M} sync: {msg}", flush=True)


def main() -> int:
    if git("status", "--porcelain", "--", ANSWERS).stdout.strip():
        git("add", "--", ANSWERS)
        git("commit", "-q", "-m", "Prediction answers from the page", "--", ANSWERS)
        log("committed new answers")
    pulled = git("pull", "--rebase", "--quiet", check=False)
    if pulled.returncode != 0:
        log("pull failed: " + (pulled.stderr or pulled.stdout).strip().splitlines()[-1])
        git("rebase", "--abort", check=False)
        return 1
    if git("rev-list", "--count", "@{u}..HEAD").stdout.strip() not in ("", "0"):
        pushed = git("push", "--quiet", check=False)
        log("pushed answers" if pushed.returncode == 0 else "push failed: " + pushed.stderr.strip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
