"""Command-line interface for PLUTON."""
from __future__ import annotations

import argparse
import logging
import platform
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import __version__
from .config import Config
from . import checks
from .pipeline import Pipeline, expand_inputs
from .runner import PlutonError, resolve_tool

log = logging.getLogger("pluton")

DISCLAIMER = ("PLUTON is a research tool. Results are screening-level signals, not diagnoses; "
              "positive findings need confirmatory testing and genetic counselling.")


def common(p: argparse.ArgumentParser) -> None:
    p.add_argument("-c", "--config", help="TOML config (default: ./pluton.toml or ~/.config/pluton/config.toml)")
    p.add_argument("-t", "--threads", type=int, help="threads for aligner/samtools/WisecondorX")
    p.add_argument("--index", help="bowtie2 index prefix (e.g. data/hg38index)")
    p.add_argument("--dedup", choices=["picard", "samtools", "none"], help="duplicate-removal method")
    p.add_argument("--keep-intermediates", action="store_true", default=None, help="keep sorted pre-dedup BAMs")
    p.add_argument("--dry-run", action="store_true", help="print commands without running them")
    p.add_argument("--force", action="store_true", help="redo steps even if outputs already exist")
    p.add_argument("-v", "--verbose", action="count", default=0)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="pluton", description="PLUTON: automated NIPT analysis (FASTQ -> fetal sex + aneuploidy).",
                                 epilog=DISCLAIMER)
    ap.add_argument("--version", action="version", version=f"pluton {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<command>")

    p = sub.add_parser("init", help="write a starter config file")
    p.add_argument("-o", "--output", default="pluton.toml")
    p.add_argument("--force", action="store_true")

    p = sub.add_parser("doctor", help="check that tools, index and reference are usable")
    common(p)
    p.add_argument("--reference", help="WisecondorX reference .npz")

    p = sub.add_parser("gui", help="open the graphical interface")
    p.add_argument("-c", "--config", help="TOML config file")

    p = sub.add_parser("check-index", help="verify a bowtie2 genome index (files, readable, hg38)")
    p.add_argument("path", help="index prefix, or a folder containing an index")
    p.add_argument("--loose", action="store_true", help="only check files/readability, not that it is hg38")
    p.add_argument("-c", "--config")

    p = sub.add_parser("qc", help="FastQC (+MultiQC) on FASTQ files")
    common(p)
    p.add_argument("inputs", nargs="+", help="FASTQ files and/or directories")
    p.add_argument("-o", "--outdir", default="pluton_results")
    p.add_argument("--no-multiqc", action="store_true")

    p = sub.add_parser("run", help="analyse query samples: align, dedup, convert, predict, sex")
    common(p)
    p.add_argument("inputs", nargs="+", help="FASTQ files and/or directories")
    p.add_argument("-r", "--reference", help="WisecondorX reference .npz (optional: defaults to the 'reference' "
                   "path in the config, i.e. reference/reference_dnasolution.npz in the PLUTON source folder)")
    p.add_argument("-o", "--outdir", default="pluton_results")
    p.add_argument("--qc", action="store_true", help="run FastQC/MultiQC first")

    p = sub.add_parser("reference", help="build a WisecondorX reference from euploid control FASTQs")
    common(p)
    p.add_argument("inputs", nargs="+", help="control FASTQ files and/or directories")
    p.add_argument("-o", "--outdir", default="pluton_reference")
    p.add_argument("--out-npz", default=None, help="reference file to write (default: <outdir>/reference.npz)")
    return ap


