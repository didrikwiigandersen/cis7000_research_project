"""Build the per-project comparisons and the quantitative table from replay results."""
from collections import defaultdict
import csv
from statistics import mean

from .analyze import CORES, save, subset, require


def read_rows(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def project_gains(folder, scaling):
    by_key=defaultdict(list)
    for r in read_rows(folder/"profiles.csv"):
        if (r["version"],r["grade"],r["category"]) == ("v1","pass","C3"):
            by_key[r["task"],int(r["cores"])].append(float(r["workflow"]))
    values={}
    for task, count in [("c3_t01",1), ("c3_t05",2)]:
        for n in CORES:
            sample=by_key[task,n]
            require(len(sample)==count, "Missing C3 recordings")
            values[task,n]=mean(sample)
    gains=[]
    for n,m in zip(CORES, CORES[1:]):
        jq,yaml=[values[t,n]-values[t,m] for t in ("c3_t01","c3_t05")]
        gains.append(dict(from_cores=n,to_cores=m,jq_seconds_saved=jq,
                          yaml_cpp_seconds_saved=yaml,equal_weight_seconds_saved=(jq+yaml)/2))
    save(folder/"figure_3_gains.csv",gains)
    rows=subset(scaling,version="v1",category="C3")
    require(len(rows)==len(CORES), "C3 allocation count")
    for r in rows:
        pooled=mean(values[t,r['cores']] for t in ("c3_t01","c3_t05"))
        require(abs(r["workflow"]-pooled)<1e-8,"Inconsistent project means")
    return gains


def repair_table(folder, scaling):
    """Detailed C3 repair timings rounded for display."""
    table=[]
    for r in subset(scaling,version="v1",category="C3"):
        table.append(dict(allocated_cores=r["cores"], build_blocks_s=f"{r['build']:.2f}",
                          other_blocks_s=f"{r['other_tools']:.2f}",all_tools_s=f"{r['tools']:.2f}",
                          active_cores=f"{r['active']:.2f}",cpu_utilization_pct=f"{r['utilization']:.1f}"))
    save(folder/"repair_timings.csv",table)
    lines=[r"\begin{tabular*}{\linewidth}{@{\extracolsep{\fill}}rrrrrr@{}}",
           r"\toprule",r"Allocated cores & Build blocks (s) & Other blocks (s) & All tools (s) & Active cores & CPU utilization \\",
           r"\midrule"]
    for row in table:
        lines.append(" & ".join(map(str,row.values()))+r"\% \\")
    lines.extend([r"\bottomrule",r"\end{tabular*}"])
    (folder/"repair_timings.tex").write_text("\n".join(lines)+"\n",encoding="utf-8")
    return table


def workflow_metrics(folder, scaling):
    results=[]
    for c in ("C1","C2","C3"):
        by_n={r["cores"]:r for r in subset(scaling,version="v1",category=c)}
        def change(key,n):
            return by_n[1][key]-by_n[n][key]
        total=change("workflow",64)
        results.append(dict(category=c,seconds_saved_1_to_4=change("workflow",4),
            seconds_saved_1_to_64=total,seconds_saved_4_to_64=total-change("workflow",4),
            workflow_reduction_pct=100*total/by_n[1]["workflow"],
            share_of_savings_at_four_pct=100*change("workflow",4)/total,
            tool_share_at_one_pct=100*by_n[1]["tools"]/by_n[1]["workflow"],
            tool_reduction_pct=100*change("tools",64)/by_n[1]["tools"],
            pytest_savings_s=change("pytest",64) if c=="C2" else "",
            build_savings_s=change("build",64) if c=="C3" else "",
            build_share_of_savings_pct=100*change("build",64)/total if c=="C3" else ""))
    save(folder/"workflow_metrics.csv",results)
    return results
