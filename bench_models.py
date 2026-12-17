#!/usr/bin/env python3
"""
Small coding benchmark for local Ollama models (bioinformatics flavoured).

For each model it:
  1. asks it to write the same Python functions,
  2. runs automatic tests on the code it wrote (partial credit per test),
  3. records speed (tokens/second) and time per task.

Each run is saved in its own folder, bench_runs/<date_time>/, with
results.csv (written as it goes, so Ctrl+C keeps what is done), plot.png and
every raw answer in outputs/.

Usage:
    python3 bench_models.py                  # run the benchmark (+ plot)
    python3 bench_models.py --plot-only      # redraw the plot of the latest run
Edit MODELS below first. The benchmark needs only the standard library;
the plot needs matplotlib (pip install matplotlib) and is skipped without it.

Note: the script runs code written by the models. It runs each answer in a
separate Python process, in a temporary folder, with a time limit.
"""

import csv
import json
import os
import re
import subprocess
import sys
import tempfile
import glob
import time
import urllib.error
import urllib.request

# ---------------------------------------------------------------- settings --
OLLAMA = "http://localhost:11434"

MODELS = [
    "gpt-oss:20b",
    "gemma4:26b-a4b-it-qat",
    "ornith:9b",
    "hf.co/JetBrains/Mellum2.1-12B-A2.5B-Instruct-GGUF:Q6_K",
    "baytout3/gemma4-12b-qat-uncensored-hauhaucs-balanced:q4_k_m",
    "batiai/inkling-2-mini:iq4",   # 15 GB: tight on 24 GB; may be slow or fail
]

# Optional per-model reasoning setting ("low" / "medium" / "high" for gpt-oss,
# True / False for other thinking models). Models not listed use their default.
THINK = {
    "gpt-oss:20b": "medium",
    # "gemma4:26b-a4b-it-qat": False,   # uncomment to turn Gemma's thinking off
}

NUM_CTX = 16384        # same context for every model, for a fair comparison
# None = use each model's own recommended sampling settings (from its Ollama
# Modelfile). A number such as 0 forces that temperature for every model, but
# 0 can trap some models (e.g. Gemma 4) in endless repetition loops.
TEMPERATURE = None
# Upper limit on tokens per answer (thinking + code). Stops a model that is
# stuck in a loop after a few minutes instead of running until the context fills.
NUM_PREDICT = 8192
REQUEST_TIMEOUT_S = 900
TEST_TIMEOUT_S = 20
COOLDOWN_S = 60        # pause between models so the fanless Air cools down

