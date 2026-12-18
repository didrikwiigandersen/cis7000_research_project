# The Effect of CPU Core Allocation on Coding Agent Workflow Latency Across Task Types

**Research questions:** How does increasing the number of CPU cores available for tool execution affect end-to-end workflow latency for a coding agent using a locally served LLM, and does this effect vary by task type?

**Declaration:** Ishan Mungikar and I jointly developed the measurement harness as part of our ongoing research under the guidance of Dr. Robert Radway in Penn’s Department of Electrical and Systems Engineering. Our collaboration on the work presented in this paper was limited to the development of the measurement harness. I was solely responsible for conducting the experiments and analyzing the resulting measurements. The main experiment included 60 live runs across 20 coding tasks and 1,134 replay repetitions across seven CPU allocations as described in more detail in the final project paper.

## Reproduce the results

From the repository root, run the following in a Python 3.12 environment.

```sh
pip install -r requirements.txt
python3 reproduce.py
```

The script writes four experimental figures as PDFs and PNGs to `generated/figures/` and tables to `generated/tables/`. To regenerate only the tables without installing packages, run `python3 reproduce.py --numbers-only`. See [FIGURES.md](FIGURES.md) for the experimental figure filenames.

## Data

I extracted timings, CPU measurements, grades and replay outcomes from the recorded runs on Betty. [data/events.json.gz](data/events.json.gz) contains these runs. The CSV files included in the `data` folder contain additional build measurements, operation labels and replay checks. Reproduction uses the included data and requires no GPU or cluster access. Result and figure reproduction uses this data.

## AI Declaration
AI was used to assist in the development and testing of the measurement harness. Both Ishan and Didrik have reviewed every file. AI was also used to write parts of this README file and the [FIGURES.md](FIGURES.md) file. 

