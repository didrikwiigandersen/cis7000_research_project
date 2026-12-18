"""Run an isolated predeclared study, reusing only prepared Betty dependencies."""
import argparse
import concurrent.futures
import fcntl
import json
import os
from pathlib import Path
import tempfile
import time

from . import agent, experiment, relay, study

C4_TASKS = tuple(f"c4_t0{i}" for i in range(1, 6))


def initialize_c4(root, protocol='v3'):
    """A new C4-only cohort, independent of the earlier paired campaigns."""
    if protocol not in ('v3', 'v4'):
        raise ValueError("a standalone C4 protocol is required")
    prompt = experiment.V3 if protocol == 'v3' else experiment.V4
    return experiment.setup(root, protocol, experiment.schedule(C4_TASKS), prompt)


def initialize(root, negative, tasks):
    if not tasks or any(t[:2] not in ('c3','c4') for t in tasks):
        raise ValueError("Select C3 and C4 tasks")
    slots=experiment.schedule(tasks)
    cfg=experiment.setup(root,'v2',slots,experiment.V2)
    archived=json.loads((study.CODE/'baseline-index.json').read_text())
    baseline=[]
    for name in sorted(archived):
        match=study.analyze.RUN_PATTERN.fullmatch(name)
        if not match or match['cores']!='8':
            raise ValueError(name)
        baseline.append(dict(task=match['task'],rep=int(match['rep']),lane=None,run=name))
    experiment.setup(negative,'v1',baseline,agent.SYSTEM)
    print(f"{len(slots)} recordings. {len(baseline)} historical failures. Prompt {cfg['prompt_sha256']}")


def activate(root):
    spec=experiment.read(root)
    os.environ.update(STUDY_ID=spec['study_id'],STUDY_PROTOCOL=spec['protocol'],
                      STUDY_PROMPT_SHA256=spec['prompt_sha256'],STUDY_ASSETS=os.environ['SWEEP'])
    agent.system_message()
    return spec


def check_preflight(root):
    levels = (4,) if experiment.read(root)['protocol'] in ('v3','v4') else (3, 4)
    vid=(root/'logs'/'validation.id').read_text().strip()
    if not vid.isdigit():
        raise ValueError("invalid validation ID")
    folder=root/'logs'/('validation_'+vid)
    counts={(t,phase):int(rc) for t,phase,rc in
            (line.split() for line in (folder/'checks.txt').read_text().splitlines())}
    if not (folder/'validated').is_file() or any(
            counts.get((f"c{level}_t0{i}",'solution'))!=0 or
            not counts.get((f"c{level}_t0{i}",'starter')) for level in levels for i in range(1,6)):
        raise RuntimeError("Incomplete isolated validation")


def eligible(root, run, spec):
    match=study.analyze.RUN_PATTERN.fullmatch(run)
    if not match or match["cores"]!='8':
        return False
    task,rep=match["task"],int(match["rep"])
    if not any(s['task']==task and s['rep']==rep and s.get('run',run)==run for s in spec['slots']):
        return False
    row=study.record_slot(root,task,rep)
    return bool(row and row["replay_candidate"] and row["run"]==run)


def record(root, spec, allowed):
    if spec['protocol'] not in ('v2','v3','v4') or len(allowed)!=16:
        raise ValueError("requires two disjoint eight-CPU workers")
    pair=root/'tmp'/('pair_'+os.environ['GPU_JOB'])
    url=os.environ['OPENAI_BASE_URL']
    key=Path(os.environ['STUDY_KEY_FILE']).read_text().strip()
    os.environ['MODEL']=study.MODEL
    print(relay.probe(url,key,study.MODEL,timeout=90),flush=True)
    study.verify(root,allowed)
    lanes=[[s for s in spec['slots'] if s['lane']==i] for i in range(2)]
    if spec['protocol'] in ('v3','v4'):
        if spec['slots'] != experiment.schedule(C4_TASKS):
            raise ValueError('unexpected C4 schedule')
    elif not all(lanes) or {v[0]['task'][:2] for v in lanes}!={'c3','c4'}:
        raise ValueError('pilot requires one task of each level')
    with tempfile.TemporaryDirectory(prefix='llm_') as tmp:
        sock=Path(tmp)/'relay.sock'
        with relay.serve(sock,url,key), concurrent.futures.ThreadPoolExecutor(2) as pool:
            stop=__import__('threading').Event()
            def lane(i, pilot):
                for s in (lanes[i][:1] if pilot else lanes[i][1:]):
                    if stop.is_set() or not study.time_remaining(pair):
                        print('Paused before',s,flush=True)
                        return
                    try:
                        study.capture(root,allowed[8*i:8*i+8],s['task'],s['rep'],sock)
                        row=study.record_slot(root,s['task'],s['rep'])
                        if (not row or row["sample_status"]!="complete" or row["physical_cores"]!=8
                                or row['protocol']!=spec['protocol'] or row['check'] not in ('pass','fail')):
                            raise ValueError('recording failed technical validation')
                    except Exception:
                        stop.set()
                        raise
            list(pool.map(lane,(0,1),(True,True)))
            if not study.time_remaining(pair):
                return
            print('Two pilot recordings verified. Continuing independently of grades.',flush=True)
            list(pool.map(lane,(0,1),(False,False)))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('phase',choices=['init','record','cell'])
    p.add_argument('--tasks',nargs='+',default=[f'c{lv}_t0{i}' for lv in (3,4) for i in range(1,6)])
    p.add_argument('--arm',choices=['v1','v2','v3','v4'])
    p.add_argument('--cell',nargs=2)
    args=p.parse_args()
    os.umask(0o077)
    current=Path(os.environ['STUDY_ROOT'])
    if args.phase=='init':
        if args.arm in ('v3','v4'):
            cfg=initialize_c4(current,args.arm)
            print('C4 follow-up', len(cfg['slots']), 'recordings, prompt', cfg['prompt_sha256'])
        else:
            initialize(current,Path(os.environ['OLDFAIL']),args.tasks)
        return
    check_preflight(current)
    root=Path(os.environ['OLDFAIL']) if args.arm=='v1' else current
    spec=activate(root)
    if args.arm and args.arm != spec['protocol']:
        p.error('requested arm differs from frozen campaign')
    allowed=sorted(os.sched_getaffinity(0))
    if args.phase=='record':
        with (root/'locks'/'live').open('a') as gate:
            fcntl.flock(gate,fcntl.LOCK_EX|fcntl.LOCK_NB)
            record(root,spec,allowed)
    else:
        run,size=args.cell
        if int(size)!=len(allowed) or not eligible(root,run,spec):
            raise RuntimeError("wrong cell or CPU allocation")
        study.replay_cell(root,allowed,run)


if __name__=='__main__':
    main()
