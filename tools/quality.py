"""Run from the repository root with python -B -m tools.quality on Windows."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path
from time import perf_counter

from tools.windows_suite import ROOT, explorer_available


def output_folder(path):
    if path:
        result = path.resolve()
        result.mkdir(parents=True, exist_ok=False)
        return result
    base = None
    if os.environ.get("COMPUTERNAME", "").upper() == "CHORBS5080":
        base = Path("D:/CodexTemp/NotePop") / date.today().isoformat()
        base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="notepop-qa-", dir=base))


def verify_coverage(folder):
    ui, tray = [json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
                for name in ("desktop", "tray")]
    cases = ui["cases"] + tray["cases"]
    if not cases or sorted(cases) != ui["discovered"] or sorted(cases) != tray["discovered"]:
        raise AssertionError("The two Windows lanes must cover every discovered test exactly once")
    return len(cases)


def run(output, shell):
    summary: dict = {"python": sys.version.split()[0], "shell": shell, "status": "running", "steps": {}}
    start = perf_counter()

    def save():
        summary["seconds"] = round(perf_counter() - start, 2)
        (output / "quality.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    def stage(label, *args, timeout=600):
        print(f"\n=== {label} ===", flush=True)
        before = perf_counter()
        scratch = output / "sandbox" / label
        scratch.mkdir(parents=True)
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
               "PYINSTALLER_CONFIG_DIR": str(scratch / "pyinstaller")}
        for key, part in (("TEMP", "temp"), ("TMP", "temp"), ("TMPDIR", "temp"),
                          ("APPDATA", "roaming"), ("LOCALAPPDATA", "local")):
            path = scratch / part
            path.mkdir(exist_ok=True)
            env[key] = str(path)
        command = [sys.executable, "-B", "-u", "-m", *map(str, args)]
        summary["status"] = f"running: {label}"
        save()
        try:
            with (output / f"{label}.log").open("wb") as log:
                result = subprocess.run(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log,
                                        stderr=subprocess.STDOUT, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired):
            summary["status"] = f"failed: {label}"
            save()
            raise
        seconds = round(perf_counter() - before, 2)
        summary["steps"][label] = {"seconds": seconds, "exit": result.returncode}
        summary["status"] = f"failed: {label}" if result.returncode else f"passed: {label}"
        save()
        content = (output / f"{label}.log").read_text(encoding="utf-8", errors="replace")
        print("\n".join(content.splitlines()[-(75 if result.returncode else 6):]), flush=True)
        result.check_returncode()
        print(f"PASS {label} ({seconds:.2f}s)", flush=True)

    print(f"Output: {output}\nExplorer verification: {shell}", flush=True)
    stage("lint", "ruff", "check", "--isolated", "--target-version", "py313", "--no-cache",
          "--select", "E4,E7,E9,F,I", ".")
    sources = sorted(p.name for p in ROOT.glob("*.py"))
    stage("types", "mypy", "--check-untyped-defs", "--show-error-codes", "--no-incremental",
          "--cache-dir", os.devnull, *sources, "tools", "previews")
    for lane in ("desktop", "tray"):
        stage(lane, "tools.windows_suite", lane, shell, output, timeout=1200)
    try:
        summary["tests_passed"] = verify_coverage(output)
    except (ValueError, OSError, KeyError, AssertionError):
        summary["status"] = "failed: test coverage"
        save()
        raise
    print(f'Passed all {summary["tests_passed"]} tests. No skips or duplicates.', flush=True)
    for lane in ("gallery", "performance"):
        stage(lane, "tools.windows_suite", lane, shell, output)
    stage("build", "PyInstaller", "--clean", "--noconfirm", "--distpath", output / "dist",
          "--workpath", output / "work", "NotePop.spec")
    stage("smoke", "tools.smoke_exe", output / "dist" / "NotePop.exe", shell, output / "smoke-profile", timeout=180)
    summary["status"] = "passed"
    save()
    print(f'Quality checks passed in {summary["seconds"]}s. Tray mode: {shell}. Results: {output}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="New folder for logs, metrics and an isolated build")
    parser.add_argument("--require-shell", action="store_true", help="Fail instead of simulating a missing Explorer")
    args = parser.parse_args()
    if sys.platform != "win32" or sys.maxsize < 2**32:
        parser.error("Requires 64-bit Windows Python and Tk")
    if not __debug__:
        parser.error("Optimized Python disables assertions")
    shell = "native" if explorer_available() else "simulated"
    if args.require_shell and shell != "native":
        parser.error("Explorer was not found in this Windows session")
    run(output_folder(args.output), shell)


if __name__ == "__main__":
    main()
