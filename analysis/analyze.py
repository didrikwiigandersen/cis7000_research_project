"""Recompute every plotted quantity from event-level observations."""
import argparse
from collections import defaultdict, Counter
import csv
import gzip
import json
from pathlib import Path
import random
from statistics import fmean, median, quantiles

CORES=(1,2,4,8,16,32,64)
LEVELS=("C1","C2","C3","C4")
DRAWS=10000
SEED=20261216

def require(ok,reason):
    if not ok:
        raise ValueError(reason)

def subset(rows,**kw):
    return [r for r in rows if all(r[k]==v for k,v in kw.items())]

def tasks(rows,key):
    by=defaultdict(list)
    for r in rows:
        by[r["task"]].append(r[key])
    return {name:fmean(by[name]) for name in sorted(by)}

def average(rows,key):
    return fmean(tasks(rows,key).values())

def count_tasks(rows):
    return len(set(x["task"] for x in rows))

def save(file,rows):
    with file.open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(rows)

def percent(a,b):
    return 100*(1-b/a)

def resample(data,fn):
    # Sample entire tasks. Each vector in data contains every relevant core count.
    n=len(data)
    if n<3:
        return None,None
    rng=random.Random(SEED)
    vals=[fn(rng.choices(data,k=n)) for _ in range(DRAWS)]
    p=quantiles(vals,n=1000,method="inclusive")
    return p[24],p[974]

def process(raw):
    live,profile=[],[]
    require(len(set(r["id"] for r in raw))==len(raw),"Duplicate attempt")
    expected={"v1":60, "v2":30, "v3":15, "v4":15}
    supplied=Counter(r["version"] for r in raw)
    require(set(supplied) in ({"v1","v2"}, {"v1","v2","v3"}, set(expected))
            and all(expected[v]==n for v,n in supplied.items()),"Incomplete or unknown protocol")
    for r in raw:
        c=r["task"][:2].upper()
        tools=sum(e["wall"] for e in r["tools"])
        model=sum(r["model"])
        timeout=any(e["timed_out"] for e in r["tools"])
        reps=r["replays"]
        eligible=tools>0 and not timeout
        if eligible:
            require(len(reps)==21 and {(p["cores"],p["rep"]) for p in reps}==
                    {(n,i) for n in CORES for i in range(3)},"Incomplete replay grid for "+r["id"])
        else:
            require(not reps,"Unexpected extra replay")
        require(all(p["valid"] in (0,1) and p["valid"] == int(not p["exclusion"]) for p in reps),
                "Invalid exclusion flags")
        matched=bool(reps) and all(p["valid"] for p in reps)
        label=dict(id=r["id"],version=r["version"],category=c,task=r["task"],
                   grade=r["grade"],audit=r["audit"])
        live.append(dict(**label,stop=r["stop"],c4_evidence=r.get("c4_evidence",""),
                         rejected_multi=r.get("rejected_multi",""),model=model,tools=tools,elapsed=r["elapsed"],
                         timeout=int(timeout),longer=int(tools>model),
                         matched=int(matched),eligible=int(eligible)))
        if not matched:
            continue
        classified={e["step"]:e.get("group","other") for e in r["tools"]}
        for n in CORES:
            triples=[]
            for rep in subset(reps,cores=n):
                seq=rep["blocks"]
                require([b["step"] for b in seq]==list(classified),"Replay steps")
                seconds=sum(x["wall"] for x in seq)
                cpu=sum(x["cpu"] for x in seq)
                triples.append((seconds,cpu,rep["rep"],seq))
            ordered=sorted(triples,key=lambda t:(t[0],t[2]))
            t,_,idx,selected=ordered[1]
            active=sum(item[1] for item in triples)/sum(item[0] for item in triples)
            def sumgroup(k):
                return sum(b["wall"] for b in selected if classified[b["step"]]==k)
            if n==1:
                first=t
            profile.append(dict(**label,cores=n,tools=t,model=model,workflow=r["elapsed"]-tools+t,
                                active=active,utilization=100*active/n,speedup=first/t,
                                selected_rep=idx,build=sumgroup("build"),pytest=sumgroup("pytest"),
                                other_tools=t-sumgroup("build"),min_tool=ordered[0][0],max_tool=ordered[2][0]))
    return live,profile

