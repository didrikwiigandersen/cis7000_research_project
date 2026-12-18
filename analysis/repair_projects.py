"""Separate successful and unsuccessful V1 C3 runs. The unit is a complete workflow."""
from collections import defaultdict
import gzip
import json
from statistics import fmean

from .analyze import require, save
from .report import read_rows

PROJECTS={"c3_t01":"jq","c3_t02":"NetworkX","c3_t03":"fmt","c3_t04":"ripgrep","c3_t05":"yaml-cpp"}


def repair_projects(data, output):
    with gzip.open(data/"events.json.gz") as f:
        events={e["id"]:e for e in json.load(f) if e["version"]=="v1" and e["task"] in PROJECTS}
    ops={(r["id"],int(r["step"])):r for r in read_rows(data/"c3_operations.csv")}
    require({(key,b["step"]) for key,e in events.items() for b in e["tools"]}==set(ops),"C3 labels")
    profiles={(r["id"],int(r["cores"])):r for r in read_rows(output/"profiles.csv")
              if r["id"] in events}
    results,blocks=[],[]
    by_key=defaultdict(list)
    for key,rec in sorted(events.items()):
        if (key,1) not in profiles:
            continue
        def selected(n):
            row=profiles[key,n]
            rep,=[s for s in rec["replays"] if s["cores"]==n and s["rep"]==int(row["selected_rep"])]
            return {b["step"]:b["wall"] for b in rep["blocks"]}
        low,high=selected(1),selected(64)
        def active(n):
            by_step=defaultdict(list)
            for rep in rec["replays"]:
                if rep["cores"]==n:
                    for block in rep["blocks"]:
                        by_step[block["step"]].append(block)
            values={}
            for step,rows in by_step.items():
                require(len(rows)==3,"Repetitions per block")
                seconds=sum(r["wall"] for r in rows)
                values[step]=sum(r["cpu"] for r in rows)/seconds if seconds else ""
            return values
        active_one,active_many=active(1),active(64)
        a,b=[float(profiles[key,n]["workflow"]) for n in (1,64)]
        require(abs((a-b)-(sum(low.values())-sum(high.values())))<1e-7,"Unmatched latency change")
        task,grade=rec["task"],rec["grade"]
        by_key[task,grade].append((a,b))
        results.append(dict(id=key,project=PROJECTS[task],grade=grade,one_core_s=a,cores_64_s=b,saved_s=a-b))
        for step in low:
            blocks.append(dict(**ops[key,step],project=PROJECTS[task],grade=grade,
                               one_core_s=low[step],cores_64_s=high[step],saved_s=low[step]-high[step],
                               active_at_1=active_one[step],active_at_64=active_many[step]))
    display=[]
    for task,project in PROJECTS.items():
        line=dict(project=project)
        for grade in ("pass","fail"):
            pairs=by_key[task,grade]
            line[grade+"_runs"]=len(pairs)
            for i,n in enumerate((1,64)):
                line[f"{grade}_seconds_{n}"]=f"{fmean(p[i] for p in pairs):.2f}" if pairs else ""
            if pairs:
                x,y=map(fmean,zip(*pairs))
                line[grade+"_reduction_pct"]=f"{100*(1-y/x):.1f}" if abs(100*(1-y/x))>=0.05 else "0.0"
            else:
                line[grade+"_reduction_pct"]=""
        display.append(line)
    save(output/"repair_projects.csv",display)
    save(output/"repair_runs.csv",results)
    save(output/"repair_blocks.csv",blocks)
    require([list(r.values())[1:4]+list(r.values())[5:8] for r in display]==[
        [1,"59.56","36.14",1,"20.07","20.08"], [0,"","",2,"47.78","47.90"],
        [0,"","",3,"236.98","106.73"], [0,"","",3,"82.71","41.93"],
        [2,"107.62","49.02",1,"69.11","38.39"]],"C3 project means")
    by_block={(r["id"],int(r["step"])):r for r in blocks}
    def change(run,step):
        return by_block[("v1_c3_t0"+run,step)]["saved_s"]
    require(round(change("1_3",13),2)==18.96 and round(change("1_3",38),2)==4.12,"jq checks")
    require(round(change("5_2",24)+change("5_2",39),2)==57.34,"yaml-cpp checks")
    require([round(r["saved_s"],2) for r in results if r["grade"]=="pass"]==[23.43,87.17,30.02],"Successful attempts")
    require(all(v["operation"]=="echo" for (run,step),v in ops.items() if run=="v1_c3_t02_3"),"NetworkX commands")
    require(sum(r["operation"]=="pytest without explicit parallel workers" for r in blocks if r["project"]=="NetworkX")==8,"NetworkX checks")
    require([round(change("4_1",9),2),round(change("4_2",14),2)]==[42.96,41.36],"Cargo checks")
    require(round(next(x["saved_s"] for x in results if x["id"]=="v1_c3_t04_3"),2)==0.19,"ripgrep no release build")
    require([round(change("3_1",3),2),round(change("3_1",36),2)]==[135.27,-29.00],"fmt checks")
    require(round(by_block["v1_c3_t03_1",36]["active_at_64"],2)==19.69,"fmt failed build CPU time")
    require(round(float(profiles["v1_c3_t02_2",64]["active"]),2)==0.58,"NetworkX tool CPU time")
    print("PASS C3 project means and block timing checks for 3 passing and 10 failing runs.")
