"""PLUTON pipeline steps. Each sample: FASTQ -> sorted BAM -> dedup BAM (+bai) -> NPZ -> prediction."""
from __future__ import annotations

import csv
import json
import logging
import re
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

from .config import Config
from .runner import PlutonError, Runner, resolve_tool

log = logging.getLogger("pluton")

FASTQ_RE = re.compile(r"\.(fastq|fq)(\.gz)?$", re.I)
TRISOMY_CHROMS = {"13": "T13", "18": "T18", "21": "T21"}
from .checks import BT2_SUFFIXES  # noqa: E402


def sample_name(fastq: Path) -> str:
    return FASTQ_RE.sub("", fastq.name)


def expand_inputs(paths: list[str]) -> list[Path]:
    """Accept files and/or directories; return a sorted, de-duplicated FASTQ list."""
    out: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            out += sorted(f for f in p.iterdir() if FASTQ_RE.search(f.name))
        elif p.is_file():
            out.append(p)
        else:
            raise PlutonError(f"input not found: {p}")
    seen, uniq = set(), []
    for f in out:
        if f.resolve() not in seen:
            seen.add(f.resolve())
            uniq.append(f)
    if not uniq:
        raise PlutonError("no FASTQ files found in the given inputs")
    names = [sample_name(f) for f in uniq]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        raise PlutonError(f"duplicate sample names (would overwrite each other): {', '.join(sorted(dup))}")
    return uniq


@dataclass
class SampleResult:
    sample: str
    status: str = "ok"
    mapped_reads: int | None = None
    gender: str | None = None
    aberrations: list[dict] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    npz: str | None = None
    prediction_prefix: str | None = None
    seconds: float = 0.0
    error: str | None = None


