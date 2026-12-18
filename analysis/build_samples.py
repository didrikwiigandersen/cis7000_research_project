"""Exploratory sample-level check. The workflow timing and utilization estimates are unchanged."""
from collections import defaultdict
from statistics import median
import csv
import gzip
import json
from .analyze import require, save


def summarize(data, tables):
    with gzip.open(data / "events.json.gz") as f:
        events=json.load(f)
    builds={(r["id"],int(t["step"])) for r in events
            if r["version"]=="v1" and r["grade"]=="pass" and r["task"].startswith("c3_")
            for t in r["tools"] if t.get("group")=="build"}
    require(len(builds)==5,"Build block count")
    groups=defaultdict(list)
    with (data / "c3_worker_samples_64.csv").open(newline="") as f:
        for row in csv.DictReader(f):
            groups[row["id"],int(row["rep"])].append(row)
    summary=[]
    for run,step in sorted(builds):
        for rep in range(3):
            polls=groups[run,rep]
            # A phase is tagged at the end of each sample. Both endpoints must
            # be in the same block so no boundary interval is attributed to it.
            values=[]
            for before,after in zip(polls,polls[1:]):
                require(int(after["poll"])==int(before["poll"])+1,"Out of order")
                if all(r["phase"]=="tool" and r["step"]==str(step) for r in (before,after)):
                    duration=float(after["interval_s"])
                    values.append(float(after["cpu_s"])/duration)
            require(len(values)>0,"No interior worker samples")
            summary.append(dict(id=run,step=step,rep=rep,cores=64,intervals=len(values),
                                below_two=sum(x<2 for x in values),above_eight=sum(x>8 for x in values),
                                median_active_cores=median(values),
                                max_active_cores=max(values)))
    save(tables / "c3_build_samples.csv",summary)
    require(len(summary)==15 and all(r["below_two"]*2>r["intervals"] and r["above_eight"]>=1 for r in summary),
            "C3 worker sample comparisons")
    print("PASS 15 initial or clean build executions at 64 cores. Each had over half of its intervals below two active cores and some above eight.")