def start_run_log(args, cfg: Config, outdir: Path) -> Path | None:
    """Write everything PLUTON logs during qc/run/reference to <outdir>/logs/pluton_<cmd>_<timestamp>.log.

    Used by both the CLI and the GUI (the GUI runs this same CLI). Skipped on --dry-run.
    The file also records the commands executed (DEBUG level) even without -v; the console is unchanged.
    """
    if getattr(args, "dry_run", False):
        return None
    try:
        logdir = outdir / "logs"
        logdir.mkdir(parents=True, exist_ok=True)
        path = logdir / f"pluton_{args.cmd}_{datetime.now():%Y%m%d_%H%M%S}.log"
        handler = logging.FileHandler(path, encoding="utf-8")
    except OSError as e:
        print(f"warning: could not create the analysis log file: {e}", file=sys.stderr)
        return None
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
    log.setLevel(logging.DEBUG)           # the file gets DEBUG; console handlers keep their own level (see main)
    log.addHandler(handler)

    log.info("=" * 70)
    log.info("PLUTON %s  |  command: %s", __version__, args.cmd)
    log.info("started : %s", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    log.info("host    : %s, Python %s", platform.platform(), platform.python_version())
    log.info("cmdline : %s", " ".join(sys.argv))
    log.info("config  : %s", cfg.source or "(none; defaults)")
    log.info("outdir  : %s", outdir.resolve())
    log.info("settings: threads=%s dedup=%s index=%s reference=%s binsize_convert=%s min_reads=%s",
             cfg.threads, cfg.dedup, cfg.index or "-", cfg.reference or "-", cfg.binsize_convert, cfg.min_reads)
    for name, exe in [("bowtie2", "bowtie2"), ("samtools", "samtools"), ("WisecondorX", "WisecondorX")]:
        spec = getattr(cfg, name.lower())
        log.info("tool    : %-12s %s", name, resolve_tool(spec, exe) or "(not found)")
    log.info("=" * 70)
    log.info("analysis log: %s", path)
    return path


def resolve_index(cfg: Config) -> None:
    """Use cfg.index if its files are there; otherwise look inside cfg.genome_dir (e.g. <source>/ref_genome)."""
    if cfg.index and all(checks._bt2_file(cfg.index, s) for s in checks.BT2_SUFFIXES):
        return
    found = checks.find_index(cfg.genome_dir) if cfg.genome_dir else None
    if found:
        log.info("using index found in %s: %s", cfg.genome_dir, found)
        cfg.index = found


def resolve_and_check_reference(cfg: Config) -> Path:
    ref = checks.resolve_reference(cfg.reference)
    if not ref:
        raise PlutonError(
            f"no WisecondorX reference found (looked for: {cfg.reference or 'nothing configured'}).\n"
            "  Put reference_dnasolution.npz in the 'reference/' folder of the PLUTON source folder, "
            "or pass one with -r FILE.")
    good, msg = checks.check_reference(ref)
    if not good:
        raise PlutonError(f"reference {ref}: {msg}")
    log.info("reference: %s (%s)", ref, msg)
    return Path(ref)


def doctor(cfg: Config, reference: str | None) -> int:
    ok = True

    def row(label, status, detail=""):
        print(f"  [{'ok' if status else 'MISSING':>7}] {label:<12} {detail}")

    for name, exe in [("bowtie2", "bowtie2"), ("samtools", "samtools"), ("wisecondorx", "WisecondorX"),
                      ("fastqc", "fastqc"), ("multiqc", "multiqc"), ("java", "java")]:
        path = resolve_tool(getattr(cfg, name), exe)
        optional = name in ("fastqc", "multiqc") or (name == "java" and cfg.dedup != "picard")
        row(name + ("*" if optional else ""), bool(path), path or "(not found)")
        ok &= bool(path) or optional
    if cfg.dedup == "picard":
        jar = cfg.picard_jar and (Path(cfg.picard_jar) / "picard.jar" if Path(cfg.picard_jar).is_dir() else Path(cfg.picard_jar))
        good = bool(jar) and Path(jar).is_file()
        row("picard.jar", good, str(jar or "(set picard_jar, or use --dedup samtools)"))
        ok &= good

    # genome index: files present, readable, and really hg38
    resolve_index(cfg)
    if cfg.index:
        idx_ok, msgs = checks.check_index(cfg.index, resolve_tool(cfg.bowtie2, "bowtie2"), strict=True)
        row("bt2 index", idx_ok, cfg.index)
        for m in msgs:
            print(f"{'':<14}- {m}")
    else:
        idx_ok = False
        row("bt2 index", False, "(none found; run ./install.sh, or put the index in "
            f"{cfg.genome_dir or 'ref_genome/'})")
    ok &= idx_ok

    # reference: configured default or --reference
    ref_cfg = reference or cfg.reference
    ref = checks.resolve_reference(ref_cfg) if ref_cfg else None
    if ref:
        ref_ok, msg = checks.check_reference(ref)
        row("reference", ref_ok, f"{ref}  ({msg})")
        ok &= ref_ok
    else:
        row("reference*", False, f"{ref_cfg or '(not set)'}  <- add reference_dnasolution.npz there, or use -r FILE")

    rscript = resolve_tool("Rscript", "Rscript")
    r_ok = False
    if rscript:
        r_ok = subprocess.run([rscript, "-e", "library(DNAcopy); library(jsonlite)"],
                              capture_output=True).returncode == 0
    row("R DNAcopy", r_ok, rscript if r_ok else "(Rscript or DNAcopy/jsonlite missing; WisecondorX predict will fail)")
    ok &= r_ok
    try:
        import tkinter  # noqa: F401
        row("tkinter*", True, "GUI available (`pluton gui`)")
    except Exception:
        row("tkinter*", False, "GUI unavailable in this Python (the CLI is unaffected)")
    try:
        from .fonts import FONT_DIR
        n_fonts = len(list(FONT_DIR.glob("*.ttf")))
    except Exception:
        n_fonts = 0
    row("fonts*", n_fonts > 0, f"{n_fonts} bundled font file(s)" if n_fonts else
        "no bundled fonts found; the GUI uses a system font (check package-data in pyproject.toml)")
    print(f"\n  config: {cfg.source or '(none; defaults)'}")
    print("  * optional for some commands (a missing reference only matters for `run`)")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    console_level = logging.DEBUG if getattr(args, "verbose", 0) else logging.INFO
    logging.basicConfig(level=console_level,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    for h in logging.getLogger().handlers:      # keep the console at its level; the log file records DEBUG too
        h.setLevel(console_level)
    t_start = time.time()
    try:
        if args.cmd == "init":
            out = Path(args.output)
            if out.exists() and not args.force:
                raise PlutonError(f"{out} exists (use --force to overwrite)")
            out.write_text(Config().to_toml())
            print(f"wrote {out}")
            return 0

        if args.cmd == "gui":
            try:
                from .gui import launch
            except ImportError as e:
                raise PlutonError(f"the GUI needs Python's tkinter, which is missing here ({e}). "
                                  "Re-run ./install.sh (its environment includes it) or use the CLI.")
            return launch(args.config)

        if args.cmd == "check-index":
            cfg = Config.load(getattr(args, "config", None))
            target = args.path
            prefix = checks.find_index(target) if Path(target).is_dir() else target
            if not prefix:
                print(f"  no bowtie2 index found in {target}")
                return 1
            good, msgs = checks.check_index(prefix, resolve_tool(cfg.bowtie2, "bowtie2"), strict=not args.loose)
            print(f"  index: {prefix}")
            for m in msgs:
                print(f"    - {m}")
            return 0 if good else 1

        cfg = Config.load(args.config)
        cfg.override(threads=args.threads, index=args.index, dedup=args.dedup,
                     keep_intermediates=args.keep_intermediates,
                     reference=getattr(args, "reference", None))
        if args.cmd == "doctor":
            return doctor(cfg, getattr(args, "reference", None))

        resolve_index(cfg)
        outdir = Path(args.outdir)
        start_run_log(args, cfg, outdir)          # analysis log file (CLI and GUI)
        pipe = Pipeline(cfg, outdir, dry_run=args.dry_run, force=args.force)
        fastqs = expand_inputs(args.inputs)
        log.info("%d FASTQ file(s)", len(fastqs))
        for f in fastqs:
            log.debug("input: %s", f)

        if args.cmd == "qc":
            qdir = pipe.qc(fastqs, multiqc=not args.no_multiqc)
            print("\nDry run finished; nothing was executed." if args.dry_run
                  else f"\nQuality check finished. Reports are in: {qdir}")
            log.info("Quality check finished in %.1f s. Reports: %s", time.time() - t_start, qdir)
            return 0
        if args.cmd == "reference":
            out = Path(args.out_npz) if args.out_npz else outdir / "reference.npz"
            pipe.build_reference(fastqs, out)
            print("\nDry run finished; nothing was executed." if args.dry_run
                  else f"\nReference building finished. Reference saved as: {out}")
            log.info("Reference building finished in %.1f s. Reference: %s", time.time() - t_start, out)
            return 0
        if args.cmd == "run":
            reference = resolve_and_check_reference(cfg)
            if args.qc:
                pipe.qc(fastqs)
            results = pipe.analyze(fastqs, reference)
            print("\nsample\tstatus\tgender\taberrations\tflags")
            log.info("RESULTS (sample | status | gender | mapped_reads | aberrations | flags | seconds)")
            for r in results:
                print(f"{r.sample}\t{r.status}\t{r.gender or '-'}\t{len(r.aberrations)}\t{'; '.join(r.flags) or '-'}")
                log.info("  %s | %s | %s | %s | %d | %s | %.1fs", r.sample, r.status, r.gender or "-",
                         f"{r.mapped_reads:,}" if r.mapped_reads is not None else "-", len(r.aberrations),
                         "; ".join(r.flags) or "-", r.seconds)
                for ab in r.aberrations:
                    log.info("      aberration chr%s:%s-%s ratio=%+.3f z=%+.1f %s",
                             str(ab["chr"]).lower().removeprefix("chr"), ab["start"], ab["end"],
                             ab["ratio"], ab["zscore"], ab["type"])
                if r.error:
                    log.info("      error: %s", r.error)
            print(f"\n{DISCLAIMER}")
            log.info(DISCLAIMER)
            failed = [r for r in results if r.status != "ok"]
            if args.dry_run:
                print("\nDry run finished; nothing was executed.")
            elif failed:
                print(f"\nAnalysis finished with problems: {len(failed)} of {len(results)} sample(s) failed. "
                      f"See the logs in {outdir / 'logs'}")
                log.info("Analysis finished with problems in %.1f s: %d of %d sample(s) failed.",
                         time.time() - t_start, len(failed), len(results))
            else:
                print(f"\nAnalysis finished. Results are in: {outdir}")
                log.info("Analysis finished in %.1f s. Results: %s", time.time() - t_start, outdir)
            return 1 if failed else 0
    except (PlutonError, FileNotFoundError, ValueError) as e:
        log.error("%s", e)
        return 2
    except KeyboardInterrupt:
        log.warning("interrupted by user")
        return 130
    except Exception:
        log.exception("unexpected error")        # lands in the log file too, with traceback
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
