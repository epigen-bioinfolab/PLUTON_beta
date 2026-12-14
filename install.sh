#!/usr/bin/env bash
# ════════════════════════════════════════════════════════════════════
#  PLUTON — Installer
#  Sets up a self-contained environment, installs the `pluton` command,
#  and downloads Picard + the hg38 bowtie2 index. Safe to re-run.
#
#  Layout (everything lives under --prefix, nothing touches system Python):
#    <prefix>/bin/micromamba      package manager (bootstrapped)
#    <prefix>/env/                bowtie2, samtools, java, R+DNAcopy, WisecondorX,
#                                 FastQC, MultiQC, and `pluton` itself
#    <prefix>/tools/picard-X/     picard.jar
#    <data-dir>/                  bowtie2 index   (default: ref_genome/ in the source folder)
#    <prefix>/config.toml         written for you; the launcher points PLUTON at it
#    <bin-dir>/pluton             launcher -> run `pluton` from anywhere
# ════════════════════════════════════════════════════════════════════
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ── Defaults (all overridable) ───────────────────────────────────────
PREFIX="${PLUTON_HOME:-$HOME/.pluton}"
DATA_DIR=""
BIN_DIR="$HOME/.local/bin"
GENOME_URL="https://genome-idx.s3.amazonaws.com/bt/GRCh38_noalt_as.zip"   # NCBI GRCh38 no-alt analysis set, prebuilt
GENOME_FASTA=""            # alternative: build the index yourself from this FASTA (path or URL)
SKIP_GENOME=0
REFERENCE_SRC=""           # optional: path or URL of a WisecondorX reference .npz (copied into reference/)
REF_DEFAULT_NAME="reference_dnasolution.npz"
FORCE_GENOME=0
WCX_VERSION="1.2.9"        # thesis used 1.2.4; 1.2.9 is the newest 1.2.x that installs today
PICARD_VERSION="2.26.10"   # same as the thesis
PYTHON_VERSION="3.10"      # WisecondorX 1.2.9 pins pysam 0.22, which exists for py3.10
EDIT_PATH=1
UNINSTALL=0
THREADS="$( (nproc 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 4) | head -1)"

usage() {
cat <<EOF
Usage: ./install.sh [options]

  --prefix DIR            install location                 (default: ~/.pluton)
  --data-dir DIR          where the hg38 index is stored   (default: <source folder>/ref_genome)
  --bin-dir DIR           where the 'pluton' launcher goes (default: ~/.local/bin)
  --reference FILE|URL    copy/download a WisecondorX reference.npz into ./reference/ and use it as the default
                          (not needed if reference/reference_dnasolution.npz already exists next to install.sh)
  --skip-genome           do not download the genome index (an existing ref_genome/ is still detected and checked)
  --force-genome          delete an existing/invalid index in the data dir and download it again
  --genome-url URL        prebuilt bowtie2 index .zip      (default: NCBI GRCh38 no-alt, ~3.5 GB)
  --genome-fasta FILE|URL build the index from a FASTA instead (slow: ~1-3 h, needs ~8 GB RAM)
  --wisecondorx-version V (default: $WCX_VERSION)
  --picard-version V      (default: $PICARD_VERSION)
  --threads N             threads for index building + default in config (default: $THREADS)
  --no-path               do not edit ~/.bashrc / ~/.zshrc
  --uninstall             remove launcher and <prefix> (the data dir is kept unless inside <prefix>)
  -h, --help
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --prefix) PREFIX="$2"; shift 2;;
        --data-dir) DATA_DIR="$2"; shift 2;;
        --bin-dir) BIN_DIR="$2"; shift 2;;
        --reference) REFERENCE_SRC="$2"; shift 2;;
        --skip-genome) SKIP_GENOME=1; shift;;
        --force-genome) FORCE_GENOME=1; shift;;
        --genome-url) GENOME_URL="$2"; shift 2;;
        --genome-fasta) GENOME_FASTA="$2"; shift 2;;
        --wisecondorx-version) WCX_VERSION="$2"; shift 2;;
        --picard-version) PICARD_VERSION="$2"; shift 2;;
        --threads) THREADS="$2"; shift 2;;
        --no-path) EDIT_PATH=0; shift;;
        --uninstall) UNINSTALL=1; shift;;
        -h|--help) usage; exit 0;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 2;;
    esac
done

