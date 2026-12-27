"""Run the money-mutant suite: every mutant must make the tests fail.

    uv run python scripts/mutants.py            # all mutants
    uv run python scripts/mutants.py M02 M15    # some
Exit code 1 if any mutant survives. Nightly and before every release.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from qa.mutants import MUTANTS  # noqa: E402

FAST = ["tests", "-q", "-x", "-p", "no:randomly", "-p", "no:cacheprovider", "--no-header",
        "-m", "not slow and not performance", "--sim-seeds", "15", "-p", "no:xdist"]  # fmt: skip


class HarnessError(RuntimeError):
    """The run did not test anything (usage error, collection error, no tests). Never a kill."""


def _pytest(work: Path) -> subprocess.CompletedProcess:
    import os

    env = {**os.environ, "PYTHONPATH": f"{work / 'src'}:{work}"}
    return subprocess.run([sys.executable, "-m", "pytest", *FAST], cwd=work, env=env,
                          capture_output=True, text=True)  # fmt: skip


def _copy(d: str) -> Path:
    work = Path(d) / "repo"
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(".venv", ".git", "reports", "__pycache__",
                                                               ".pytest_cache", ".hypothesis", ".ruff_cache"))  # fmt: skip
    return work


def baseline() -> None:
    """The unmutated suite must pass in the same harness, or every 'kill' is meaningless."""
    with tempfile.TemporaryDirectory(prefix="mutant-baseline-") as d:
        r = _pytest(_copy(d))
        if r.returncode != 0:
            raise HarnessError("baseline run is not green:\n" + (r.stdout + r.stderr)[-1500:])


def run(m) -> tuple[bool, float, str]:
    with tempfile.TemporaryDirectory(prefix=f"mutant-{m.id}-") as d:
        work = _copy(d)
        f = work / m.file
        src = f.read_text()
        if src.count(m.old) != 1:
            raise HarnessError(f"{m.id}: mutation point not found exactly once in {m.file}")
        f.write_text(src.replace(m.old, m.new))
        t = time.perf_counter()
        r = _pytest(work)
        failed = [ln for ln in r.stdout.splitlines() if ln.startswith(("FAILED", "ERROR"))]
        if r.returncode not in (0, 1):  # 2 usage, 3 internal, 4 cli, 5 no tests: nothing was tested
            raise HarnessError(
                f"{m.id}: pytest exit {r.returncode}, not a test result:\n{(r.stdout + r.stderr)[-800:]}"
            )
        killed = r.returncode == 1
        return (
            killed,
            time.perf_counter() - t,
            (
                failed[0]
                if failed
                else r.stdout.strip().splitlines()[-1:][0]
                if r.stdout.strip()
                else r.stderr[-300:]
            ),
        )


def main() -> int:
    wanted = set(sys.argv[1:])
    survivors = []
    baseline()
    print("baseline: green", flush=True)
    for m in MUTANTS:
        if wanted and m.id not in wanted:
            continue
        killed, secs, how = run(m)
        print(
            f"{m.id} {'KILLED ' if killed else 'SURVIVED'} {secs:5.1f}s  {m.bug}\n        {how}", flush=True
        )
        if not killed:
            survivors.append(m.id)
    print(f"\n{len(survivors)} surviving mutant(s){': ' + ', '.join(survivors) if survivors else ''}")
    return 1 if survivors else 0


if __name__ == "__main__":
    sys.exit(main())
