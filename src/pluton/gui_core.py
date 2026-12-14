"""GUI logic that needs no display: branding, command building, results parsing, OS helpers.

Everything the GUI does goes through the same CLI (`python -m pluton.cli ...`), so a GUI run and
a command-line run with the same settings give the same results.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .pipeline import sample_name

# ── Branding: edit these to change the text/links shown in the window ──────────────────
TITLE = "PLUTON"
SUBTITLE = "cross-PLatform aUtomated TOol for NIPT"
LAB_NAME = "Epigen BioInfo Lab"
DEPARTMENT = "Department of Genetic Engineering and Biotechnology"
UNIVERSITY = "University of Dhaka"
LAB_URL = "https://www.epigen-bioinfolab.com/"
GITHUB_URL = "https://github.com/epigen-bioinfolab/PLUTON"
LAB_LOGO = "lab_logo.png"          # files live in src/pluton/assets/
TOOL_LOGO = "pluton_logo.png"
DISCLAIMER = "Research use only. Results are screening-level signals, not a diagnosis."

# ── Colours ────────────────────────────────────────────────────────────────────────────
BG = "#F7F4ED"        # off-white window background
CARD = "#FCFBF8"
BORDER = "#DDD8CB"
TEXT = "#1B1B1B"
MUTED = "#6B675E"
BLACK = "#111111"
BLACK_HOVER = "#3A3A3A"
CRIMSON = "#DC143C"
CRIMSON_HOVER = "#AE102F"
DISABLED = "#A9A59B"

# ── Text size (readability matters: many users are clinicians) ────────────────────────
FONT_SIZE_DEFAULT = 13      # points; the old default was 10. Users can change it with the A- / A+ buttons.
FONT_SIZE_MIN = 11
FONT_SIZE_MAX = 22

FASTQ_SUFFIXES = (".fastq", ".fq", ".fastq.gz", ".fq.gz")

MODES = {
    "analyze": ("Analyze samples", "Run Analysis"),
    "reference": ("Build reference", "Build Reference"),
    "qc": ("Quality check only", "Run QC"),
}


def asset_path(name: str) -> Path:
    return Path(__file__).resolve().parent / "assets" / name


def build_command(mode: str, inputs: list[str], outdir: str, *, reference: str | None = None,
                  threads: int | None = None, dedup: str | None = None, qc: bool = False,
                  force: bool = False, index: str | None = None) -> list[str]:
    """The exact CLI invocation for a GUI action."""
    if mode not in MODES:
        raise ValueError(f"unknown mode: {mode}")
    cmd = [sys.executable, "-u", "-m", "pluton.cli", {"analyze": "run", "reference": "reference", "qc": "qc"}[mode],
           *inputs, "-o", outdir]
    if threads:
        cmd += ["-t", str(threads)]
    if mode != "qc":
        if dedup:
            cmd += ["--dedup", dedup]
        if index:
            cmd += ["--index", index]
        if force:
            cmd.append("--force")
    if mode == "analyze":
        if reference:
            cmd += ["-r", reference]
        if qc:
            cmd.append("--qc")
    return cmd


def doctor_command(reference: str | None = None) -> list[str]:
    cmd = [sys.executable, "-u", "-m", "pluton.cli", "doctor"]
    if reference:
        cmd += ["--reference", reference]
    return cmd


def child_env() -> dict[str, str]:
    """Environment for the CLI subprocess: this Python's bin folder first on PATH so bowtie2/samtools/... resolve."""
    env = os.environ.copy()
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    env["PYTHONUNBUFFERED"] = "1"
    return env


def read_summary(outdir: str) -> list[dict]:
    f = Path(outdir) / "summary.json"
    if not f.is_file():
        return []
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return []


def row_style(sample: dict) -> str:
    """'signal' for T13/T18/T21 flags, 'failed' for failed samples, else 'normal'."""
    if sample.get("status") != "ok":
        return "failed"
    if any("_SIGNAL" in f for f in sample.get("flags", [])):
        return "signal"
    return "normal"


def aberration_lines(sample: dict) -> list[str]:
    """Human-readable aberration list; '>>' marks chr13/18/21 (same convention as run_test.sh)."""
    out = []
    for ab in sample.get("aberrations", []):
        chrom = str(ab.get("chr", "")).lower().removeprefix("chr")
        mark = ">>" if chrom in ("13", "18", "21") else "  "
        out.append(f"{mark} chr{chrom:<3} {ab['start'] / 1e6:.1f}-{ab['end'] / 1e6:.1f}Mb  "
                   f"{ab['ratio']:+.3f}  z{ab['zscore']:+.1f}  {ab['type']}")
    return out


def open_path(path: str) -> None:
    """Open a file or folder with the OS default application."""
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ── Inputs ─────────────────────────────────────────────────────────────────────────────
def is_fastq(name: str) -> bool:
    return name.lower().endswith(FASTQ_SUFFIXES)


def find_fastqs(folder: str, recursive: bool = False) -> list[str]:
    """FASTQ files (.fastq .fq .fastq.gz .fq.gz, any letter case) in a folder, sorted by name."""
    root = Path(folder)
    if not root.is_dir():
        return []
    it = root.rglob("*") if recursive else root.iterdir()
    return sorted(str(p) for p in it if p.is_file() and is_fastq(p.name))


def duplicate_sample_names(files: list[str]) -> list[str]:
    """Sample names that more than one file would produce (they would overwrite each other)."""
    names = [sample_name(Path(f)) for f in files]
    return sorted({n for n in names if names.count(n) > 1})


# ── Output folder ──────────────────────────────────────────────────────────────────────
def valid_folder_name(name: str) -> str | None:
    """None if `name` is fine as a new folder name, otherwise a message saying why not."""
    name = name.strip()
    if not name:
        return "Please type a name for the new folder."
    if name in (".", ".."):
        return "That is not a valid folder name."
    if re.search(r'[\\/:*?"<>|\x00]', name):
        return 'The name cannot contain  / \\ : * ? " < > |'
    return None


def existing_results(outdir: str, mode: str, files: list[str]) -> list[str]:
    """Samples that already have a converted .npz in the output folder (a re-run would reuse them)."""
    sub = "reference_samples" if mode == "reference" else "samples"
    done = []
    for f in files:
        n = sample_name(Path(f))
        if (Path(outdir) / sub / n / f"{n}.npz").is_file():
            done.append(n)
    return done


# ── Remembered settings ────────────────────────────────────────────────────────────────
def prefs_path() -> Path:
    return Path(os.environ.get("PLUTON_GUI_PREFS", "") or Path.home() / ".config" / "pluton" / "gui.json")


def load_prefs() -> dict:
    try:
        return json.loads(prefs_path().read_text())
    except (OSError, ValueError):
        return {}


def save_prefs(prefs: dict) -> None:
    try:
        p = prefs_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(prefs, indent=2))
    except OSError:
        pass


def clamp_font_size(n) -> int:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return FONT_SIZE_DEFAULT
    return max(FONT_SIZE_MIN, min(FONT_SIZE_MAX, n))