def coverage(raw,live,profile,out):
    """Report both individually valid repetitions and complete recording profiles."""
    records={x["id"]:x for x in live}
    by_id={x["id"]:x for x in subset(profile,cores=8)}
    repetitions=[]
    for rec in raw:
        for rep in rec["replays"]:
            repetitions.append(dict(
                **{k:rec[k] for k in ("version","task","id","grade","audit")},
                cores=rep["cores"],rep=rep["rep"],valid=rep["valid"],exclusion=rep["exclusion"],
                retained=records[rec["id"]]["matched"],
                wall=sum(b["wall"] for b in rep["blocks"]),cpu=sum(b["cpu"] for b in rep["blocks"])))
    save(out/"repetitions.csv",repetitions)
    def counts(rows):
        passes=subset(rows,grade="pass")
        matched=subset(rows,matched=1)
        matched_passes=subset(matched,grade="pass")
        # Only C3 and C4 have submission audits. Separate their denominators from all grader passes.
        assessed=[r for r in passes if r["audit"]!="unaudited"]
        return dict(attempts=len(rows),passes=len(passes),passes_assessed=len(assessed),
                    audited_passes=len(subset(assessed,audit="verified")),
                    eligible=len(subset(rows,eligible=1)),matched=len(matched),matched_passes=len(matched_passes),
                    matched_passes_assessed=len(subset(assessed,matched=1)),
                    matched_audited_passes=len(subset(matched_passes,audit="verified")))
    def agreement(rows):
        delta=[by_id[r["id"]]["tools"]-r["tools"] for r in rows]
        agree=sum(r["longer"]==(by_id[r["id"]]["tools"]>r["model"]) for r in rows)
        return agree, median(map(abs,delta)) if delta else None
    protocols,by_task=[],[]
    for ver in sorted(set(x["version"] for x in live)):
        rows=subset(live,version=ver)
        reps=subset(repetitions,version=ver)
        matches=subset(rows,matched=1)
        good=subset(matches,grade="pass")
        agreements,difference=agreement(matches)
        agreements_pass,difference_pass=agreement(good)
        valid=sum(r["valid"] for r in reps)
        reasons=Counter(s for r in reps if r["exclusion"] for s in r["exclusion"].split(","))
        protocols.append(dict(version=ver,**counts(rows),passing_tasks=count_tasks(subset(rows,grade="pass")),
            matched_passing_tasks=count_tasks(good),measured_repetitions=len(reps),valid_repetitions=valid,
            invalid_repetitions=len(reps)-valid,retained_repetitions=len(matches)*21,
            rc_mismatch=reasons["rc_mismatch"],source_mismatch=reasons["source_mismatch"],
            grade_mismatch=reasons["grade_mismatch"],replay_timeout=reasons["timeout"]+reasons["replay_timeout"],
            agreement_8=agreements,median_abs_diff_8=difference,
            agreement_8_pass=agreements_pass,median_abs_diff_8_pass=difference_pass))
        for task in sorted(set(x["task"] for x in rows)):
            group=subset(rows,task=task)
            require(len(group)==3,"Incomplete task")
            by_task.append(dict(version=ver,task=task,**counts(group),
                                longer=sum(x["longer"] for x in group),
                                timeouts=sum(x["timeout"] for x in group)))
    save(out/"protocol.csv",protocols)
    save(out/"task_counts.csv",by_task)
    # Table 2 covers both passing and failing runs under the original protocol.
    summary=[]
    for c in (*LEVELS,"Total"):
        group=[r for r in live if r["version"]=="v1" and (c=="Total" or r["category"]==c)]
        ids={r["id"] for r in group}
        replays=[r for r in repetitions if r["id"] in ids]
        summary.append(dict(category=c,total=len(group),eligible=sum(r["eligible"] for r in group),
                            retained=sum(r["matched"] for r in group),replays=len(replays),
                            retained_replays=sum(r["retained"] for r in replays)))
    save(out/"run_summary.csv",summary)

    # Table 3 counts all original live attempts before any replay exclusions.
    completion=[]
    for c in (*LEVELS,"Total"):
        group=[r for r in live if r["version"]=="v1" and (c=="Total" or r["category"]==c)]
        passed=sum(r["grade"]=="pass" for r in group)
        failed=sum(r["grade"]=="fail" for r in group)
        require(passed+failed==len(group) and len(group)>0, "Missing original grades")
        completion.append(dict(category=c,runs=len(group),passed=passed,failed=failed,
                               pass_rate_pct=f"{100*passed/len(group):.1f}"))
    save(out/"completion_rates.csv",completion)
    return protocols