# Resolve to absolute paths (the launcher must work from any directory)
abspath() { ( mkdir -p "$1" && cd "$1" && pwd ); }
PREFIX="$(abspath "$PREFIX")"
DATA_DIR="$(abspath "${DATA_DIR:-$SCRIPT_DIR/ref_genome}")"
BIN_DIR="$(abspath "$BIN_DIR")"
ENV_DIR="$PREFIX/env"
REF_DIR="$SCRIPT_DIR/reference"      # default WisecondorX reference lives next to install.sh
MM="$PREFIX/bin/micromamba"
LOG_FILE="$PREFIX/install.log"

IS_TTY=0; [ -t 1 ] && IS_TTY=1
# ── Colours / logging (terminal gets colour, log file gets plain text) ──
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; BOLD='\033[1m'; RESET='\033[0m'
_log_filter() { sed -u 's/\x1b\[[0-9;]*[A-Za-z]//g'; }
exec > >(tee >(_log_filter >> "$LOG_FILE")) 2>&1

ok()   { echo -e "${GREEN}  ✔  $1${RESET}"; }
info() { echo -e "${CYAN}  →  $1${RESET}"; }
warn() { echo -e "${YELLOW}  ⚠  $1${RESET}"; }
step() { echo -e "\n${BOLD}$1${RESET}"; }
fail() { echo -e "${RED}  ✗  $1${RESET}"; echo "!! INSTALL FAILED: $1  (log: $LOG_FILE)"; exit 1; }
trap 'rc=$?; [ $rc -ne 0 ] && echo "!! Installer stopped (exit $rc) near line $LINENO. Re-running ./install.sh resumes where it left off. Log: $LOG_FILE"' EXIT

# ── Uninstall ─────────────────────────────────────────────────────────
if [ "$UNINSTALL" = 1 ]; then
    step "Uninstalling PLUTON"
    rm -f "$BIN_DIR/pluton" && ok "removed $BIN_DIR/pluton"
    case "$DATA_DIR/" in "$PREFIX/"*) ;; *) info "keeping data dir (outside prefix): $DATA_DIR";; esac
    # LOG_FILE lives in the prefix; the tee keeps it open, which is fine on Linux/macOS
    rm -rf "$PREFIX" && ok "removed $PREFIX"
    echo "  (PATH lines added to your shell rc files are harmless and were left in place.)"
    exit 0
fi

echo -e "\n${CYAN}${BOLD}  PLUTON — Installer${RESET}"
echo "  prefix   : $PREFIX"
echo "  data dir : $DATA_DIR"
echo "  launcher : $BIN_DIR/pluton"
echo "  started  : $(date)"

# ── helpers ────────────────────────────────────────────────────────────
download() {   # download URL DEST  (resumable, retries)
    local url="$1" dest="$2"
    if command -v curl >/dev/null 2>&1; then
        if [ "$IS_TTY" = 1 ]; then curl -fL --retry 4 --retry-delay 3 -C - --progress-bar -o "$dest" "$url"
        else curl -fsSL --retry 4 --retry-delay 3 -C - -o "$dest" "$url"; fi
    elif command -v wget >/dev/null 2>&1; then
        wget -c -O "$dest" "$url"
    else
        fail "Need curl or wget to download files."
    fi
}
free_gb() { df -Pk "$1" | awk 'NR==2 {printf "%d", $4/1048576}'; }
is_url() { case "$1" in http://*|https://*|ftp://*) return 0;; *) return 1;; esac; }
index_prefix_in() {  # find '<prefix>' of a bowtie2 index under a directory (searches subfolders too)
    local f
    f="$(find "$1" \( -name '*.1.bt2' -o -name '*.1.bt2l' \) ! -name '*.rev.*' 2>/dev/null | sort | head -1)"
    [ -n "$f" ] && echo "${f%.1.bt2*}"
}

# ── [1/7] Platform ─────────────────────────────────────────────────────
step "[1/7]  Checking platform…"
OS="$(uname -s)"; ARCH="$(uname -m)"
case "$OS-$ARCH" in
    Linux-x86_64)               MM_PLATFORM="linux-64";;
    Linux-aarch64|Linux-arm64)  MM_PLATFORM="linux-aarch64";;
    Darwin-x86_64)              MM_PLATFORM="osx-64";;
    Darwin-arm64)               MM_PLATFORM="osx-arm64";;
    *) fail "Unsupported platform: $OS $ARCH. On Windows, run this inside WSL2 (Ubuntu).";;
esac
ok "$OS $ARCH → $MM_PLATFORM"
command -v curl >/dev/null 2>&1 || command -v wget >/dev/null 2>&1 || fail "curl or wget is required."
[ -f "$SCRIPT_DIR/pyproject.toml" ] || fail "pyproject.toml not found next to install.sh; run this from the PLUTON source folder."
need=3; [ "$SKIP_GENOME" = 0 ] && [ -z "$(index_prefix_in "$DATA_DIR" || true)" ] && need=12
avail="$(free_gb "$DATA_DIR")"
if [ "$avail" -lt "$need" ]; then
    warn "Only ${avail} GB free in $DATA_DIR; about ${need} GB recommended."
