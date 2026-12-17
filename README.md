# Local LLM coding benchmark for bioinformatics, on a MacBook Air M4 (24 GB)
## Mike Philippakis
A small, reproducible benchmark of local language models served by [Ollama](https://ollama.com)
on a fanless MacBook Air. Each model writes Python functions for common bioinformatics tasks;
the code is run against automatic tests, and speed and total time are recorded.

![Benchmark results](results/plot.png)

## TL;DR

| Rank | Model | Tests passed | Total time | Avg speed |
|---:|---|---:|---:|---:|
| 1 | **Mellum 2.1 12B-A2.5B Instruct** (Q6_K) | **30/30 (100%)** | **109 s** | **43 tok/s** |
| 2 | **gpt-oss 20B** (reasoning: medium) | **30/30 (100%)** | 304 s | 27 tok/s |
| 3 | Inkling 2 Mini (iq4) | 22/30 (73%) | 384 s + 2 time-outs | 15 tok/s |
| 4 | Ornith 9B | 21/30 (70%) | 757 s | 18 tok/s |
| 5 | Gemma 4 26B-A4B QAT | 19/30 (63%) | 1,119 s | 32 tok/s |
| 6 | Gemma 4 12B QAT "uncensored" (q4_k_m) | 17/30 (57%) | 3,196 s | 10 tok/s |

_**If you're interested on the output, [click here](bench_runs/2026-12-17_16-46-56/outputs/)**_

**Mellum 2.1 Instruct and gpt-oss 20B were the only models to pass every test.** Mellum was
about 3× faster because it answers directly, without a long reasoning phase. Most failures of
the other models were not wrong code but **reasoning loops** that used up the whole
8,192-token budget without producing an answer.

## Hardware and software

| | |
|---|---|
| Machine | MacBook Air, Apple M4, 10-core GPU, 24 GB unified memory |
| Cooling | Passive (fanless), so sustained load can cause thermal throttling |
| Runtime | Ollama v.0.40.23, one model loaded at a time |
| GPU memory | ~17.7 GB usable by the GPU by default on a 24 GB Mac |
| Date | 17 December 2026 |

## Models tested

| Model | Ollama name | Size on disk | Type |
|---|---|---:|---|
| Mellum 2.1 Instruct | `hf.co/JetBrains/Mellum2.1-12B-A2.5B-Instruct-GGUF:Q6_K` | 10 GB | MoE, 12B total / 2.5B active, coding model |
| gpt-oss 20B | `gpt-oss:20b` | 13 GB | MoE, ~21B total / ~3.6B active, reasoning model |
| Gemma 4 26B-A4B | `gemma4:26b-a4b-it-qat` | 15 GB | MoE, 26B total / ~4B active, multimodal, thinking |
| Ornith 9B | `ornith:9b` | 5.6 GB | Dense 9B, agentic-coding reasoning model |
| Gemma 4 12B uncensored | `baytout3/gemma4-12b-qat-uncensored-hauhaucs-balanced:q4_k_m` | 7.4 GB | Community fine-tune of Gemma 4 12B |
| Inkling 2 Mini | `batiai/inkling-2-mini:iq4` | 15 GB | Community 4-bit build; looped MoE (full model needs 32 GB+) |

## Method

Each model receives the same prompt for each task and must reply with a single Python code
block. The script extracts the code, saves it as a module and runs every test **in its own
Python process** (20 s limit per test, stdin closed), so one crash or slow test does not cost
the others. Partial credit is given per test.

**Settings (identical for all models):**

| Setting | Value |
|---|---|
| Context length (`num_ctx`) | 16,384 tokens |
| Max output per answer (`num_predict`) | 8,192 tokens (thinking + answer) |
| Sampling | Each model's own recommended defaults (no forced temperature) |
| Reasoning | gpt-oss: `medium`; all other models: their default |
| Request time-out | 900 s per task |
| Cooling break between models | 60 s |
| Model load time | Excluded from timings (model is loaded before the clock starts) |

### Tasks (7 tasks, 30 tests)

| Task | What the model must write | Tests |
|---|---|---:|
| `reverse_complement` | Reverse complement of DNA, keeping `N` | 4 |
| `gc_content` | GC fraction ignoring case and non-ACGT characters | 5 |
| `parse_fasta` | FASTA parser with multi-line sequences and blank lines | 3 |
| `translate` | DNA → protein with a hand-written codon table | 5 |
| `kmer_counts` | Overlapping k-mer counts, with edge cases | 5 |
| `longest_orf` | Longest ORF across all 6 reading frames, both strands | 4 |
| `rosalind_pdpl` | [Rosalind PDPL: Creating a Restriction Map](https://rosalind.info/problems/pdpl/) (turnpike problem), up to 16 sites / 120 distances | 4 |

For `rosalind_pdpl`, several answers can be correct (for example the mirror image), so the
tests check that the returned positions reproduce exactly the given distances instead of
comparing with one fixed answer. The largest case also rejects brute-force solutions that
are too slow. All tests were checked against reference solutions (correct code passes,
wrong code fails).

## Results

### Tests passed per task

| Model | rev. comp. | GC | FASTA | translate | k-mers | longest ORF | Rosalind PDPL | **Total** |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Mellum 2.1 Instruct | 4/4 | 5/5 | 3/3 | 5/5 | 5/5 | 4/4 | 4/4 | **30/30** |
| gpt-oss 20B | 4/4 | 5/5 | 3/3 | 5/5 | 5/5 | 4/4 | 4/4 | **30/30** |
| Inkling 2 Mini | 4/4 | 5/5 | 3/3 | 5/5 | 5/5 | time-out | time-out | **22/30** |
| Ornith 9B | 4/4 | 5/5 | 1/3 | 4/5 | 5/5 | 2/4 | no answer | **21/30** |
| Gemma 4 26B | 0/4 | 5/5 | 3/3 | 2/5 | 5/5 | no answer | 4/4 | **19/30** |
| Gemma 4 12B uncensored | 4/4 | 5/5 | 3/3 | no answer | 5/5 | no answer | no answer | **17/30** |

*no answer* = the model hit the 8,192-token limit while still reasoning and never wrote code.
*time-out* = no reply within 900 s.

### Speed and effort

| Model | Avg speed (tok/s) | Output tokens (all tasks) | Total time |
|---|---:|---:|---:|
| Mellum 2.1 Instruct | 42.9 | 4,341 | 109 s |
| gpt-oss 20B | 26.7 | 7,907 | 304 s |
| Inkling 2 Mini | 14.6 | 4,593 (5 tasks) | 384 s + 2 × 900 s time-outs |
| Ornith 9B | 18.0 | 11,886 | 757 s |
| Gemma 4 26B | 31.5 | 34,669 | 1,119 s |
| Gemma 4 12B uncensored | 10.3 | 32,130 | 3,196 s |

Raw per-task data: [`results/results.csv`](results/results.csv).

## Interpretation

**Mellum 2.1 Instruct is the best coding model on this machine.** It passed all 30 tests,
including both hard tasks, and finished the whole benchmark in under 2 minutes. It writes
short, direct answers (about 2,300 tokens for the Rosalind task, against about 7,900 for
Gemma 4 26B), which also keeps a fanless laptop cool. With only ~2.5B active parameters it
was the fastest model at ~43 tok/s.

**gpt-oss 20B is equally accurate and the most stable.** It also scored 30/30. It is slower
because it reasons before answering, but its speed stayed constant at ~27 tok/s for the whole
run, so it showed no sign of thermal throttling. It is the better choice when a task needs
explanation or step-by-step reasoning rather than only code.

**The Gemma models failed mainly through reasoning loops, not bad code.** Each *no answer*
means the model used all 8,192 tokens while still thinking. When Gemma 4 26B did answer, the
code was usually correct (it solved the Rosalind task). Its reasoning made it use about 8×
more tokens than Mellum. An earlier run at temperature 0 showed the same loop in extreme form
(one line repeated hundreds of times), which is why each model now uses its own sampling
defaults. Turning Gemma's thinking off for coding is likely to help.

**The uncensored Gemma 4 12B was both the slowest and the least accurate.** At ~10 tok/s it
was unexpectedly slow for a 7.4 GB model, and it looped on three of seven tasks. Community
fine-tunes that remove refusals can weaken a model's reasoning, which fits these results.

**Inkling 2 Mini is held back by the hardware, not necessarily by the model.** It answered
the five easier tasks correctly but slowed from ~18 to ~11 tok/s and then timed out on both
hard tasks. A 15 GB build leaves little room on a 24 GB Mac, and its looped architecture does
extra work for every token. The full model is designed for 32 GB+ machines, so these results
should not be read as a verdict on the model itself.

**Ornith 9B** made small logical mistakes (FASTA parsing, ORF search) and looped on the
Rosalind task. Mellum beat it on every task while being more than twice as fast.

### Limitations

- **One run.** Sampling is not deterministic, so a repeat could shift scores by a test or two.
  The tie between Mellum and gpt-oss and the gap to the other models are large enough to be
  meaningful, but small differences between the lower-ranked models are not.
- **Short, well-specified tasks.** The benchmark measures whether code runs correctly. It
  does not measure explanation quality, handling of vague requests, biology knowledge or
  long multi-file projects.
- **Thinking settings were left at defaults** (except gpt-oss). Models that loop may score
  higher with thinking turned off.
- **Thermal conditions.** The laptop is fanless; results on a machine with active cooling, or
  in a warmer room, may differ, especially for the slower models.
- **Community builds** (Gemma 12B uncensored, Inkling iq4) may perform differently from the
  official releases.

## Recommended setup for a 24 GB Apple Silicon Mac

| Use | Model |
|---|---|
| Writing code | Mellum 2.1 Instruct |
| Reasoning, explanations, web search | gpt-oss 20B |
| Images, figures, general chat | Gemma 4 26B (thinking off for coding) |

All three are mixture-of-experts models with few active parameters, so they run cool on a
fanless laptop, and each fits in GPU memory with 16K context when run one at a time.

## Reproduce

Requirements: Ollama running locally, Python 3.8+, and `matplotlib` for the plot
(the benchmark itself needs only the standard library).

```bash
# pull the models you want to compare, then edit MODELS at the top of the script
python3 bench_models.py                # runs the benchmark, saves results and plot
python3 bench_models.py --plot-only    # redraws the plot of the latest run
```

Each run is saved in `bench_runs/<date_time>/` with `results.csv`, `plot.png` and every raw
model answer in `outputs/`. Results are written as the run goes, so stopping with Ctrl+C
keeps what is finished.

**Note:** the script runs code written by the models. Each answer runs in a separate Python
process inside a temporary folder, with a time limit and no stdin, but review the script
before running it on a machine with sensitive data.

## Repository layout

```
.
├── README.md
├── bench_models.py
└── results/
    ├── results.csv
    └── plot.png
```