# ------------------------------------------------------------------- tasks --
TASKS = [
    {
        "name": "reverse_complement",
        "func": "reverse_complement",
        "prompt": (
            "Write a Python function reverse_complement(seq: str) -> str that returns "
            "the reverse complement of a DNA sequence. Input is uppercase and may "
            "contain A, C, G, T and N; N stays N."
        ),
        "tests": [
            'reverse_complement("ATGC") == "GCAT"',
            'reverse_complement("AAAACCCGGT") == "ACCGGGTTTT"',
            'reverse_complement("ANTT") == "AANT"',
            'reverse_complement("") == ""',
        ],
    },
    {
        "name": "gc_content",
        "func": "gc_content",
        "prompt": (
            "Write a Python function gc_content(seq: str) -> float that returns the "
            "fraction (0 to 1) of G and C among the A, C, G, T characters of a DNA "
            "sequence. Ignore case. Ignore any other characters such as N or '-'. "
            "Return 0.0 if there are no A, C, G or T characters."
        ),
        "tests": [
            'abs(gc_content("GGCC") - 1.0) < 1e-9',
            'abs(gc_content("ATGC") - 0.5) < 1e-9',
            'abs(gc_content("atgcNN--") - 0.5) < 1e-9',
            'gc_content("NNNN") == 0.0',
            'abs(gc_content("AAAG") - 0.25) < 1e-9',
        ],
    },
    {
        "name": "parse_fasta",
        "func": "parse_fasta",
        "prompt": (
            "Write a Python function parse_fasta(text: str) -> dict that parses "
            "FASTA-formatted text and returns {id: sequence}. The id is the first "
            "word after '>'. Sequences can span several lines and must be joined "
            "with all whitespace removed. Ignore blank lines."
        ),
        "tests": [
            'parse_fasta(">s1 desc\\nACGT\\nAC\\n>s2\\nGG\\n") == {"s1": "ACGTAC", "s2": "GG"}',
            'parse_fasta("\\n>a\\nAC GT\\n\\n>b x y\\nT\\n") == {"a": "ACGT", "b": "T"}',
            'parse_fasta("") == {}',
        ],
    },
    {
        "name": "translate",
        "func": "translate",
        "prompt": (
            "Write a Python function translate(dna: str) -> str that translates a DNA "
            "sequence (uppercase) into a protein using the standard genetic code, "
            "codon by codon from the first base. Write stop codons as '*' and keep "
            "translating after them. Ignore a trailing incomplete codon. "
            "Do not use Biopython; write the codon table yourself."
        ),
        "tests": [
            'translate("ATGGCCTAA") == "MA*"',
            'translate("ATGTTTGG") == "MF"',
            'translate("TGGTGATAGTAA") == "W***"',
            'translate("ATGAAACCCGGGTTTTAC") == "MKPGFY"',
            'translate("") == ""',
        ],
    },
    {
        "name": "kmer_counts",
        "func": "kmer_counts",
        "prompt": (
            "Write a Python function kmer_counts(seq: str, k: int) -> dict that "
            "returns a dict mapping every k-mer (overlapping) in the sequence to how "
            "many times it occurs. Return an empty dict if k is larger than the "
            "sequence or k < 1."
        ),
        "tests": [
            'kmer_counts("AAAA", 2) == {"AA": 3}',
            'kmer_counts("ACGT", 2) == {"AC": 1, "CG": 1, "GT": 1}',
            'kmer_counts("ACG", 5) == {}',
            'kmer_counts("ACG", 0) == {}',
            'kmer_counts("ATATA", 3) == {"ATA": 2, "TAT": 1}',
        ],
    },
    {
        "name": "longest_orf",
        "func": "longest_orf",
        "prompt": (
            "Write a Python function longest_orf(seq: str) -> str that finds the "
            "longest open reading frame in an uppercase DNA sequence, searching all "
            "three frames on BOTH strands. An ORF starts with ATG and ends at the "
            "first in-frame stop codon (TAA, TAG, TGA); ORFs without a stop codon "
            "do not count. Return the translated protein of the longest ORF without "
            "the stop '*' (standard genetic code), or '' if there is none. "
            "Do not use Biopython."
        ),
        "tests": [
            'longest_orf("CCATGAAATTTTAGCC") == "MKF"',
            'longest_orf("ATGTAATTAAGCAGCAGCCAT") == "MAAA"',
            'longest_orf("CCCCCC") == ""',
            'longest_orf("ATGAAAAAA") == ""',
        ],
    },
    {
        # Rosalind PDPL, "Creating a Restriction Map" (the turnpike problem):
        # https://rosalind.info/problems/pdpl/
        # Several answers can be correct (e.g. the mirror image), so each test
        # checks that the returned positions give exactly the input distances.
        "name": "rosalind_pdpl",
        "func": "restriction_map",
        "prompt": (
            "Solve this problem (Rosalind 'Creating a Restriction Map'). "
            "Write a Python function restriction_map(L: list) -> list. L is a "
            "multiset (a list, possibly with repeats) of n*(n-1)/2 positive integers "
            "for some n. Return a list X of n nonnegative integers, containing 0, "
            "in ascending order, such that the multiset of all positive differences "
            "between pairs of elements of X equals L. Any valid X is accepted. "
            "It must stay fast for n up to 20 (190 distances). "
            "Example: restriction_map([2, 2, 3, 3, 4, 5, 6, 7, 8, 10]) could return "
            "[0, 2, 4, 7, 10]."
        ),
        "setup": (
            "def _valid(x, L):\n"
            "    import itertools\n"
            "    x = list(x)\n"
            "    if not all(isinstance(v, int) and v >= 0 for v in x) or 0 not in x:\n"
            "        return False\n"
            "    d = sorted(abs(a - b) for a, b in itertools.combinations(x, 2))\n"
            "    return d == sorted(L)\n"
        ),
        "tests": [
            "_valid(restriction_map([2, 2, 3, 3, 4, 5, 6, 7, 8, 10]), [2, 2, 3, 3, 4, 5, 6, 7, 8, 10])",
            "_valid(restriction_map(" + str(_L6 := [1, 4, 5, 5, 5, 6, 10, 11, 16, 16, 17, 21, 21, 22, 26]) + "), " + str(_L6) + ")",
            "_valid(restriction_map(" + str(_L10 := [4, 5, 6, 8, 10, 11, 13, 15, 18, 19, 20, 22, 28, 28, 31, 34, 37, 37, 39, 41, 41, 42, 47, 47, 48, 52, 52, 56, 57, 59, 61, 62, 65, 67, 69, 70, 75, 78, 89, 93, 98, 104, 106, 109, 117]) + "), " + str(_L10) + ")",
            "_valid(restriction_map(" + str(_L16 := [1, 2, 3, 5, 5, 7, 8, 9, 9, 11, 11, 14, 16, 16, 17, 19, 20, 25, 27, 28, 31, 32, 33, 33, 36, 39, 40, 44, 45, 47, 51, 60, 60, 64, 65, 67, 68, 68, 70, 72, 75, 77, 79, 79, 84, 88, 91, 93, 94, 95, 99, 99, 100, 100, 103, 104, 104, 105, 107, 108, 108, 115, 124, 151, 154, 159, 159, 166, 168, 168, 170, 171, 173, 175, 176, 178, 179, 182, 184, 187, 187, 192, 195, 198, 198, 199, 203, 207, 208, 215, 218, 219, 223, 226, 236, 238, 243, 245, 247, 252, 254, 258, 259, 259, 263, 270, 275, 276, 277, 278, 283, 286, 287, 290, 291, 292, 302, 303, 322, 323]) + "), " + str(_L16) + ")",
        ],
    },
]

