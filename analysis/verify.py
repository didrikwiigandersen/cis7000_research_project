"""Post-computation comparisons with the December 17 report. No plotting inputs."""

from .analyze import require, subset
from .report import read_rows
from statistics import mean


def check(value, expected, label):
    if value != expected:
        raise ValueError(f"{label}: computed {value!r}, expected {expected!r}")


def verify(folder, data, stats, scaling, gains, table, metrics):
    validation=[row.split() for row in (data/"grader_validation.txt").read_text().splitlines()]
    check(len(validation),40,"Validation log")
    expected={(f"c{c}_t{t:02d}",case):case=="solution" for c in range(1,5)
              for t in range(1,6) for case in ("starter","solution")}
    check({(name,case):int(rc)==0 for name,case,rc in validation},expected,"Grader validation")
    records=read_rows(folder/"attempts.csv")
    repeats=read_rows(folder/"repetitions.csv")
    check(len(records),120,"Live attempts")
    check(len(repeats),2289,"All replays")
    check(sum(int(r["valid"]) for r in repeats),1962,"Individual matches")
    check(sum(int(r["retained"]) for r in repeats),1932,"Retained repeats")
    cols="attempts eligible matched matched_passes measured_repetitions retained_repetitions".split()
    counts=read_rows(folder/"protocol.csv")
    check([[int(r[k]) for k in cols] for r in counts],
          [[60,54,53,28,1134,1113],[30,26,20,1,546,420],[15,14,14,3,294,294],[15,15,5,1,315,105]],
          "Coverage by protocol")
    check([int(r["matched_audited_passes"]) for r in counts[2:]],[0,0],"Full C4 submission checks")
    check(sum(r["without_timeout"] for r in subset(stats,version="v1")),56,"Figure 1 sample")
    checks=[("11.28","0.51"),("17.65","4.38"),("23.68","39.55"),("27.02","13.48")]
    check([(f"{r['mean_model_without_timeout']:.2f}",f"{r['mean_tools_without_timeout']:.2f}")
           for r in subset(stats, version="v1")],checks,"Figure 1")
    for v,c,labels in [
        ("v1","C1","10.95 10.84 10.85 10.90 10.84 10.81 10.83"),
        ("v1","C2","21.51 20.47 20.91 21.30 20.53 20.87 20.44"),
        ("v1","C3","83.59 56.77 45.34 44.58 42.95 43.10 42.58"),
        ("v3","C4","57.64 56.33 57.12 53.16 52.14 50.88 57.35"),
        ("v4","C4","49.82 48.47 50.99 48.71 49.33 50.14 49.31")]:
        check([f"{r['workflow']:.2f}" for r in subset(scaling,version=v,category=c)],labels.split(),
              f"Workflow times {v} {c}")
    for project,labels in [("jq","16.38 6.13 -0.28 1.74 -0.18 -0.36"),
                           ("yaml_cpp","37.27 16.71 1.80 1.53 -0.13 1.41")]:
        check([format(r[project+"_seconds_saved"],".2f") for r in gains],labels.split(),"Figure 3 "+project)
    check([" ".join(map(str,r.values())) for r in table],
        ["1 58.39 10.13 68.52 0.94 94.3","2 33.91 7.78 41.69 1.53 76.4",
         "4 23.07 7.20 30.27 2.05 51.4","8 21.80 7.71 29.51 2.20 27.5",
         "16 20.45 7.42 27.88 2.29 14.3","32 20.77 7.26 28.03 2.35 7.4",
         "64 20.28 7.22 27.50 2.35 3.7"],"Detailed repair timings")
    for key,precision,expected in [("workflow_reduction_pct",".1f","1.1 5.0 49.1"),
                                 ("seconds_saved_1_to_4",".2f","0.10 0.60 38.25"),
                                 ("seconds_saved_1_to_64",".2f","0.12 1.07 41.01")]:
        check([format(r[key],precision) for r in metrics],expected.split(),key)
    check(format(metrics[1]["pytest_savings_s"],".2f"),"0.92","pytest savings")
    for key,digits,answer in [("build_savings_s",2,"38.10"),("share_of_savings_at_four_pct",1,"93.3"),
                                ("build_share_of_savings_pct",1,"92.9")]:
        check(format(metrics[2][key],f".{digits}f"),answer,key)
    effects=read_rows(folder/"effects.csv")
    check([(format(float(r["low_pct"]),".1f"),format(float(r["high_pct"]),".1f"))
           for r in subset(effects,version="v1") if r["category"] in ("C1","C2")],
          [("-0.1","1.5"),("2.5","6.1")],"Bootstrap intervals")
    v4=read_rows(data/"v4-diagnostics.csv")
    check([len(v4),sum(int(r["empty_dir_pattern"]) for r in v4),sum(int(r["grade_mismatch"]) for r in v4)],
          [315,210,23],"C4 diagnostics")
    v4_index={(r["task"],int(r["attempt"]),int(r["cores"]),int(r["rep"])):r for r in v4}
    require(len(v4_index)==315, "Duplicate V4 slot")
    for r in subset(repeats,version="v4"):
        s=v4_index[r["task"],int(r["id"].split("_")[-1]),int(r["cores"]),int(r["rep"])]
        check(s["valid"],r["valid"],"V4 validity")
        check(s["live_grade"],s["replay_grade"],"V4 pass/fail")
    prof=read_rows(folder/"profiles.csv")
    def endpoints(v,c,audited=False):
        def at(n):
            return {r["id"]:float(r["workflow"]) for r in subset(prof,version=v,category=c,grade="pass",cores=str(n))
                    if not audited or r["audit"]=="verified"}
        return at(1),at(64)
    a,b=endpoints("v1","C3",True)
    check(len(a),2,"Verified repairs")
    repairs=subset(records,version="v1",category="C3",grade="pass")
    check([r["stop"] for r in repairs],["max_steps"]*3,"Passing repair termination")
    check([r["task"] for r in repairs if r["audit"]=="missing"], ["c3_t05"], "Missing evidence")
    check([r["task"] for r in repairs if r["id"] in a],["c3_t01","c3_t05"],"Verified repair tasks")
    verified_effect=100*(1-mean(b.values())/mean(a.values()))
    check(format(verified_effect,".1f"),"52.3","Verified repair effect")
    print("PASS all 20 starter and reference pairs.")
    print(f"C3 sensitivity, two independently audited and verified repairs: {verified_effect:.1f}% reduction.")
    a,b=endpoints("v3","C4")
    check(sum(b[k]<a[k] for k in a),2,"V3 reductions")
    check(format(max(100*(b[k]/a[k]-1) for k in a),".1f"),"25.2","V3 slowdown")
    print("PASS 120 live attempts, 2,289 measured replays, 1,932 retained across 92 recordings.")
    counts=read_rows(folder/"run_summary.csv")
    check([[int(r[k]) for k in ("total","eligible","retained","replays","retained_replays")] for r in counts],
          [[15,14,14,294,294],[15,14,14,294,294],[15,14,13,294,273],[15,12,12,252,252],[60,54,53,1134,1113]],
          "Table 2 original protocol")
    check([[round(float(r[k]),1) for k in ("tool_share_at_one_pct","tool_reduction_pct","workflow_reduction_pct")]
           for r in read_rows(folder/"workflow_metrics.csv")],[[6.5,17.0,1.1],[22.1,22.6,5.0],[82.0,59.9,49.1]],"Supplementary workflow metrics")
    check([(r["category"],int(r["runs"]),int(r["passed"]),int(r["failed"]),r["pass_rate_pct"])
           for r in read_rows(folder/"completion_rates.csv")],
          [("C1",15,12,3,"80.0"),("C2",15,13,2,"86.7"),("C3",15,3,12,"20.0"),
           ("C4",15,0,15,"0.0"),("Total",60,28,32,"46.7")],"Table 3 completion rates")
    overall=read_rows(folder/"overall_allocation.csv")
    effects=read_rows(folder/"overall_effects.csv")
    for label,tasks,runs,means,seconds,interval in [
        ("all_tasks",11,28,[28.96,20.97],7.99,[27.6,3.1,42.6]),
        ("without_C3",9,25,[16.82,16.17],0.65,[3.9,1.5,5.4])]:
        rows=subset(overall,category=label)
        check(len(rows),7,label+" allocations")
        check({(int(r["tasks"]),int(r["recordings"])) for r in rows},{(tasks,runs)},label+" sample")
        check([round(float(rows[j]["workflow"]),2) for j in (0,-1)],means,label+" means")
        effect,=subset(effects,category=label)
        check(round(float(effect["seconds_saved_1_to_64"]),2),seconds,label+" time saved")
        check([round(float(effect[k]),1) for k in ("workflow_reduction_pct","low_pct","high_pct")],
              interval,label+" change and paired bootstrap interval")
    print("PASS experimental figure values, Tables 2 and 3, overall comparisons, intervals, savings and C4 checks.")
