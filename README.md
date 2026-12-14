# PLUTON

**P**L**U**TON: cross-**PL**atform a**U**tomated **TO**ol for **N**IPT

[![License: LGPL v3](https://img.shields.io/badge/License-LGPL_v3-blue.svg)](https://www.gnu.org/licenses/lgpl-3.0)
![Python](https://img.shields.io/badge/Python-3.9%2B-blue)
![Platform](https://img.shields.io/badge/Platform-Linux%20%7C%20macOS%20%7C%20Windows%20(WSL2)-lightgrey)
![Version](https://img.shields.io/badge/version-1.1.0-crimson)

> **Research use only.** PLUTON produces screening-level signals, not diagnoses. Positive findings need confirmatory testing and genetic counselling.

## Overview

PLUTON is an automated pipeline for **non-invasive prenatal testing (NIPT)** data analysis. It takes raw cell-free DNA sequencing reads (FASTQ) and returns the predicted **fetal sex** and any **chromosomal copy-number aberrations**, with special flags for trisomy 13, 18 and 21. It chains the following well-established tools into one reproducible workflow, so no bioinformatics expertise is needed to run it:

| Step | Tool | What it does |
|---|---|---|
| Quality check | FastQC, MultiQC | Per-file and aggregate read-quality reports (optional) |
| Alignment | Bowtie 2 | Aligns reads to the hg38 reference genome |
| Sorting / indexing | SAMtools | Coordinate-sorts and indexes the alignments |
| Duplicate removal | Picard `MarkDuplicates` (or `samtools markdup`) | Removes PCR duplicates |
| Aneuploidy and sex prediction | WisecondorX | Converts BAM to NPZ, then predicts copy-number changes and fetal sex against a reference |

PLUTON comes as a **Command-Line Interface (CLI)** for scripting and servers, and a **Graphical User Interface (GUI)** for routine use. The GUI runs the same CLI underneath, so a GUI run and a command-line run with the same settings give the same results.

PLUTON was developed at the **Epigen BioInfo Lab**, Department of Genetic Engineering and Biotechnology, University of Dhaka, as part of an MS thesis (see [Background and validation](#background-and-validation)).

## Features

- **One-command analysis:** `pluton run sample.fastq -o results`
- **Self-contained installer and uninstaller:** one script sets up every tool in an isolated environment, downloads Picard and the hg38 index, and verifies them. Your system Python is not touched, and `uninstall.sh` removes it all cleanly.
- **Setup checker (`pluton doctor`):** verifies tools, genome index (including that it is really hg38) and reference before you start
- **Build your own reference** from euploid control FASTQs (`pluton reference`)
- **Resumable:** finished steps are skipped on re-run; `--force` redoes them
- **Dry-run mode** prints every command without running anything
- **Per-sample failure isolation:** one bad sample does not stop the batch
- **Automatic flags:** T13 / T18 / T21 signals, low read count, other aberrations
- **Complete run log** saved for every analysis, for both CLI and GUI
- **Desktop GUI** with adjustable text size, progress, cancel button, and a results table

## System Requirements

| Requirement | Details |
|---|---|
| Operating system | Linux or macOS (x86_64 or ARM). **Windows:** use WSL2 (Ubuntu) |
| Python | Provided by the installer (a private Python 3.10 environment) |
| Memory | 4 GB RAM minimum (the original validation ran on an 8 GB workstation, using about half) |
| Disk space | ~12 GB free if the genome index must be downloaded; ~3 GB if you already have one |
| Internet | Needed for the installer (tools, Picard, genome index) |
| Other | `curl` or `wget` |

PLUTON analyses **single-end** reads (Bowtie 2 is run with `-U`).

## Installation

### 1. Get the source

```bash
git clone https://github.com/epigen-bioinfolab/PLUTON
cd PLUTON
```

Or download and unzip the source from GitHub, then `cd` into the folder.

### 2. Add the WisecondorX reference (recommended)

The default reference is not downloadable, so place it in the source folder **before or after** installing:

```
PLUTON/reference/reference_dnasolution.npz
```

Or have the installer copy or download one for you with `--reference FILE|URL`. Without a default reference you can still pass one at run time with `-r FILE`.

### 3. Run the installer

```bash
chmod +x install.sh
./install.sh
```

The installer is safe to re-run; if it is interrupted, running it again resumes where it left off. It performs seven steps:

1. Checks your platform, tools (`curl`/`wget`) and free disk space
2. Bootstraps **micromamba** (a small package manager)
3. Creates the tool environment: Bowtie 2, SAMtools, OpenJDK 17, R + DNAcopy, WisecondorX, FastQC, MultiQC and Tk (this is the long step, ~1.5 GB)
4. Installs PLUTON itself into that environment
5. Downloads **Picard** (jar)
6. Downloads and verifies the **hg38 Bowtie 2 index** (~3.5 GB, resumable), or detects and checks one you already have
7. Writes `config.toml` and a `pluton` launcher, adds it to your `PATH`, then runs `pluton --version` and `pluton doctor`

Open a **new terminal** afterwards (or run the `export PATH=...` line the installer prints), then check:

```bash
pluton --version
pluton doctor
```

### Where things are installed

```
<prefix>/                      default: ~/.pluton
├── bin/micromamba
├── env/                       all tools + the pluton command
├── tools/picard-2.26.10/picard.jar
├── config.toml                written for you; the launcher points PLUTON at it
└── install.log
<source folder>/ref_genome/    hg38 Bowtie 2 index (default; change with --data-dir)
<source folder>/reference/     default WisecondorX reference
~/.local/bin/pluton            launcher: works from any directory
```

### Installer options

| Option | Description |
|---|---|
| `--prefix DIR` | Install location (default `~/.pluton`, or `$PLUTON_HOME`) |
| `--data-dir DIR` | Where the hg38 index is stored (default `<source folder>/ref_genome`) |
| `--bin-dir DIR` | Where the `pluton` launcher goes (default `~/.local/bin`) |
| `--reference FILE\|URL` | Copy/download a WisecondorX reference `.npz` into `reference/` and use it as the default |
| `--skip-genome` | Do **not** download the genome index. An existing index in the data dir is still detected and checked |
| `--force-genome` | Delete an existing/invalid index in the data dir and download it again |
| `--genome-url URL` | Prebuilt Bowtie 2 index `.zip` (default: NCBI GRCh38 no-alt analysis set, ~3.5 GB) |
| `--genome-fasta FILE\|URL` | Build the index yourself from a FASTA instead (slow: ~1-3 h, needs ~8 GB RAM; checked with `--loose`) |
| `--wisecondorx-version V` | WisecondorX version (default `1.2.9`) |
| `--picard-version V` | Picard version (default `2.26.10`) |
| `--threads N` | Threads for index building and the default in the config (default: all cores) |
| `--no-path` | Do not edit `~/.bashrc` / `~/.zshrc` |
| `--uninstall` | Remove the launcher and `<prefix>` (the data dir is kept unless it is inside the prefix). For more control use [`uninstall.sh`](#uninstall) |
| `-h`, `--help` | Show help |

Examples:

```bash
./install.sh --skip-genome                       # you already have the index in ref_genome/
./install.sh --data-dir /data/hg38 --threads 16  # store the index elsewhere
./install.sh --reference /path/to/reference_dnasolution.npz
./install.sh --force-genome                      # re-download a broken index
./install.sh --uninstall                         # basic removal; see Uninstall for uninstall.sh
```

### Windows

Install **WSL2** with Ubuntu, then follow the Linux steps **inside the WSL terminal**. The installer does not run natively on Windows.

## Quick Start

### Command line

```bash
# Analyse one sample (default reference is used)
pluton run sample.fastq -o results

# Analyse every FASTQ in a folder
pluton run /path/to/fastq_folder/ -o results

# QC first, then analyse, with 8 threads
pluton run /path/to/fastq_folder/ -o results --qc -t 8

# Use a different reference
pluton run sample.fastq -o results -r /path/to/reference.npz
```

### Graphical interface

```bash
pluton gui
```

1. **What to do:** choose *Analyze samples*, *Build reference* or *Quality check only*.
2. **FASTQ files:** add files or a whole folder (you will be asked whether to include subfolders).
3. **Reference / output folder / threads / duplicate removal:** set as needed. The output folder can be an existing one or a new folder created from the window.
4. Click **Check Setup** to run `pluton doctor`, then **Start Analysis**.
5. Follow the progress on the Analysis screen (you can cancel any time), then review the results table.

Details are in [The GUI](#the-gui).

## Commands

```
pluton <command> [options]
```

| Command | Purpose |
|---|---|
| `init` | Write a starter config file |
| `doctor` | Check that tools, index and reference are usable |
| `gui` | Open the graphical interface |
| `check-index` | Verify a Bowtie 2 genome index |
| `qc` | FastQC (+ MultiQC) on FASTQ files |
| `run` | Analyse query samples: align, dedup, convert, predict, sex |
| `reference` | Build a WisecondorX reference from euploid control FASTQs |

`pluton --version` prints the version; `pluton --help` and `pluton <command> --help` list all options.

### Options shared by `qc`, `run`, `reference` and `doctor`

| Option | Description |
|---|---|
| `-c, --config FILE` | TOML config file (see [Configuration](#configuration)) |
| `-t, --threads N` | Threads for the aligner, SAMtools and WisecondorX |
| `--index PREFIX` | Bowtie 2 index prefix (e.g. `ref_genome/hg38/GRCh38_noalt_as`) |
| `--dedup {picard,samtools,none}` | Duplicate-removal method |
| `--keep-intermediates` | Keep the sorted pre-dedup BAMs (deleted by default to save space) |
| `--dry-run` | Print the commands without running them |
| `--force` | Redo steps even if their outputs already exist |
| `-v, --verbose` | Show debug messages in the console (`-vv` is accepted too) |

### `pluton init`

Writes a starter config file with the default settings.

```bash
pluton init                    # writes ./pluton.toml
pluton init -o my_config.toml --force
```

| Option | Description |
|---|---|
| `-o, --output FILE` | File to write (default `pluton.toml`) |
| `--force` | Overwrite if it exists |

### `pluton doctor`

Checks everything PLUTON needs and prints one line per item. It exits with `0` if all required items are fine, `1` otherwise.

```bash
pluton doctor
pluton doctor --reference my_reference.npz
```

It checks: Bowtie 2, SAMtools, WisecondorX, Java and `picard.jar` (when `dedup = picard`), FastQC and MultiQC (optional), the **genome index** (all six files present, readable, and chr1 length matching hg38), the **WisecondorX reference** (a valid reference, not a sample `.npz`), **R packages** DNAcopy and jsonlite (needed by WisecondorX `predict`), **tkinter** (for the GUI) and the **bundled fonts**. Items marked `*` are optional for some commands.

### `pluton check-index`

Verifies a Bowtie 2 index: the six index files exist and are non-empty, `bowtie2-inspect` can read it (not truncated or corrupt), and chr1 is exactly 248,956,422 bp (hg38, not hg19).

```bash
pluton check-index ref_genome/hg38                       # a folder containing an index
pluton check-index ref_genome/hg38/GRCh38_noalt_as       # an index prefix
pluton check-index my_index_prefix --loose               # skip the "is it hg38" test
```

| Option | Description |
|---|---|
| `path` | Index prefix, or a folder containing an index (subfolders are searched) |
| `--loose` | Check only that files exist and are readable, not that the genome is hg38 |
| `-c, --config` | Config file (used to locate Bowtie 2) |

### `pluton qc`

Runs FastQC on each FASTQ and, unless disabled, MultiQC to aggregate the reports.

```bash
pluton qc /path/to/fastq_folder/ -o qc_out
pluton qc a.fastq.gz b.fastq.gz --no-multiqc
```

| Option | Description |
|---|---|
| `inputs` | FASTQ files and/or folders |
| `-o, --outdir DIR` | Output folder (default `pluton_results`); reports go to `<outdir>/qc/` |
| `--no-multiqc` | Skip the aggregate MultiQC report |

### `pluton run`

The main analysis. For every sample: **align + sort, remove duplicates, index, convert to NPZ, predict aberrations, predict sex**, then write a summary.

```bash
pluton run /path/to/fastq_folder/ -o results
pluton run s1.fastq s2.fastq.gz -o results -t 8 --dedup samtools
pluton run /path/to/fastq_folder/ -o results --dry-run
```

| Option | Description |
|---|---|
| `inputs` | FASTQ files and/or folders (folders are scanned non-recursively) |
| `-o, --outdir DIR` | Output folder (default `pluton_results`) |
| `-r, --reference FILE` | WisecondorX reference `.npz`. Defaults to `reference` in the config (`reference/reference_dnasolution.npz`) |
| `--qc` | Run FastQC/MultiQC first |
| plus the [shared options](#options-shared-by-qc-run-reference-and-doctor) | |

If `-r` points to a missing file but its folder contains exactly one `.npz`, that file is used. The reference is validated first; a **sample** `.npz` (the output of `convert`) is rejected with a clear message.

**Exit codes:** `0` success, `1` at least one sample failed (or `doctor` found problems), `2` setup or input error, `130` interrupted with Ctrl+C.

### `pluton reference`

Builds a WisecondorX **NIPT reference** from euploid (non-trisomy) control FASTQs, running each through the same preprocessing as query samples.

```bash
pluton reference /path/to/controls/ -o pluton_reference
pluton reference /path/to/controls/ -o ref_out --out-npz /data/my_reference.npz -t 16
```

| Option | Description |
|---|---|
| `inputs` | Control FASTQ files and/or folders |
| `-o, --outdir DIR` | Working folder (default `pluton_reference`) |
| `--out-npz FILE` | Reference file to write (default `<outdir>/reference.npz`) |
| plus the shared options | |

WisecondorX recommends **at least 50** reference samples. With fewer, PLUTON warns that spurious aberrations are expected (the thesis saw them on chr12, 16, 20 and 22 with 23 controls). Use controls sequenced and processed the same way as your query samples.

### Input files

- Accepted: `.fastq`, `.fq`, `.fastq.gz`, `.fq.gz` (any letter case)
- The **sample name** is the file name without the FASTQ extension. Two files that would give the same name stop the run, because they would overwrite each other.
- Reads must be **single-end**.

## Configuration

Settings are layered: **built-in defaults < config file < command-line flags**.

The config file is the first one found of:

1. `-c FILE`
2. `./pluton.toml`
3. `$PLUTON_CONFIG` (set by the installer's launcher to `<prefix>/config.toml`)
4. `~/.config/pluton/config.toml`

Unknown keys are rejected. Example (what the installer writes):

```toml
bowtie2 = "bowtie2"
samtools = "samtools"
wisecondorx = "WisecondorX"
fastqc = "fastqc"
multiqc = "multiqc"
java = "java"
picard_jar = "/home/you/.pluton/tools/picard-2.26.10/picard.jar"
index = "/path/to/PLUTON/ref_genome/hg38/GRCh38_noalt_as"
genome_dir = "/path/to/PLUTON/ref_genome"
reference = "/path/to/PLUTON/reference/reference_dnasolution.npz"
threads = 8
dedup = "picard"
binsize_convert = 5000
binsize_newref = 100000
min_reference_samples = 50
min_reads = 5000000
keep_intermediates = false
```

| Key | Default | Description |
|---|---|---|
| `bowtie2`, `samtools`, `wisecondorx`, `fastqc`, `multiqc`, `java` | tool name | Bare names are looked up on `PATH`. A full path, or a folder containing the tool, also works |
| `picard_jar` | `""` | Path to `picard.jar` (or the folder containing it). Needed when `dedup = "picard"` |
| `index` | `""` | Bowtie 2 index prefix |
| `genome_dir` | `""` | Folder searched for an index when `index` is empty or invalid |
| `reference` | `""` | Default WisecondorX reference `.npz` for `pluton run` |
| `threads` | `4` | Threads for alignment, sorting and WisecondorX |
| `dedup` | `picard` | `picard`, `samtools` or `none` |
| `binsize_convert` | `5000` | WisecondorX `convert --binsize` |
| `binsize_newref` | `100000` | WisecondorX `newref --binsize` |
| `min_reference_samples` | `50` | Warn when building a reference from fewer samples |
| `min_reads` | `5000000` | Samples with fewer mapped reads get a `LOW_READS` flag |
| `keep_intermediates` | `false` | Keep the sorted pre-dedup BAM |

**Environment variables:** `PLUTON_HOME` (install prefix), `PLUTON_CONFIG` (default config path), `PLUTON_GUI_PREFS` (GUI settings file).

## What happens to each sample

```
FASTQ
  └─ bowtie2 (-U, --no-unal) | samtools sort          →  <sample>.sorted.bam
       └─ Picard MarkDuplicates (REMOVE_DUPLICATES)   →  <sample>.nodup.sorted.bam (+ .bai)
            └─ WisecondorX convert (binsize 5000)     →  <sample>.npz
                 ├─ WisecondorX predict --bed --plot  →  <sample>_aberrations.bed, plots, ...
                 └─ WisecondorX gender                →  male / female
```

- Alignment and sorting are streamed in one step (no huge intermediate SAM files).
- Mapped reads are counted with `samtools view -c -F 260` on the deduplicated BAM.
- If `<sample>.npz` already exists the sample is **not** reprocessed (use `--force`). Likewise, finished BAMs are reused.
- The pre-dedup `.sorted.bam` is deleted at the end unless `--keep-intermediates` is set.
- If one sample fails, the error is recorded and the next sample runs.

## Output

```
results/
├── summary.tsv                    one row per sample
├── summary.json                   same, with aberration details
├── qc/                            FastQC / MultiQC reports (qc, or run --qc)
├── logs/
│   ├── pluton_run_<timestamp>.log     the analysis log (see below)
│   └── <sample>.align.log, .dedup.log, .convert.log, .predict.log, ...
└── samples/
    └── <sample>/
        ├── <sample>.nodup.sorted.bam (+ .bai)
        ├── <sample>.dup_metrics.txt
        ├── <sample>.npz
        └── <sample>_aberrations.bed, plots, and other WisecondorX outputs
```

`pluton reference` writes to `<outdir>/reference_samples/<sample>/...` and the final `reference.npz`.

### `summary.tsv`

| Column | Description |
|---|---|
| `sample` | Sample name |
| `status` | `ok` or `failed` |
| `gender` | Predicted fetal sex: `male` or `female` |
| `mapped_reads` | Mapped reads after duplicate removal |
| `n_aberrations` | Number of aberrations called by WisecondorX |
| `flags` | Semicolon-separated flags (below) |
| `seconds` | Processing time for the sample |

`summary.json` additionally holds, per sample, the NPZ path, prediction prefix, the error message for failed samples, and every aberration (chromosome, start, end, ratio, z-score, gain/loss).

### Flags

| Flag | Meaning |
|---|---|
| `T13_SIGNAL`, `T18_SIGNAL`, `T21_SIGNAL` | WisecondorX called a **gain** on chr13, chr18 or chr21 (with the z-score) |
| `OTHER_ABERRATIONS(review plots)` | Aberrations were called, but none is a chr13/18/21 gain. Inspect the plots |
| `LOW_READS(n < 5,000,000)` | Fewer mapped reads than `min_reads`. Treat the result with caution |
| `FETAL_FRACTION_NOT_ASSESSED` | Always present: PLUTON does **not** estimate fetal fraction. Check it separately (the thesis used a 4% minimum) |

### The analysis log

Every `qc`, `run` and `reference` run (CLI **or** GUI) writes a complete log to

```
<outdir>/logs/pluton_<command>_<YYYYmmdd_HHMMSS>.log
```

It contains a header (PLUTON version, full command line, OS and Python, config file, settings, tool paths), every step with timestamps, the exact external commands executed, a results table with aberrations and errors, and the total run time. Unexpected errors are logged with a full traceback. Each run gets its own file. `--dry-run` does not create one.

## Reading the results

- **Plots:** open `<sample>/` in the results folder. WisecondorX writes a genome-wide plot (dots are bins, plotted as log2 of observed/expected reads; copy-neutral bins sit near 0; white lines are segments) and one plot per chromosome.
- **`*_aberrations.bed`:** one line per called aberration: chromosome, start, end, ratio, z-score, type (gain/loss).
- **Fetal sex:** WisecondorX `gender` against your reference.
- A `T21_SIGNAL` flag is a **screening signal**. Low fetal fraction, a reference with few samples, maternal copy-number variants or mosaicism can all produce false or missed calls. Always confirm clinically.

## The GUI

Launch with `pluton gui` (needs Tk; the installer includes it). The window has three screens:

**Input**
- *What to do:* Analyze samples, Build reference, or Quality check only
- *FASTQ files:* add files or a folder, remove selected, clear. A warning appears for files that would share a sample name
- *Reference:* shown with a live status (valid / not found / not a reference); used in analysis mode only
- *Output folder:* pick an existing folder or **create a new one** from the window. If earlier results exist in that folder you are asked whether to reuse or redo them
- *Threads*, *Duplicate removal*, *FastQC first* (analysis mode)
- *Genome index:* shows the detected index
- **Check Setup** runs `pluton doctor`; **Start Analysis / Build Reference / Run QC** starts the job

**Analysis**: live log output and a progress bar, with **Cancel** and **Back to Input**. After building a reference you are offered to use it as the reference for future analyses.

**Results**: a table of sample, status, fetal sex, mapped reads, aberrations and flags. Rows are highlighted for trisomy signals and failed samples; selecting a row shows the aberration details (`>>` marks chr13/18/21). Buttons: **Open plots**, **Open summary.tsv**, **Open results folder**, **New analysis**.

The footer has **A- / A+** text-size buttons (the size is remembered) and a link to the lab website. GUI settings are stored in `~/.config/pluton/gui.json`.

## Batch and server use

PLUTON processes samples sequentially and uses `--threads` within each. For several folders or cohorts, loop over the command:

```bash
for d in batch1 batch2 batch3; do
    pluton run fastq/$d -o results/$d -t 16
done
```

Use `--dry-run` first to check the commands, and `echo $?` to read the exit code (`1` means at least one sample failed; see `summary.tsv` and the log).

## Folder structure

```
PLUTON/
├── install.sh
├── uninstall.sh
├── pyproject.toml
├── README.md
├── reference/
│   └── reference_dnasolution.npz      default WisecondorX reference
├── ref_genome/
│   └── hg38/                          Bowtie 2 index (GRCh38_noalt_as.*.bt2)
└── src/pluton/
    ├── __init__.py                    version
    ├── cli.py                         command-line interface
    ├── config.py                      configuration loading
    ├── pipeline.py                    analysis steps and summary writing
    ├── runner.py                      subprocess helpers and dry-run
    ├── checks.py                      index and reference validation
    ├── gui.py, gui_core.py, fonts.py  graphical interface
    └── assets/                        logos and bundled Roboto fonts
```

## Background and validation

PLUTON automates the workflow developed in the MS thesis *"Development of PLUTON: A Rapid, Flexible and Fully Automated Pipeline for Non-Invasive Prenatal Testing Data Analysis to Improve Pregnancy Management"* (Md. Shafiqul Islam, University of Dhaka, 2022; supervisor Prof. Dr. ABM Md. Khademul Islam). In that work, tools for each step were benchmarked and combined. WisecondorX was chosen for aneuploidy detection, Bowtie 2 for alignment, and Picard for duplicate removal.

| | Thesis data |
|---|---|
| Sequencing | cfDNA on Ion GeneStudio (Ion Torrent), provided by DNA Solution Ltd., Bangladesh |
| Reference | 23 euploid control samples (selected from 33 after QC) |
| Query cohort | 10 samples (4.3 to 11.4 million reads each), including one confirmed trisomy 21 |
| Result | The trisomy 21 sample (query_02) was detected; the 9 other samples showed no aberration of note. Predicted sex: 5 male, 5 female |
| Runtime | About 66 min 30 s for one 3.9 GB FASTQ on an 8 GB RAM workstation (original shell version, including QC) |

**Please note:**
- This was a small validation cohort. The thesis also saw spurious calls on chr12, 16, 20 and 22 because the reference had few samples, which is why PLUTON warns below 50 reference samples.
- The runtime figure is from the original shell-script version; the current Python version streams alignment and sorting and will differ.
- The current version of PLUTON uses WisecondorX 1.2.9 and a GRCh38 no-alt analysis set index, while the thesis used WisecondorX 1.2.4 and Ensembl GRCh38.p13.

## Troubleshooting

| Problem | Solution |
|---|---|
| `pluton: command not found` | Open a **new terminal**, or run `export PATH="$HOME/.local/bin:$PATH"`. If you used `--no-path`, add the launcher's folder to your `PATH` yourself |
| `pluton doctor` shows `MISSING` for a tool | Re-run `./install.sh` (it updates the environment in place) |
| No genome index found | Run `./install.sh`, or put a Bowtie 2 index in `ref_genome/` (searched automatically, including subfolders), or pass `--index PREFIX` |
| Index fails the hg38 check ("chr1 is ... but hg38 chr1 is 248,956,422 bp") | The index is a different assembly (e.g. hg19). Use an hg38 index, or `check-index --loose` if you intentionally use another genome. Note that `run` itself only needs the six index files, while `doctor` enforces hg38 |
| Index is incomplete or corrupt | `./install.sh --force-genome` re-downloads it |
| "no WisecondorX reference found" | Put `reference_dnasolution.npz` in `reference/`, or use `-r FILE` |
| "this is a SAMPLE .npz, not a reference" | You passed the output of `convert`. A reference comes from `pluton reference` (WisecondorX `newref`) |
| `dedup=picard needs java and picard_jar` | Set `picard_jar` in the config, or use `--dedup samtools` |
| `R DNAcopy` is MISSING in `doctor` | R, DNAcopy or jsonlite is absent from the environment; `WisecondorX predict` will fail. Re-run `./install.sh` |
| "duplicate sample names" | Two files differ only by extension (e.g. `a.fastq` and `a.fq.gz`). Rename or remove one |
| `LOW_READS` flag | Fewer than 5 million mapped reads after dedup. Interpret with caution or resequence |
| Spurious aberrations on several chromosomes | Reference is too small or different from your samples. Build one from more (>= 50) controls processed the same way |
| `pluton gui` fails: tkinter missing | Re-run `./install.sh` (its environment includes Tk). The CLI is unaffected |
| GUI text looks pixelated or uses a different font | Run `pluton doctor` and check the `fonts` row; bundled Roboto files must be packaged (`package-data` in `pyproject.toml`) |
| Download or install interrupted | Re-run `./install.sh`; downloads resume |
| Something failed in a sample | Read `<outdir>/logs/pluton_run_<timestamp>.log`, and the per-step log (e.g. `logs/<sample>.align.log`) |

The installer's own log is `<prefix>/install.log`.

## Uninstall

Run the uninstaller from the PLUTON source folder:

```bash
chmod +x uninstall.sh
./uninstall.sh                 # shows what will be removed and asks for confirmation
```

By default it removes the private environment, Picard, the config and the install log (`~/.pluton`) and the `pluton` launcher. It **keeps** your GUI settings and your shell `PATH` line unless you ask otherwise. It **never deletes the genome data folder** (`ref_genome/`), the PLUTON source folder, `reference/`, your FASTQ files or your analysis results. If you no longer want the genome index (about 3.5 GB), delete that folder yourself.

| Option | Description |
|---|---|
| `--prefix DIR` | Install location to remove (default `~/.pluton`, or `$PLUTON_HOME`) |
| `--bin-dir DIR` | Where the `pluton` launcher was placed (default `~/.local/bin`) |
| `--data-dir DIR` | Genome data folder to protect (default: read from `<prefix>/config.toml`). It is never deleted, even if it sits inside the prefix |
| `--remove-settings` | Also delete GUI settings and user config in `~/.config/pluton` |
| `--clean-path` | Also remove the `PATH` line `install.sh` added to `~/.bashrc` / `~/.zshrc` (a `*.pluton.bak` backup is written first) |
| `--all` | Same as `--remove-settings --clean-path` |
| `-y, --yes` | Do not ask for confirmation |
| `--dry-run` | Show what would be removed and change nothing |
| `-h, --help` | Show help |

Examples:

```bash
./uninstall.sh --dry-run          # preview only
./uninstall.sh --all -y           # also remove GUI settings and the PATH line, no questions
./uninstall.sh --prefix /data/pluton --bin-dir /usr/local/bin   # if you installed with custom paths
```

Safety checks: the uninstaller refuses to remove a folder that does not look like a PLUTON install (no `config.toml`, `env/` or `install.log`), refuses system folders and your home directory, only deletes a launcher that `install.sh` generated, and stops if a PLUTON process is still running. Open a new terminal afterwards.

`./install.sh --uninstall` still works and does the basic removal (launcher and prefix only).

## Citation

If you use PLUTON, please cite the thesis and the underlying tools, in particular WisecondorX (Raman *et al.*, 2019), Bowtie 2, SAMtools, Picard, FastQC and MultiQC.

> Islam, M. S. (2022). *Development of PLUTON: A Rapid, Flexible and Fully Automated Pipeline for Non-Invasive Prenatal Testing Data Analysis to Improve Pregnancy Management.* MS thesis, Department of Genetic Engineering and Biotechnology, University of Dhaka.

## Contact

For bugs, questions or feature requests, please [open an issue](https://github.com/epigen-bioinfolab/PLUTON/issues).

- Lab website: [www.epigen-bioinfolab.com](https://www.epigen-bioinfolab.com/)
- Email: epigen.bioinfolab@gmail.com
- Corresponding author: khademul@du.ac.bd

## License

PLUTON is free software released under the **GNU Lesser General Public License v3.0 (LGPL-3.0-only)**, for non-commercial use as stated by the authors. The tools it installs (Bowtie 2, SAMtools, Picard, WisecondorX, FastQC, MultiQC, R and others) have their own licenses.