def scaling_metrics(group,grade,ver,c,scaling,impacts,omissions):
    """Use the same recordings and task weights at all allocations in one protocol and grade."""
    if not group:
        return
    def at(n):
        return subset(group,cores=n)
    for n in CORES:
        s=at(n)
        scaling.append(dict(version=ver,category=c,cores=n,recordings=len(s),tasks=count_tasks(s),
            **{k:average(s,k) for k in ("tools","model","workflow","active","utilization",
                                       "speedup","build","other_tools","pytest")}))
    a,b=tasks(at(1),"workflow"),tasks(at(64),"workflow")
    require(set(a)==set(b),"Unpaired endpoints")
    pairs=[(a[t],b[t]) for t in a]
    effect=lambda ps:percent(fmean(p[0] for p in ps),fmean(p[1] for p in ps))
    lo,hi=resample(pairs,effect)
    speed=tasks(at(64),"speedup")
    slo,shi=resample(list(speed.values()),fmean)
    impacts.append(dict(version=ver,category=c,workflow_reduction_pct=effect(pairs),
        low_pct=lo,high_pct=hi,tool_speedup=fmean(speed.values()),speedup_low=slo,speedup_high=shi,
        workflow_reduction_8_to_64_pct=percent(average(at(8),"workflow"),average(at(64),"workflow"))))
    if len(a)>1:
        for task in a:
            keep=[t for t in a if t!=task]
            omissions.append(dict(version=ver,category=c,grade=grade,omitted=task,tasks=len(keep),
                                  workflow_reduction_pct=effect([(a[t],b[t]) for t in keep]),
                                  tool_speedup=fmean(speed[t] for t in keep)))

