"""Subprocess helpers: tool resolution, logged execution, dry-run, pipefail pipelines."""
from __future__ import annotations

import logging
import shlex
import shutil
import subprocess
from pathlib import Path

log = logging.getLogger("pluton")


class PlutonError(RuntimeError):
    """A pipeline step failed or an input is invalid."""


def resolve_tool(spec: str, exe: str | None = None) -> str | None:
    """Return an executable path for `spec`, which may be a name, a file, or a directory."""
    if not spec:
        return None
    p = Path(spec).expanduser()
    if p.is_dir():
        cand = p / (exe or p.name)
        return str(cand) if cand.is_file() else None
    if p.is_file():
        return str(p)
    return shutil.which(spec)


class Runner:
    def __init__(self, dry_run: bool = False, log_dir: Path | None = None):
        self.dry_run = dry_run
        self.log_dir = log_dir
        if log_dir and not dry_run:
            log_dir.mkdir(parents=True, exist_ok=True)

    def _logfile(self, tag: str):
        if self.log_dir and not self.dry_run:
            return open(self.log_dir / f"{tag}.log", "ab")
        return None

    def run(self, cmd: list[str], tag: str, capture: bool = False) -> str:
        pretty = " ".join(shlex.quote(c) for c in cmd)
        log.debug("$ %s", pretty)
        if self.dry_run:
            print(f"[dry-run] {pretty}")
            return ""
        lf = self._logfile(tag)
        try:
            if lf:
                lf.write(f"$ {pretty}\n".encode())
                lf.flush()
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if lf:
                lf.write(proc.stdout + proc.stderr)
        finally:
            if lf:
                lf.close()
        if proc.returncode != 0:
            tail = proc.stderr.decode(errors="replace").strip().splitlines()[-5:]
            raise PlutonError(f"{tag} failed (exit {proc.returncode}): {pretty}\n  " + "\n  ".join(tail))
        return proc.stdout.decode(errors="replace") if capture else ""

    def pipe(self, first: list[str], second: list[str], tag: str) -> None:
        """first | second, failing if EITHER side fails (shell `set -o pipefail` semantics)."""
        pretty = f"{' '.join(shlex.quote(c) for c in first)} | {' '.join(shlex.quote(c) for c in second)}"
        log.debug("$ %s", pretty)
        if self.dry_run:
            print(f"[dry-run] {pretty}")
            return
        lf = self._logfile(tag)
        try:
            if lf:
                lf.write(f"$ {pretty}\n".encode())
                lf.flush()
            p1 = subprocess.Popen(first, stdout=subprocess.PIPE, stderr=lf or subprocess.DEVNULL)
            p2 = subprocess.Popen(second, stdin=p1.stdout, stderr=lf or subprocess.DEVNULL)
            p1.stdout.close()  # type: ignore[union-attr]
            rc2 = p2.wait()
            rc1 = p1.wait()
        finally:
            if lf:
                lf.close()
        if rc1 or rc2:
            raise PlutonError(f"{tag} failed (exit {rc1}/{rc2}): {pretty} -- see {self.log_dir}/{tag}.log")