PROMPT_SUFFIX = (
    "\n\nUse only the Python standard library. Reply with only the code, in a "
    "single ```python code block, with no explanation and no example usage."
)


# ----------------------------------------------------------------- helpers --
def ollama_post(path, payload, timeout=REQUEST_TIMEOUT_S):
    req = urllib.request.Request(
        OLLAMA + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        # Show Ollama's own message (e.g. "model not found") instead of a bare code
        body = e.read().decode(errors="replace").strip()
        raise RuntimeError(f"HTTP {e.code}: {body[:300]}") from None


def ollama_get(path, timeout=10):
    with urllib.request.urlopen(OLLAMA + path, timeout=timeout) as resp:
        return json.loads(resp.read())


def unload(model):
    try:
        ollama_post("/api/generate", {"model": model, "keep_alive": 0}, timeout=60)
    except Exception:
        pass


def load(model):
    """Load the model (with the benchmark's context size, so the first task
    does not trigger a reload) and return the load time in seconds. Keeping
    loading out of the task timings makes 'Total time' fair."""
    t0 = time.time()
    ollama_post("/api/generate",
                {"model": model, "options": {"num_ctx": NUM_CTX}, "keep_alive": "15m"})
    return time.time() - t0


def check_setup():
    """Stop early with a clear message if Ollama is not running; skip models
    that are not installed; unload anything already in memory."""
    try:
        installed = {m["name"] for m in ollama_get("/api/tags").get("models", [])}
    except Exception as e:
        sys.exit(f"Cannot reach Ollama at {OLLAMA} ({e}). Is the Ollama app running?")

    def found(name):
        last = name.split("/")[-1]
        return name in installed or (":" not in last and name + ":latest" in installed)

    models = [m for m in MODELS if found(m)]
    for m in MODELS:
        if m not in models:
            print(f"Skipping {m}: not installed (check the name with 'ollama list').")

    try:
        for m in ollama_get("/api/ps").get("models", []):
            print(f"Unloading {m['name']} (was already in memory).")
            unload(m["name"])
    except Exception:
        pass
    return models


def extract_code(text, func):
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    # Any language tag (python, Python, py, python3...) or none
    blocks = re.findall(r"```[ \t]*[A-Za-z0-9_+-]*[ \t]*\r?\n(.*?)```", text, flags=re.S)
    for block in blocks:
        if f"def {func}" in block:
            return block
    if blocks:
        return blocks[0]
    return text


def run_tests(code, tests, setup=""):
    """Run each test in its own Python process (so a crash or a too-slow
    answer on one test does not cost the others); return number passed.

    The model's code is saved as solution.py and imported, so an
    'if __name__ == "__main__":' block in it (example usage, input(),
    sys.exit()) does not run. stdin is closed so nothing can wait for input."""
    passed = 0
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "solution.py"), "w") as f:
            f.write(code)
        for i, t in enumerate(tests):
            harness = (
                "import os as _os, sys as _sys\n"
                "_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))\n"
                "from solution import *\n"
                + setup + "\n"
                f"try:\n    _ok = bool({t})\nexcept Exception:\n    _ok = False\n"
                "print('__RESULT__', int(_ok))\n"
            )
            path = os.path.join(tmp, f"test_{i}.py")
            with open(path, "w") as f:
                f.write(harness)
            try:
                out = subprocess.run(
                    [sys.executable, "-I", path],
                    cwd=tmp, capture_output=True, text=True,
                    stdin=subprocess.DEVNULL, timeout=TEST_TIMEOUT_S,
                )
            except subprocess.TimeoutExpired:
                continue
            m = re.search(r"__RESULT__ (\d)", out.stdout)
            passed += int(m.group(1)) if m else 0
    return passed


