"""Slurm-side submissions and reconciliation for the two isolated study directories.

Array assignments stay immutable. All decisions are based on published data,
experiment-specific submission logs and live Slurm IDs. No cloud credentials.
"""
import argparse
from collections import Counter
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from harness import campaign, experiment, study

CPU=['-p','genoa-std-mem','--qos=genoa-std','-n','1']
SIZES=(1,8,64,2,4,16,32)


def note(root, message, file='control.log'):
    line=f'{datetime.now().astimezone().isoformat(timespec="seconds")} {message}'
    with (root/'logs'/file).open('a') as f:
        print(line,file=f)
    print(line,flush=True)


def submit(root, name, stage, args, script, *scriptargs):
    account = os.environ.get('STUDY_ACCOUNT')
    if not account:
        raise RuntimeError('Set STUDY_ACCOUNT before submitting')
    output='%x_%A_%a.out' if stage=='replay' else '%x_%j.out'
    cmd=['sbatch','--parsable','-A',account,'-J',name,'-o',str(root/'logs'/output),*args,
         f'slurm/{script}.sbatch',*scriptargs]
    with (root/'logs'/'submissions.log').open('a') as log:
        msg=subprocess.check_output(cmd,text=True,stderr=log).strip()
    job=msg.splitlines()[-1].split(';')[0]
    if not job.isdigit():
        raise RuntimeError('unrecognized Slurm submission response')
    note(root,f'{stage} {job}','submitted.txt')
    return job


def active():
    out=subprocess.check_output(['squeue','-u',os.environ['USER'],'-h','-o','%F'],text=True)
    return {line.strip() for line in out.splitlines() if line.strip().isdigit()}


def history(root,stage):
    path=root/'logs'/'submitted.txt'
    if not path.exists():
        return []
    return [row.split()[2] for row in path.read_text().splitlines() if row.split()[1]==stage]


def record_pair(root, validate=None):
    extra=['--dependency=afterok:'+validate,'--kill-on-invalid-dep=yes'] if validate else []
    gpu=submit(root,'study_record','record',
        ['-p','dgx-b200','--qos=dgx','--gres=gpu:1','-t','04:00:00',*extra],
        'study','record')
    try:
        cpu=submit(root,'study_record_cpu','record',
            [*CPU,'-c','16','-t','04:00:00','--dependency=after:'+gpu,
             '--kill-on-invalid-dep=yes','--export=ALL,GPU_JOB='+gpu], 'study_cpu','record')
    except Exception:
        subprocess.run(['scancel',gpu],check=False)
        raise
    return gpu,cpu


def control(root, dependency=None):
    extra=['--dependency='+dependency,'--kill-on-invalid-dep=yes'] if dependency else ['--begin=now+5minutes']
    return submit(root,'study_control','control',
                  [*CPU,'-c','1','-t','00:15:00',*extra],'overnight_control')


def available(root, spec):
    rows=[]
    for slot in spec['slots']:
        row=study.record_slot(root,slot['task'],slot['rep'])
        if row:
            if row['run']!=slot.get('run',row['run']):
                raise RuntimeError('unexpected historical source')
            rows.append(row)
    return rows


def assignment(root, job):
    lines=(root/'logs'/f'array_{job}.cells').read_text().splitlines()
    return [(name,int(size)) for name,size in (s.split() for s in lines)]


def failed_attempts(root, attempts):
    """Only retry absent publications after an identifiable infrastructure error."""
    missing=set(attempts)
    if not missing:
        return set()
    ids=sorted({job for job,_ in attempts.values()})
    result=subprocess.check_output(['sacct','-n','-P','-X','--array','-j',','.join(ids),
                                    '-o','JobID,State,ExitCode'],text=True)
    states={s.split('|')[0]:s.split('|')[1] for s in result.splitlines() if '|' in s}
    safe=set()
    for cell,(job,idx) in attempts.items():
        state=states.get(f'{job}_{idx}','unknown')
        if state in ('TIMEOUT','PREEMPTED','NODE_FAIL','BOOT_FAIL','REVOKED'):
            safe.add(cell)
        elif state=='FAILED':
            log=root/'logs'/f'study_replay_{cell[1]}_{job}_{idx}.out'
            if log.is_file() and re.search(r'Stale file handle|Input/output error|Temporary failure|'
                    r'Transport endpoint is not connected|Connection reset|No space left on device',
                    log.read_text(errors='replace')):
                safe.add(cell)
        note(root,f'Unpublished {job}_{idx} {cell} {state} retry={cell in safe}')
    return safe