class Pipeline:
    def __init__(self, cfg: Config, outdir: Path, dry_run: bool = False, force: bool = False):
        self.cfg, self.outdir, self.force = cfg, outdir, force
        self.run = Runner(dry_run=dry_run, log_dir=outdir / "logs")
        self.dry = dry_run
        self.t = {n: resolve_tool(getattr(cfg, n), n if n != "wisecondorx" else "WisecondorX")
                  for n in ("bowtie2", "samtools", "wisecondorx", "fastqc", "multiqc", "java")}

    # ---------- validation ----------
    def need(self, *tools: str) -> None:
        missing = [t for t in tools if not self.t.get(t)]
        if missing and not self.dry:
            raise PlutonError("missing tools: " + ", ".join(missing) + "  (run `pluton doctor`)")

    def _bin(self, name: str) -> str:
        return self.t.get(name) or name  # dry-run falls back to the bare name

    def picard_jar(self) -> str | None:
        p = Path(self.cfg.picard_jar).expanduser() if self.cfg.picard_jar else None
        if p and p.is_dir():
            p = p / "picard.jar"
        return str(p) if p and p.is_file() else None

    def check_index(self) -> None:
        if self.dry:
            return
        if not self.cfg.index:
            raise PlutonError("no bowtie2 index set (use --index or `index` in the config)")
        have = [Path(self.cfg.index + s).is_file() or Path(self.cfg.index + s.replace("bt2", "bt2l")).is_file()
                for s in BT2_SUFFIXES]
        if not all(have):
            raise PlutonError(f"bowtie2 index incomplete or missing at prefix: {self.cfg.index}")

    def effective_dedup(self) -> str:
        mode = self.cfg.dedup
        if mode not in ("picard", "samtools", "none"):
            raise PlutonError(f"invalid dedup mode: {mode}")
        if mode == "picard" and not self.dry and not (self.picard_jar() and self.t.get("java")):
            raise PlutonError("dedup=picard needs java and picard_jar (or use --dedup samtools)")
        return mode

    # ---------- helpers ----------
    def _done(self, path: Path) -> bool:
        return (not self.force) and path.is_file() and path.stat().st_size > 0

    @staticmethod
    def _commit(tmp: Path, final: Path, dry: bool) -> None:
        if not dry:
            if not tmp.is_file():
                raise PlutonError(f"expected output was not produced: {tmp}")
            tmp.replace(final)

    # ---------- per-sample steps ----------
    def preprocess(self, fq: Path, wd: Path) -> tuple[Path, Path]:
        """FASTQ -> dedup sorted indexed BAM. Returns (bam, npz)."""
        c, name = self.cfg, sample_name(fq)
        wd.mkdir(parents=True, exist_ok=True)
        sorted_bam, final_bam, npz = wd / f"{name}.sorted.bam", wd / f"{name}.nodup.sorted.bam", wd / f"{name}.npz"
        if self._done(npz):
            log.info("[%s] NPZ exists, skipping preprocessing (use --force to redo)", name)
            return final_bam, npz

        # 1) align + coordinate-sort in one stream (replaces old steps 1,2,4,5; no multi-GB SAM files)
        if not self._done(sorted_bam):
            log.info("[%s] aligning with bowtie2 + sorting", name)
            tmp = wd / f"{name}.sorted.tmp.bam"
            self.run.pipe([self._bin("bowtie2"), "-x", c.index, "-U", str(fq), "-p", str(c.threads), "--no-unal"],
                          [self._bin("samtools"), "sort", "-@", str(c.threads), "-o", str(tmp), "-"],
                          f"{name}.align")
            self._commit(tmp, sorted_bam, self.dry)

        # 2) duplicate removal
        mode = self.effective_dedup()
        if not self._done(final_bam):
            log.info("[%s] removing duplicates (%s)", name, mode)
            tmp = wd / f"{name}.nodup.tmp.bam"
            if mode == "picard":
                self.run.run([self._bin("java"), "-jar", self.picard_jar() or "picard.jar", "MarkDuplicates",
                              "--REMOVE_DUPLICATES", "true", "-I", str(sorted_bam), "-O", str(tmp),
                              "-M", str(wd / f"{name}.dup_metrics.txt")], f"{name}.dedup")
            elif mode == "samtools":
                self.run.run([self._bin("samtools"), "markdup", "-r", "-@", str(c.threads),
                              str(sorted_bam), str(tmp)], f"{name}.dedup")
            else:
                self.run.run(["cp", str(sorted_bam), str(tmp)], f"{name}.dedup")
            self._commit(tmp, final_bam, self.dry)

        # 3) index
        if self.force or not Path(str(final_bam) + ".bai").is_file():
            self.run.run([self._bin("samtools"), "index", "-@", str(c.threads), str(final_bam)], f"{name}.index")

        # 4) BAM -> NPZ
        log.info("[%s] converting to NPZ", name)
        tmp = wd / f"{name}.tmp.npz"
        self.run.run([self._bin("wisecondorx"), "convert", str(final_bam), str(tmp),
                      "--binsize", str(c.binsize_convert)], f"{name}.convert")
        self._commit(tmp, npz, self.dry)

        if not c.keep_intermediates and not self.dry:
            sorted_bam.unlink(missing_ok=True)
        return final_bam, npz

    def mapped_reads(self, bam: Path) -> int | None:
        if self.dry:
            return None
        out = self.run.run([self._bin("samtools"), "view", "-c", "-F", "260", str(bam)], f"{bam.stem}.count", capture=True)
        return int(out.strip())

    def predict(self, npz: Path, ref: Path, wd: Path, name: str) -> tuple[str | None, str, list[dict]]:
        prefix = wd / name
        self.run.run([self._bin("wisecondorx"), "predict", str(npz), str(ref), str(prefix), "--bed", "--plot"],
                     f"{name}.predict")
        gout = self.run.run([self._bin("wisecondorx"), "gender", str(npz), str(ref)], f"{name}.gender", capture=True)
        gender = parse_gender(gout)
        return gender, str(prefix), parse_aberrations(Path(f"{prefix}_aberrations.bed"))

    # ---------- top-level modes ----------
    def analyze(self, fastqs: list[Path], reference: Path) -> list[SampleResult]:
        self.need("bowtie2", "samtools", "wisecondorx")
        self.check_index()
        if not self.dry and not reference.is_file():
            raise PlutonError(f"WisecondorX reference not found: {reference}")
        self.outdir.mkdir(parents=True, exist_ok=True)
        results = []
        for fq in fastqs:
            name, t0 = sample_name(fq), time.time()
            r = SampleResult(sample=name)
            try:
                bam, npz = self.preprocess(fq, self.outdir / "samples" / name)
                r.npz = str(npz)
                r.mapped_reads = self.mapped_reads(bam) if bam.is_file() else None
                if r.mapped_reads is not None and r.mapped_reads < self.cfg.min_reads:
                    r.flags.append(f"LOW_READS({r.mapped_reads:,} < {self.cfg.min_reads:,})")
                r.gender, r.prediction_prefix, r.aberrations = self.predict(npz, reference, self.outdir / "samples" / name, name)
                signal = False
                for ab in r.aberrations:
                    tag = TRISOMY_CHROMS.get(ab["chr"].lower().removeprefix("chr"))
                    if tag and ab["type"] == "gain":
                        signal = True
                        r.flags.append(f"{tag}_SIGNAL(chr{ab['chr'].lower().removeprefix('chr')} gain z={ab['zscore']:.1f})")
                if r.aberrations and not signal:
                    r.flags.append("OTHER_ABERRATIONS(review plots)")
                r.flags.append("FETAL_FRACTION_NOT_ASSESSED")
            except PlutonError as e:
                r.status, r.error = "failed", str(e)
                log.error("[%s] %s", name, e)
            r.seconds = round(time.time() - t0, 1)
            results.append(r)
        if not self.dry:
            write_summary(results, self.outdir)
        return results

    def build_reference(self, fastqs: list[Path], out_npz: Path) -> Path:
        self.need("bowtie2", "samtools", "wisecondorx")
        self.check_index()
        if len(fastqs) < self.cfg.min_reference_samples:
            log.warning("Only %d reference samples; WisecondorX recommends >= %d. Expect spurious "
                        "aberrations (the thesis saw them on chr12/16/20/22 with 23 samples).",
                        len(fastqs), self.cfg.min_reference_samples)
        npzs = []
        wd = self.outdir / "reference_samples"
        for fq in fastqs:
            _, npz = self.preprocess(fq, wd / sample_name(fq))
            npzs.append(str(npz))
        out_npz.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_npz.with_name(out_npz.stem + ".tmp.npz")
        self.run.run([self._bin("wisecondorx"), "newref", *npzs, str(tmp), "--nipt",
                      "--binsize", str(self.cfg.binsize_newref), "--cpus", str(self.cfg.threads)], "newref")
        self._commit(tmp, out_npz, self.dry)
        return out_npz

    def qc(self, fastqs: list[Path], multiqc: bool = True) -> Path:
        self.need("fastqc")
        qdir = self.outdir / "qc"
        qdir.mkdir(parents=True, exist_ok=True)
        self.run.run([self._bin("fastqc"), "-t", str(self.cfg.threads), "-o", str(qdir), *map(str, fastqs)], "fastqc")
        if multiqc:
            if self.t.get("multiqc") or self.dry:
                self.run.run([self._bin("multiqc"), str(qdir), "-o", str(qdir), "--force"], "multiqc")
            else:
                log.warning("multiqc not found; skipping aggregate report")
        return qdir


# ---------- parsers / reporting ----------
def parse_gender(text: str) -> str | None:
    m = re.findall(r"\b(male|female)\b", text.lower())
    return m[-1] if m else None


def parse_aberrations(bed: Path) -> list[dict]:
    if not bed.is_file():
        return []
    rows = []
    for line in bed.read_text().splitlines():
        f = line.split("\t")
        if len(f) < 6 or f[0].lower() in ("chr", "chrom"):
            continue
        try:
            rows.append({"chr": f[0], "start": int(float(f[1])), "end": int(float(f[2])),
                         "ratio": float(f[3]), "zscore": float(f[4]), "type": f[5].strip()})
        except ValueError:
            continue
    return rows


def write_summary(results: list[SampleResult], outdir: Path) -> None:
    with open(outdir / "summary.json", "w") as fh:
        json.dump([asdict(r) for r in results], fh, indent=2)
    with open(outdir / "summary.tsv", "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["sample", "status", "gender", "mapped_reads", "n_aberrations", "flags", "seconds"])
        for r in results:
            w.writerow([r.sample, r.status, r.gender or "", r.mapped_reads or "", len(r.aberrations),
                        ";".join(r.flags), r.seconds])
