# Reproduce the experimental figures

Use Python 3.12. If you already have the files, run the last two commands from the repository root.

```sh
git clone https://github.com/didrikwiigandersen/cis7000_research_project.git
cd cis7000_research_project
pip install -r requirements.txt
python3 reproduce.py
```

The script reads `data/events.json.gz` and saves each experimental figure as a PDF and PNG in `generated/figures/`. Figure numbers match the paper.

| Figure | Output filename | Values used | Drawing code |
| --- | --- | --- | --- |
| 1. Time spent on model calls and tools | `figure_1_live` | `live.csv`, V1 means excluding timeouts | [bars.py](analysis/bars.py) |
| 2. Estimated workflow latency by CPU allocation | `figure_2_workflow` | `allocation.csv`, V1, passing C1–C3 runs | [bars.py](analysis/bars.py) |
| 3. Time saved at each doubling of CPU cores | `figure_3_returns` | `figure_3_gains.csv`, `jq` and `yaml-cpp` | [returns.py](analysis/returns.py) |
| 5. Figure in Appendix D | `figure_5_web` | `allocation.csv`, V3 and V4, passing C4 runs | [bars.py](analysis/bars.py) |

The CSV files are in `generated/tables/`. Table 2 corresponds to `run_summary.csv` and Table 3 to `completion_rates.csv`.

To use the same PNG renderer as the paper, install Poppler and run `python3 reproduce.py --poppler`. The default renderer may differ slightly in text rendering and image dimensions.