fi
ok "${avail} GB free in data dir"

# ── [2/7] micromamba ──────────────────────────────────────────────────
step "[2/7]  Setting up package manager (micromamba)…"
mkdir -p "$PREFIX/bin"
if [ ! -x "$MM" ]; then
    info "Downloading micromamba…"
    download "https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-$MM_PLATFORM" "$MM.part"
    mv "$MM.part" "$MM"; chmod +x "$MM"
fi
export MAMBA_ROOT_PREFIX="$PREFIX/mamba-root"
ok "micromamba $("$MM" --version)"

# ── [3/7] Tool environment ────────────────────────────────────────────
step "[3/7]  Installing tools: bowtie2, samtools, Java, R + DNAcopy, WisecondorX, FastQC, MultiQC…"
info "This is the long step (~1.5 GB download). Resumable: re-run if it is interrupted."
PKGS=("python=$PYTHON_VERSION" bowtie2 samtools "openjdk=17" "wisecondorx=$WCX_VERSION" "bioconda::fastqc=0.12.1" multiqc "tk=*=xft_*")   # xft build of Tk: smooth GUI text (noxft renders pixelated)
MM_CH=(-c conda-forge -c bioconda --override-channels)
if [ -x "$ENV_DIR/bin/python" ]; then
    info "Environment exists; updating in place…"
    "$MM" install -y -p "$ENV_DIR" "${MM_CH[@]}" "${PKGS[@]}" || fail "Could not update the environment."
else
    "$MM" create -y -p "$ENV_DIR" "${MM_CH[@]}" "${PKGS[@]}" || fail "Could not create the environment."
fi
for t in bowtie2 samtools java WisecondorX Rscript; do
    [ -x "$ENV_DIR/bin/$t" ] || fail "$t missing from the environment after install."
done
export PATH="$ENV_DIR/bin:$PATH"     # so 'pluton check-index' can find bowtie2-inspect during this install
ok "bowtie2 $("$ENV_DIR/bin/bowtie2" --version | head -1 | awk '{print $NF}'), samtools $("$ENV_DIR/bin/samtools" --version | head -1 | awk '{print $2}'), WisecondorX $WCX_VERSION"

