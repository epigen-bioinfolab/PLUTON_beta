"""Validation of the genome index and the WisecondorX reference (used by `doctor`, `check-index`, `run`, install.sh)."""
from __future__ import annotations

import shutil
import subprocess
import zipfile
from pathlib import Path

HG38_CHR1_LENGTH = 248_956_422          # chr1 in GRCh38/hg38 (hg19 is 249,250,621)
BT2_SUFFIXES = (".1.bt2", ".2.bt2", ".3.bt2", ".4.bt2", ".rev.1.bt2", ".rev.2.bt2")


def _bt2_file(prefix: str, suffix: str) -> Path | None:
    for s in (suffix, suffix.replace("bt2", "bt2l")):
        p = Path(prefix + s)
        if p.is_file():
            return p
    return None


def find_index(directory: str | Path) -> str | None:
    """Return the prefix of a bowtie2 index found in `directory` (searching subfolders), else None."""
    d = Path(directory).expanduser()
    if not d.is_dir():
        return None
    hits = sorted(p for p in d.rglob("*") if p.is_file()
                  and (p.name.endswith(".1.bt2") or p.name.endswith(".1.bt2l")) and ".rev." not in p.name)
    if not hits:
        return None
    name = hits[0].name
    return str(hits[0])[: -len(".1.bt2l" if name.endswith("l") else ".1.bt2")]


def inspect_tool_for(bowtie2: str | None) -> str | None:
    """Locate bowtie2-inspect next to the bowtie2 executable, or on PATH."""
    if bowtie2:
        sibling = Path(bowtie2).parent / "bowtie2-inspect"
        if sibling.is_file():
            return str(sibling)
    return shutil.which("bowtie2-inspect")


def _sequences(prefix: str, inspect: str) -> list[tuple[str, int]]:
    proc = subprocess.run([inspect, "-s", prefix], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or "bowtie2-inspect failed").strip().splitlines()[-1])
    seqs = []
    for line in proc.stdout.splitlines():
        f = line.split("\t")
        if f[0].startswith("Sequence-") and len(f) >= 3:
            seqs.append((f[1].split()[0], int(f[2])))
    return seqs


def check_index(prefix: str, bowtie2: str | None = None, strict: bool = True) -> tuple[bool, list[str]]:
    """Verify a bowtie2 index. Returns (ok, messages).

    1. all six index files exist and are non-empty            (right files)
    2. bowtie2-inspect can read it                            (not truncated/corrupt)
    3. strict: chr1 is exactly 248,956,422 bp                 (it is hg38, not hg19/other)
    """
    msgs: list[str] = []
    if not prefix:
        return False, ["no index prefix set"]
    missing = []
    for s in BT2_SUFFIXES:
        f = _bt2_file(prefix, s)
        if f is None or f.stat().st_size == 0:
            missing.append(Path(prefix + s).name + (" (empty)" if f else ""))
    if missing:
        return False, [f"index incomplete at {prefix}: missing/empty: {', '.join(missing)}"]
    msgs.append("all 6 index files present")

    insp = inspect_tool_for(bowtie2)
    if not insp:
        msgs.append("bowtie2-inspect not found; contents not verified")
        return True, msgs
    try:
        seqs = _sequences(prefix, insp)
    except (RuntimeError, ValueError, OSError) as e:
        return False, msgs + [f"index cannot be read (truncated or corrupt?): {e}"]
    if not seqs:
        return False, msgs + ["index contains no sequences"]
    total = sum(n for _, n in seqs)
    msgs.append(f"{len(seqs)} sequences, {total:,} bp")
    chr1 = next((n for name, n in seqs if name in ("chr1", "1")), None)
    if strict:
        if chr1 is None:
            return False, msgs + ["no chromosome 'chr1'/'1' in the index; this does not look like a human genome"]
        if chr1 != HG38_CHR1_LENGTH:
            return False, msgs + [f"chr1 is {chr1:,} bp but hg38 chr1 is {HG38_CHR1_LENGTH:,} bp "
                                  "(wrong assembly, e.g. hg19?)"]
        msgs.append("chr1 length matches hg38")
    return True, msgs


def resolve_reference(path: str) -> str | None:
    """Existing file -> itself. Else, if its folder holds exactly one .npz, use that. Else None."""
    if not path:
        return None
    p = Path(path).expanduser()
    if p.is_file():
        return str(p)
    if p.parent.is_dir():
        npz = sorted(p.parent.glob("*.npz"))
        if len(npz) == 1:
            return str(npz[0])
    return None


def check_reference(path: str) -> tuple[bool, str]:
    """Structural check of a WisecondorX reference (.npz is a zip of .npy members; no numpy needed)."""
    p = Path(path)
    if not p.is_file():
        return False, f"not found: {path}"
    if not zipfile.is_zipfile(p):
        return False, "not a valid .npz file (is the download corrupt or incomplete?)"
    with zipfile.ZipFile(p) as z:
        names = {n[:-4] if n.endswith(".npy") else n for n in z.namelist()}
    mb = p.stat().st_size / 1e6
    if "sample" in names:
        return False, ("this is a SAMPLE .npz (output of `convert`), not a reference "
                       "(a reference comes from `newref`)")
    if "is_nipt" not in names or "binsize" not in names:
        return False, "does not look like a WisecondorX reference (missing is_nipt/binsize)"
    return True, f"WisecondorX reference, {mb:.1f} MB"