def reservation(rows, n, retry):
    if retry:
        return '02:00:00'
    if any(r['level']=='c3' for r in rows):
        longest=max(r['tool_wall'] for r in rows)
        if longest>=120:
            return '01:30:00'
        return '01:00:00' if n in (1,2) else '00:45:00'
    return '00:30:00' if any(r['tool_wall']>75 for r in rows) else '00:15:00'


def plan(root,spec,rows,live):
    attempts=Counter()
    waiting=set()
    origins={}
    for job in history(root,'replay'):
        for idx,cell in enumerate(assignment(root,job)):
            attempts[cell]+=1
            origins[cell]=(job,idx)
            if job in live:
                waiting.add(cell)
    candidates={r['run']:r for r in rows if r['replay_candidate']}
    wanted=list(study.replay_order(candidates))
    ready=set()
    for p in (root/'replays').glob('*.jsonl'):
        match=study.analyze.REPLAY_PATTERN.fullmatch(p.stem)
        if not match:
            raise ValueError('unrecognized published cell')
        key=(match['run'],int(match['cores']))
        if key in ready or key not in wanted:
            raise ValueError(f'unexpected or duplicate cell {key}')
        ready.add(key)
    missing=[key for key in wanted if key not in ready and key not in waiting]
    retry=failed_attempts(root,{k:origins[k] for k in missing if attempts[k]==1})
    queue=[k for k in missing if not attempts[k] or k in retry]
    note(root,f"{len(rows)}/{len(spec['slots'])} graded, {len(ready)}/{len(wanted)} published, "
              f"{len(queue)} to queue, {len(missing)-len(queue)} need diagnosis")
    jobs=[]
    for n in SIZES:
        for kind in ('short','build'):
            cells=[(run,c) for run,c in queue if c==n and (run.startswith('c3')==(kind=='build'))]
            if not cells:
                continue
            logs=root/'logs'
            with tempfile.NamedTemporaryFile(mode='w',dir=logs,prefix='cells.',delete=False) as f:
                for run,size in cells:
                    print(run,size,file=f)
            budget=reservation([candidates[r] for r,_ in cells],n,any(k in retry for k in cells))
            job=submit(root,f'study_replay_{n}','replay',
                   [*CPU,'-c',str(n),'-t',budget,f'--array=0-{len(cells)-1}%2',
                    f'--export=ALL,CELLS={f.name},CAMPAIGN_ARM={spec["protocol"]}'],'study_replay')
            os.link(f.name,logs/f'array_{job}.cells')
            jobs.append(job)
    return jobs,len(ready)==len(wanted)


def reconcile(current,negative,live):
    campaign.check_preflight(current)
    record=history(current,'record')
    recording=bool(live.intersection(record))
    pending=[]
    complete=True
    for root in ((current,) if negative is None else (current,negative)):
        spec=campaign.activate(root)
        rows=available(root,spec)
        if root==current and len(rows)<len(spec['slots']) and not recording:
            last=record[-2:]
            state=subprocess.check_output(['sacct','-n','-P','-X','-j',','.join(last),
                                           '-o','JobID,State,ExitCode'],text=True)
            note(root,'Recording ended early '+state.strip().replace('\n',' '))
            logs='\n'.join(p.read_text(errors='replace')[-1800:] for p in
                           (root/'logs').glob('study_record*.out'))
            if len(record)==2 and (re.search(r'TIMEOUT|PREEMPTED|NODE_FAIL|BOOT_FAIL',state) or
                    re.search(r'Paused before|lost its heartbeat|readiness timed out|'
                              r'CPU worker did not become available|Connection refused|'
                              r'Connection reset|Stale file handle|Temporary failure',logs)):
                record_pair(root)
                recording=True
        jobs,done=plan(root,spec,rows,live)
        pending.extend(set(history(root,'replay')).intersection(live))
        pending.extend(jobs)
        complete &= done and len(rows)==len(spec['slots'])
    if recording:
        control(current)
    elif pending:
        control(current,'afterany:'+':'.join(sorted(set(pending))))
    else:
        note(current,'All jobs reconciled' if complete else 'Incomplete. Inspect unpublished jobs before resuming.')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=['start','reconcile'])
    p.add_argument('--validation')
    args=p.parse_args()
    os.umask(0o077)
    root=Path(os.environ['STUDY_ROOT'])
    negative=None if experiment.read(root)['protocol'] in ('v3','v4') else Path(os.environ['OLDFAIL'])
    with (root/'locks'/'submission').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if args.mode=='start':
            if history(root,'record') or not (args.validation or '').isdigit():
                p.error('need a fresh study and numeric validation job')
            if negative is not None:
                experiment.read(negative)
            record_pair(root,args.validation)
            control(root,'afterok:'+args.validation)
        else:
            reconcile(root,negative,active())


if __name__=='__main__':
    main()