def safe_name(s):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s)


def short_name(model):
    """'hf.co/JetBrains/Mellum2.1-...-GGUF:Q6_K' -> 'Mellum2.1-...:Q6_K'"""
    m = model.replace("hf.co/", "")
    if "/" in m:
        m = m.split("/", 1)[1]
    return m.replace("-GGUF", "")


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


# -------------------------------------------------------------------- plot --
def make_plot(rows, path="bench_plot.png"):
    """Summary figure: score, speed and total time per model, plus a
    per-task grid. Needs matplotlib (pip install matplotlib)."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np
    except ImportError:
        print("\nmatplotlib is not installed, so no plot was made. "
              "Install it with: pip install matplotlib")
        return

    models = list(dict.fromkeys(r[0] for r in rows))
    tasks = list(dict.fromkeys(r[1] for r in rows))
    n, k = len(models), len(tasks)
    if n == 0:
        print("No results to plot.")
        return

    score, speed, secs = [], [], []
    frac = np.full((n, k), np.nan)
    cell_text = [["" for _ in tasks] for _ in models]
    for i, m in enumerate(models):
        r = [x for x in rows if x[0] == m]
        passed = sum(_num(x[2]) or 0 for x in r)
        total = sum(_num(x[3]) or 0 for x in r)
        score.append(100 * passed / total if total else 0.0)
        sp = [_num(x[4]) for x in r if _num(x[4])]          # skip errors / zeros
        speed.append(sum(sp) / len(sp) if sp else 0.0)
        secs.append(sum(_num(x[6]) or 0 for x in r))
        for x in r:
            j = tasks.index(x[1])
            p, t = _num(x[2]) or 0, _num(x[3]) or 0
            if t:
                frac[i, j] = p / t
                cell_text[i][j] = f"{int(p)}/{int(t)}"
            if len(x) > 7 and x[7]:
                if x[7].startswith("no answer"):
                    cell_text[i][j] = "no answer"
                elif x[7].startswith("answer cut off"):
                    pass                      # keep the score; code may still work
                else:
                    cell_text[i][j] = "error"

    labels = [short_name(m) for m in models]

    # Three sizes: 9 pt titles/axis labels, 8 pt annotations, 7 pt ticks.
    plt.rcParams.update({
        "font.size": 9, "axes.titlesize": 9, "axes.labelsize": 9,
        "xtick.labelsize": 7, "ytick.labelsize": 7,
        "axes.titlelocation": "left",
        "axes.spines.top": False, "axes.spines.right": False,
    })

    fig = plt.figure(figsize=(7.2, 1.9 + 0.62 * n + 0.6))
    gs = fig.add_gridspec(2, 3, height_ratios=[1, 1.15], hspace=0.75, wspace=0.12)
    axes_top = [fig.add_subplot(gs[0, 0])]
    axes_top += [fig.add_subplot(gs[0, c], sharey=axes_top[0]) for c in (1, 2)]
    ax_grid = fig.add_subplot(gs[1, :])

    y = np.arange(n)
    bar_color = "#3B6EA5"
    panels = [
        (score, "Tests passed", "% of tests passed  (higher = better)", "{:.0f}%", 100),
        (speed, "Generation speed", "tokens / second  (higher = better)", "{:.0f}", None),
        (secs, "Total time", "seconds for all tasks  (lower = better)", "{:.0f} s", None),
    ]
    for c, (ax, (vals, title, xlabel, fmt, xmax)) in enumerate(zip(axes_top, panels)):
        ax.barh(y, vals, color=bar_color, height=0.6)
        top = xmax if xmax else (max(vals) if max(vals) > 0 else 1)
        ax.set_xlim(0, top * 1.32)
        for yi, v in zip(y, vals):
            ax.text(v + top * 0.02, yi, fmt.format(v), va="center", fontsize=8)
        ax.set_title(title)
        ax.set_xlabel(xlabel, fontsize=7)
        ax.text(-0.04 if c else -0.04, 1.12, "abc"[c], transform=ax.transAxes,
                fontsize=10, fontweight="bold", ha="right", va="bottom")
        if c:
            ax.tick_params(labelleft=False)
    axes_top[0].set_yticks(y)
    axes_top[0].set_yticklabels(labels)
    axes_top[0].invert_yaxis()

    im = ax_grid.imshow(np.nan_to_num(frac, nan=0.0), cmap="viridis",
                        vmin=0, vmax=1, aspect="auto")
    for i in range(n):
        for j in range(k):
            v = frac[i, j]
            color = "white" if (np.isnan(v) or v < 0.6) else "black"
            ax_grid.text(j, i, cell_text[i][j] or "n.d.", ha="center",
                         va="center", fontsize=8, color=color)
    ax_grid.set_xticks(range(k))
    ax_grid.set_xticklabels([t.replace("_", " ") for t in tasks], rotation=20, ha="right",
                            rotation_mode="anchor")
    ax_grid.set_yticks(range(n))
    ax_grid.set_yticklabels(labels)
    ax_grid.tick_params(length=0)
    for s in ax_grid.spines.values():
        s.set_visible(False)
    ax_grid.set_title("Tests passed per task")
    ax_grid.text(-0.01, 1.08, "d", transform=ax_grid.transAxes, fontsize=10,
                 fontweight="bold", ha="right", va="bottom")
    cbar = fig.colorbar(im, ax=ax_grid, fraction=0.025, pad=0.01)
    cbar.set_label("fraction passed", fontsize=8)
    cbar.ax.tick_params(labelsize=7)

    fig.savefig(path, dpi=200, bbox_inches="tight")
    plt.close(fig)
    print(f"Plot saved: {path}")


def read_csv(path):
    with open(path, newline="") as f:
        r = list(csv.reader(f))
    return r[1:]


def latest_csv():
    runs = sorted(glob.glob(os.path.join("bench_runs", "*", "results.csv")))
    if runs:
        return runs[-1]
    if os.path.exists("bench_results.csv"):          # file from an older version
        return "bench_results.csv"
    sys.exit("No results found. Run the benchmark first.")


def print_summary(rows, models):
    print("\n================ SUMMARY ================")
    print(f"{'model':<55} {'score':>9} {'avg tok/s':>10} {'total s':>9}")
    for model in models:
        r = [x for x in rows if x[0] == model]
        if not r:
            continue
        passed = sum(_num(x[2]) or 0 for x in r)
        total = sum(_num(x[3]) or 0 for x in r)
        speeds = [_num(x[4]) for x in r if _num(x[4])]
        secs = sum(_num(x[6]) or 0 for x in r)
        avg = sum(speeds) / len(speeds) if speeds else 0
        done = f"   ({len(r)}/{len(TASKS)} tasks)" if len(r) < len(TASKS) else ""
        print(f"{model:<55} {int(passed):>4}/{int(total):<4} {avg:>10.1f} {secs:>9.0f}{done}")


# -------------------------------------------------------------------- main --
def main():
    models = check_setup()
    if not models:
        sys.exit("None of the models in MODELS are installed.")

    # Each run gets its own folder, so earlier results are never overwritten.
    run_dir = os.path.join("bench_runs", time.strftime("%Y-%m-%d_%H-%M-%S"))
    out_dir = os.path.join(run_dir, "outputs")
    os.makedirs(out_dir, exist_ok=True)
    csv_path = os.path.join(run_dir, "results.csv")
    print(f"Saving to {run_dir}/")

    rows = []
    current = None
    with open(csv_path, "w", newline="") as csv_file:
        writer = csv.writer(csv_file)
        writer.writerow(["model", "task", "passed", "total", "tokens_per_s",
                         "output_tokens", "seconds", "error"])
        csv_file.flush()

        def record(row):
            # Write each result immediately, so a crash or Ctrl+C keeps it.
            rows.append(row)
            writer.writerow(row)
            csv_file.flush()

        try:
            for i, model in enumerate(models):
                if i > 0:
                    print(f"\nCooling down for {COOLDOWN_S} s...")
                    time.sleep(COOLDOWN_S)
                print(f"\n=== {model} ===")
                current = model

                try:
                    print(f"  loading... {load(model):.0f} s")
                except Exception as e:
                    print(f"  could not load: {e}")
                    for task in TASKS:
                        record([model, task["name"], 0, len(task["tests"]),
                                "", "", "", f"load failed: {e}"])
                    unload(model)
                    current = None
                    continue

                for task in TASKS:
                    payload = {
                        "model": model,
                        "messages": [{"role": "user",
                                      "content": task["prompt"] + PROMPT_SUFFIX}],
                        "stream": False,
                        "keep_alive": "15m",
                        "options": {"num_ctx": NUM_CTX, "num_predict": NUM_PREDICT},
                    }
                    if TEMPERATURE is not None:
                        payload["options"]["temperature"] = TEMPERATURE
                    if model in THINK:
                        payload["think"] = THINK[model]

                    t0 = time.time()
                    try:
                        resp = ollama_post("/api/chat", payload)
                    except Exception as e:
                        print(f"  {task['name']:<20} ERROR: {e}")
                        record([model, task["name"], 0, len(task["tests"]),
                                "", "", "", str(e)])
                        continue
                    wall = time.time() - t0

                    msg = resp.get("message", {})
                    answer = msg.get("content", "") or ""
                    thinking = msg.get("thinking")
                    out_file = os.path.join(out_dir, f"{safe_name(model)}__{task['name']}.txt")
                    with open(out_file, "w") as f:
                        if thinking:
                            f.write("### THINKING\n" + thinking + "\n\n### ANSWER\n")
                        f.write(answer)

                    code = extract_code(answer, task["func"])
                    passed = run_tests(code, task["tests"], task.get("setup", ""))
                    total = len(task["tests"])

                    ev_n = resp.get("eval_count", 0)
                    ev_ns = resp.get("eval_duration", 0)
                    tps = ev_n / (ev_ns / 1e9) if ev_ns else 0.0

                    note = ""
                    if not answer.strip():
                        note = ("no answer: hit token limit (stuck thinking?)"
                                if resp.get("done_reason") == "length" else "no answer")
                    elif resp.get("done_reason") == "length":
                        note = "answer cut off at token limit"

                    print(f"  {task['name']:<20} {passed}/{total} tests   "
                          f"{tps:5.1f} tok/s   {ev_n:5d} tokens   {wall:6.1f} s"
                          + (f"   [{note}]" if note else ""))
                    record([model, task["name"], passed, total,
                            round(tps, 1), ev_n, round(wall, 1), note])

                unload(model)
                current = None

        except KeyboardInterrupt:
            print("\n\nStopped by you (Ctrl+C). Keeping the results so far.")
        finally:
            if current:
                print(f"Unloading {current}...")
                unload(current)

    print_summary(rows, models)
    print(f"\nResults: {csv_path}\nRaw answers: {out_dir}/")
    make_plot(rows, os.path.join(run_dir, "plot.png"))


if __name__ == "__main__":
    # Redraw the plot from an earlier run without re-running the models:
    #     python3 bench_models.py --plot-only                  (latest run)
    #     python3 bench_models.py --plot-only path/to/results.csv
    if len(sys.argv) > 1 and sys.argv[1] == "--plot-only":
        path = sys.argv[2] if len(sys.argv) > 2 else latest_csv()
        make_plot(read_csv(path), os.path.join(os.path.dirname(path) or ".", "plot.png"))
    else:
        main()