# ── [4/7] PLUTON itself (pip, inside the env) ─────────────────────────
step "[4/7]  Installing PLUTON (pip install)…"
rm -rf "$SCRIPT_DIR/build" "$SCRIPT_DIR"/src/*.egg-info      # stale build dirs can shadow new code
"$ENV_DIR/bin/python" -m pip install --quiet --upgrade --force-reinstall "$SCRIPT_DIR" \
    || fail "pip install of PLUTON failed."
rm -rf "$SCRIPT_DIR/build" "$SCRIPT_DIR"/src/*.egg-info
ok "pluton $("$ENV_DIR/bin/pluton" --version | awk '{print $2}') installed"
"$ENV_DIR/bin/python" -c "import tkinter" 2>/dev/null && ok "GUI support (tkinter) available" \
    || warn "tkinter is missing from the environment: 'pluton gui' will not work (the CLI is unaffected)."

# ── [5/7] Picard ──────────────────────────────────────────────────────
step "[5/7]  Downloading Picard $PICARD_VERSION…"
PICARD_DIR="$PREFIX/tools/picard-$PICARD_VERSION"; PICARD_JAR="$PICARD_DIR/picard.jar"
mkdir -p "$PICARD_DIR"
if [ ! -s "$PICARD_JAR" ]; then
    download "https://github.com/broadinstitute/picard/releases/download/$PICARD_VERSION/picard.jar" "$PICARD_JAR.part"
    mv "$PICARD_JAR.part" "$PICARD_JAR"
fi
# Picard prints "Version:X" to stderr and exits 1 for --version, so match the text, not the exit code.
PV_OUT="$("$ENV_DIR/bin/java" -jar "$PICARD_JAR" MarkDuplicates --version 2>&1 || true)"
grep -q 'Version:' <<<"$PV_OUT" || fail "picard.jar downloaded but does not run under Java: $PV_OUT"
ok "Picard $PICARD_VERSION at $PICARD_JAR"

# ── [6/7] hg38 index ──────────────────────────────────────────────────
step "[6/7]  Reference genome (hg38 bowtie2 index) in: $DATA_DIR"
GENOME_DIR="$DATA_DIR"; mkdir -p "$GENOME_DIR"
PLUTON_BIN="$ENV_DIR/bin/pluton"
CHECK_FLAG="--loose"; [ -z "$GENOME_FASTA" ] && CHECK_FLAG=""    # a custom FASTA is not forced to be hg38

if [ "$FORCE_GENOME" = 1 ]; then
    EXISTING="$(index_prefix_in "$GENOME_DIR" || true)"
    if [ -n "$EXISTING" ]; then
        warn "--force-genome: removing existing index files for $EXISTING"
        rm -f "$EXISTING".*.bt2 "$EXISTING".*.bt2l "$EXISTING".rev.*.bt2 "$EXISTING".rev.*.bt2l
    fi
fi

INDEX_PREFIX="$(index_prefix_in "$GENOME_DIR" || true)"
if [ -n "$INDEX_PREFIX" ]; then
    info "Found an index already in $GENOME_DIR: $INDEX_PREFIX"
    if "$PLUTON_BIN" check-index "$INDEX_PREFIX" $CHECK_FLAG; then
        ok "Genome index is already there and verified; nothing to download."
    else
        fail "An index exists in $GENOME_DIR but failed the check above. Fix or remove it, or re-run with --force-genome to download a fresh one."
    fi
elif [ "$SKIP_GENOME" = 1 ]; then
    warn "No index in $GENOME_DIR and --skip-genome given. Put one there later (pluton finds it automatically), or re-run ./install.sh."
elif [ -n "$GENOME_FASTA" ]; then
    FA="$GENOME_FASTA"
    if is_url "$GENOME_FASTA"; then
        FA="$GENOME_DIR/$(basename "${GENOME_FASTA%%\?*}")"
        info "Downloading FASTA…"; download "$GENOME_FASTA" "$FA"
    fi
    [ -f "$FA" ] || fail "FASTA not found: $FA"
    info "Building index with bowtie2-build ($THREADS threads); this can take hours for a human genome…"
    "$ENV_DIR/bin/bowtie2-build" --threads "$THREADS" "$FA" "$GENOME_DIR/hg38index" > "$PREFIX/bowtie2-build.log" 2>&1 \
        || fail "bowtie2-build failed; see $PREFIX/bowtie2-build.log"
    INDEX_PREFIX="$GENOME_DIR/hg38index"
    "$PLUTON_BIN" check-index "$INDEX_PREFIX" --loose || fail "Built index failed verification."
    ok "Index built: $INDEX_PREFIX"
else
    info "No index found in $GENOME_DIR; downloading the prebuilt hg38 index (~3.5 GB, resumable)…"
    ZIP="$GENOME_DIR/$(basename "${GENOME_URL%%\?*}")"
    download "$GENOME_URL" "$ZIP"
    # Best-effort integrity check against the publisher's .md5, if one exists.
    if download "$GENOME_URL.md5" "$ZIP.md5" >/dev/null 2>&1 && [ -s "$ZIP.md5" ]; then
        want="$(awk '{print $1}' "$ZIP.md5" | head -1)"
        got="$( (md5sum "$ZIP" 2>/dev/null || md5 -q "$ZIP") | awk '{print $1}')"
        if ! [[ "$want" =~ ^[0-9a-fA-F]{32}$ ]]; then warn "Unrecognised .md5 format; skipping checksum."
        elif [ "$want" = "$got" ]; then ok "md5 verified"
        else fail "md5 mismatch for $ZIP (expected $want, got $got). Delete it and re-run."; fi
    else
        warn "No .md5 available to verify the download; relying on zip integrity and the index check below."
    fi
    info "Extracting…"
    "$ENV_DIR/bin/python" -m zipfile -e "$ZIP" "$GENOME_DIR" || fail "Could not extract $ZIP (corrupt download? delete it and re-run)."
    rm -f "$ZIP" "$ZIP.md5"
    INDEX_PREFIX="$(index_prefix_in "$GENOME_DIR" || true)"
    [ -n "$INDEX_PREFIX" ] || fail "No bowtie2 index (*.1.bt2) found after extraction in $GENOME_DIR."
    "$PLUTON_BIN" check-index "$INDEX_PREFIX" || fail "The downloaded index failed verification (see above)."
    ok "Genome index downloaded and verified: $INDEX_PREFIX"
fi

# Default WisecondorX reference: <source folder>/reference/reference_dnasolution.npz
# (it is not downloadable, so it is shipped by you; it may be added before OR after installing)
step "      WisecondorX reference (default for 'pluton run')…"
mkdir -p "$REF_DIR"
if [ -n "$REFERENCE_SRC" ]; then
    REF_PATH="$REF_DIR/$(basename "${REFERENCE_SRC%%\?*}")"
    if is_url "$REFERENCE_SRC"; then download "$REFERENCE_SRC" "$REF_PATH"
    else
        [ -f "$REFERENCE_SRC" ] || fail "reference file not found: $REFERENCE_SRC"
        [ "$REFERENCE_SRC" -ef "$REF_PATH" ] || cp "$REFERENCE_SRC" "$REF_PATH"
    fi
    ok "Reference copied to $REF_PATH"
elif [ -f "$REF_DIR/$REF_DEFAULT_NAME" ]; then
    REF_PATH="$REF_DIR/$REF_DEFAULT_NAME"; ok "Found default reference: $REF_PATH"
else
    shopt -s nullglob; _npz=("$REF_DIR"/*.npz); shopt -u nullglob
    if [ "${#_npz[@]}" -eq 1 ]; then
        REF_PATH="${_npz[0]}"; ok "Using the only .npz in $REF_DIR: $REF_PATH"
    else
        REF_PATH="$REF_DIR/$REF_DEFAULT_NAME"
        warn "No reference yet. Put $REF_DEFAULT_NAME in $REF_DIR/ (no re-install needed), or pass -r FILE to 'pluton run'."
    fi
fi

# ── [7/7] Config + launcher + PATH ────────────────────────────────────
step "[7/7]  Writing config and the 'pluton' launcher…"
CONFIG="$PREFIX/config.toml"
if [ -f "$CONFIG" ]; then cp "$CONFIG" "$CONFIG.bak"; info "Existing config backed up to config.toml.bak"; fi
cat > "$CONFIG" <<EOF
# Written by install.sh. Edit freely; re-running the installer regenerates it (a .bak is kept).
# Tools resolve from the PLUTON environment (the launcher puts it first on PATH).
bowtie2 = "bowtie2"
samtools = "samtools"
wisecondorx = "WisecondorX"
fastqc = "fastqc"
multiqc = "multiqc"
java = "java"
picard_jar = "$PICARD_JAR"
index = "$INDEX_PREFIX"
genome_dir = "$GENOME_DIR"      # pluton searches here if 'index' is empty or invalid
reference = "$REF_PATH"         # default for 'pluton run' (override with -r)
threads = $THREADS
dedup = "picard"
binsize_convert = 5000
binsize_newref = 100000
min_reference_samples = 50
min_reads = 5000000
keep_intermediates = false
EOF
ok "Config: $CONFIG"

mkdir -p "$BIN_DIR"
cat > "$BIN_DIR/pluton" <<EOF
#!/usr/bin/env bash
# PLUTON launcher (generated by install.sh). Works from any directory.
export PLUTON_HOME="$PREFIX"
export PLUTON_CONFIG="\${PLUTON_CONFIG:-$CONFIG}"
export CONDA_PREFIX="$ENV_DIR"
export PATH="$ENV_DIR/bin:\$PATH"
exec "$ENV_DIR/bin/pluton" "\$@"
EOF
chmod +x "$BIN_DIR/pluton"
ok "Launcher: $BIN_DIR/pluton"

if [ "$EDIT_PATH" = 1 ]; then
    LINE="export PATH=\"$BIN_DIR:\$PATH\""
    for rc in "$HOME/.bashrc" "$HOME/.zshrc"; do
        if [ -f "$rc" ] || [ "$rc" = "$HOME/.bashrc" ]; then
            grep -qF "$BIN_DIR" "$rc" 2>/dev/null || { echo "$LINE" >> "$rc"; info "Added $BIN_DIR to PATH in $rc"; }
        fi
    done
fi
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) warn "Open a NEW terminal (or run: export PATH=\"$BIN_DIR:\$PATH\") before using 'pluton'.";; esac

# ── Verify ────────────────────────────────────────────────────────────
step "Verifying install…"
"$BIN_DIR/pluton" --version
"$BIN_DIR/pluton" doctor || warn "doctor reported problems (see above); fix them before running an analysis."

echo -e "\n${GREEN}${BOLD}  Installation complete ✔${RESET}\n"
echo "  Try from any folder:"
echo "    pluton --version"
echo "    pluton --help"
echo "    pluton gui                                  # graphical interface"
echo "    pluton run sample.fastq -o results          # one file (default reference is used)"
echo "    pluton run /path/to/fastq_folder/ -o results  # a folder of FASTQs"
[ -f "$REF_PATH" ] || echo "    (no reference yet: add $REF_DEFAULT_NAME to $REF_DIR/ or use  -r FILE)"
echo -e "\n  Install log: $LOG_FILE\n"