def summaries(raw,out):
    live,profile=process(raw)
    save(out/"attempts.csv",live)
    save(out/"profiles.csv",profile)
    protocols=coverage(raw,live,profile,out)
    # Supplementary comparison. Each distinct task has the same weight across all categories.
    # The second comparison removes both C3 tasks. Recalculate from unrounded times.
    passing=subset(profile, version="v1", grade="pass")
    pooled, effects_all, omitted = [], [], []
    for label,group in (("all_tasks",passing),("without_C3",[r for r in passing if r["category"]!="C3"])):
        scaling_metrics(group, "pass", "v1", label, pooled, effects_all, omitted)
        effects_all[-1]["seconds_saved_1_to_64"] = average(subset(group,cores=1),"workflow") - average(subset(group,cores=64),"workflow")
    save(out/"overall_allocation.csv",pooled)
    save(out/"overall_effects.csv",effects_all)
    save(out/"overall_leave_one_out.csv",omitted)
    stats,scaling,impacts,omissions=[],[],[],[]
    failed_scaling,failed_impacts=[],[]
    for ver,c in sorted({(r["version"],r["category"]) for r in live}):
        rows=subset(live,version=ver,category=c)
        require(len(rows)==15 and count_tasks(rows)==5,"Live coverage")
        ok=subset(rows,timeout=0)
        passes=subset(rows,grade="pass")
        stats.append(dict(version=ver,category=c,attempts=len(rows),passes=len(passes),
            passing_tasks=count_tasks(passes),audited_passes=len(subset(passes,audit="verified")) if c in ("C3","C4") else "",
            tools_longer=sum(r["longer"] for r in rows),without_timeout=len(ok),
            longer_without_timeout=sum(r["longer"] for r in ok),
            mean_tools_all=average(rows,"tools"),mean_model_all=average(rows,"model"),
            mean_tools_without_timeout=average(ok,"tools"),mean_model_without_timeout=average(ok,"model"),
            eligible=len(subset(rows,eligible=1)),matched=len(subset(rows,matched=1))))
        for grade,times,effects in (("pass",scaling,impacts),("fail",failed_scaling,failed_impacts)):
            group=subset(profile,version=ver,category=c,grade=grade)
            scaling_metrics(group,grade,ver,c,times,effects,omissions)
    save(out/"live.csv",stats)
    save(out/"allocation.csv",scaling)
    save(out/"effects.csv",impacts)
    save(out/"failed_allocation.csv",failed_scaling)
    save(out/"failed_effects.csv",failed_impacts)
    save(out/"leave_one_out.csv",omissions)
    lines=[]
    def note(msg):
        lines.append(msg)
    prim=[r for r in live if r["version"] in ("v1","v2")]
    rep=[rep for r in raw if r["version"] in ("v1","v2") for rep in r["replays"]]
    require(len(prim)==90 and len(rep)==1680,"Primary count")
    note(f"V1 and V2 recording count {len(prim)}. Eligible {len(subset(prim,eligible=1))}. "
         f"Raw repetitions {len(rep)}. Individually valid {sum(x['valid'] for x in rep)}.")
    for v in ("v1","v2","both"):
        s=subset(prim,matched=1)
        if v!="both":
            s=subset(s,version=v)
        p={r["id"]:r for r in subset(profile,cores=8)}
        diffs=[p[r["id"]]["tools"]-r["tools"] for r in s]
        agree=sum(r["longer"]==(p[r["id"]]["tools"]>r["model"]) for r in s)
        note(f"{v} complete {len(s)}. Pass {len(subset(s,grade='pass'))}. "
             f"Eight-core agreement {agree}/{len(s)}. Median absolute difference {median(map(abs,diffs)):.5f} s.")
    repairs=subset(profile,version="v1",category="C3",grade="pass")
    pairs=subset(live,version="v1",category="C3",grade="pass")
    bias=[r["tools"]-subset(pairs,id=r["id"])[0]["tools"] for r in subset(repairs,cores=8)]
    note(f"Repair passes, eight-core replay minus live {bias}. Median {median(bias):.5f} s.")
    note(f"Repair pass stopping conditions {dict(Counter(r['stop'] for r in pairs))}.")
    require(all(r["min_tool"]>r["model"] for r in repairs),"Check repair phase ordering")
    note(f"Tool time exceeds live model time for all {len(repairs)*3} original passing repair repeats.")
    for name in ("combined","c3_t01","c3_t05"):
        s=repairs if name=="combined" else subset(repairs,task=name)
        def mean_at(n,k):
            return average(subset(s,cores=n),k)
        saved=mean_at(1,"workflow")-mean_at(64,"workflow")
        four=mean_at(1,"workflow")-mean_at(4,"workflow")
        builds=mean_at(1,"build")-mean_at(64,"build")
        note(f"{name} latency reduction {100*saved/mean_at(1,'workflow'):.5f}%. "
             f"Savings at 64 cores {saved:.6f} s. At four {four:.6f} s ({100*four/saved:.5f}%). "
             f"Initial/clean build contribution {builds:.6f} s ({100*builds/saved:.5f}%).")
    verified=subset(repairs,audit="verified",cores=64)
    note(f"Audited original repairs, 64 cores, recordings {len(verified)}. "
         f"Tools {average(verified,'tools'):.5f} s. Model {average(verified,'model'):.5f} s.")
    for tag in ("build","pytest"):
        counts=[sum(t.get("group")==tag for t in x["tools"]) for x in raw]
        note(f"{tag} blocks {sum(counts)} in {sum(x>0 for x in counts)} attempts.")
    apps=subset(live,version="v1",category="C4")
    note(f"Original C4 recordings with rejected multi-block replies {sum(x['rejected_multi']>0 for x in apps)}.")
    note(f"Original C4 submission audit and grader logs {dict(Counter(x['c4_evidence'] for x in apps))}.")
    for p in protocols:
        v=p["version"]
        if v in ("v3","v4"):
            s=subset(live,version=v,grade="pass")
            note(f"{v} apps with a pass {sorted(set(r['task'] for r in s))}.")
            note(f"{v} eligible {p['eligible']}. Complete {p['matched']}. Matched passes {p['matched_passes']}. "
                 f"Individually valid {p['valid_repetitions']}/{p['measured_repetitions']}. "
                 f"Retained {p['retained_repetitions']}. Eight-core agreement {p['agreement_8']}/{p['matched']}. "
                 f"Median absolute difference {p['median_abs_diff_8']} s.")
    for c in LEVELS:
        values=[r["workflow_reduction_pct"] for r in subset(omissions,version="v1",grade="pass",category=c)]
        if values:
            note(f"v1 {c} passing leave-one-task-out reduction in mean workflow time, 1 to 64 cores, "
                 f"range {min(values):.5f}% to {max(values):.5f}%.")
    (out/"checks.txt").write_text("\n".join(lines)+"\n",encoding="utf-8")
    return stats,scaling

def run(src,out):
    out.mkdir(parents=True,exist_ok=True)
    with gzip.open(src,"rt",encoding="utf-8") as f:
        rows=json.load(f)
    return summaries(rows,out)

if __name__=="__main__":
    here=Path(__file__).resolve().parent
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input",type=Path,default=here.parent/"data"/"events.json.gz")
    ap.add_argument("--tables",type=Path,default=here.parent/"generated"/"tables")
    args=ap.parse_args()
    run(args.input,args.tables)
