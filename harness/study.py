#!/usr/bin/env python3
"""Resume an isolated study on a Linux worker. No cluster or cloud API access."""
import argparse
import concurrent.futures
import fcntl
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import tempfile
import time

if __package__:
    from . import analyze, relay, experiment
    from .replay import FRESH_C4_PROTOCOLS, c4_modules
else:
    import analyze, experiment
    import relay
    from replay import FRESH_C4_PROTOCOLS, c4_modules

CODE = Path(__file__).resolve().parents[1]
PILOT = ('c1_t05', 'c2_t02', 'c3_t01', 'c4_t01')
SIZES = (1, 2, 4, 8, 16, 32, 64)
MODEL = 'Qwen/Qwen3-Coder-30B-A3B-Instruct'
SEED = 20261215


def recordings():
    """Interleave categories in each round. Pilot attempts occupy real slots."""
    slots = [(t, 1) for t in PILOT]
    slots += [(f'c{level}_t{task:02d}', rep) for rep in range(1, 4)
              for task in range(1, 6) for level in range(1, 5)
              if rep != 1 or f'c{level}_t{task:02d}' not in PILOT]
    return slots


def replay_order(names, pilot=False):
    rng = random.Random(SEED)
    items = sorted(names)
    rng.shuffle(items)
    # Prioritize paired results across the whole cohort before intermediate sizes.
    for sizes in ([(1, 8, 64)] if pilot else [(1, 8, 64), (2, 4, 16, 32)]):
        order = [rng.sample(sizes, len(sizes)) for _ in items]
        for i in range(len(sizes)):
            for run, sequence in zip(items, order):
                yield run, sequence[i]


def event_file(path):
    return [json.loads(s) for s in path.read_text().splitlines() if s.strip()]


def require_samples(root, rows):
    # Consume the same streaming audit as analyze.py without writing any CSVs.
    for _ in analyze.sample_rows(root, rows):
        pass
    for row in rows:
        if row['sample_status'] != 'complete':
            raise RuntimeError(f"missing or invalid CPU samples for {row['trace']}")


def validated_record(root, folder):
    row = analyze.record(root, folder, 'legacy', experiment.read(root)) if os.environ.get('STUDY_ID') else analyze.record(root, folder, 'legacy')
    if (not row['valid'] or (folder/'repo').is_symlink() or (folder/'repo/.git').is_symlink()
            or (folder/'repo/.git/HEAD').is_symlink() or not (folder/'repo/.git/HEAD').is_file()):
        raise RuntimeError(f"incomplete recording, inspect {folder} ({row['reason']})")
    if row['platform'] != os.environ['STUDY_PLATFORM'] or row['model'] != MODEL:
        raise RuntimeError(f'wrong platform or model for {folder}')
    require_samples(root, [row])
    return row


def record_slot(root, task, rep):
    matches = list((root/'runs').glob(f'{task}__rec_c8_r{rep}_*'))
    if not matches:
        return None
    if len(matches) != 1:
        raise RuntimeError(f'duplicate {task} r{rep}')
    return validated_record(root, matches[0])


def record_exists(root, task, rep):
    # A failed acceptance check still consumes an independent attempt.
    return record_slot(root, task, rep) is not None


def successful(root, pilot, *, available=False):
    for task, rep in (recordings()[:4] if pilot else recordings()):
        row = record_slot(root, task, rep)
        if row is None:
            if available:
                continue
            raise RuntimeError(f'missing {task} r{rep}')
        if row['eligible']:
            yield row['run']


def eligible_source(root, run):
    """A single array worker only needs to validate its assigned recording."""
    match = analyze.RUN_PATTERN.fullmatch(run)
    if not match or match['cores'] != '8':
        return False
    task, rep = match['task'], int(match['rep'])
    if (task, rep) not in recordings():
        return False
    row = record_slot(root, task, rep)
    return bool(row and row['eligible'] and row['run'] == run)


def check_c4_start(repo, assets):
    """Reject damaged C4 starters before the model runs. Never repair a submission."""
    modules = c4_modules(assets)
    link = Path(repo) / 'node_modules'
    if not link.is_symlink() or os.readlink(link) != str(modules):
        raise ValueError('C4 starter requires the supplied node_modules link')


def sandbox(root, work, cpus, task, *, grade=False, source=None, proxy=None, rep=None):
    """One namespace per worker. Setup runs outside the tool timers."""
    root = Path(os.environ.get("STUDY_ASSETS",root))
    n = len(cpus)
    env = dict(HOME='/tmp/home', TMPDIR='/tmp', LANG='C.UTF-8', PATH=os.environ['PATH'],
               STUDY_PLATFORM=os.environ['STUDY_PLATFORM'], STUDY_CPUS=str(n),
               STUDY_DEDICATED_CGROUP=os.environ.get('STUDY_DEDICATED_CGROUP','0'),
               CARGO_NET_OFFLINE='true', npm_config_offline='true', npm_config_cache='/tmp/npm',
               CARGO_HOME=str(root/'cargo'), RUSTUP_HOME=str(root/'rustup'),
               SWEEP=str(root), OMP_NUM_THREADS=str(n), MAKEFLAGS=f'-j{n}',
               PYTEST_XDIST_AUTO_NUM_WORKERS=str(n), PYTHONDONTWRITEBYTECODE='1',
               MODEL=MODEL, AGENT_TEMPERATURE='0.7')
    if rep is not None:
        env['REP'] = str(rep)
    if os.environ.get("STUDY_ID"):
        for key in ("STUDY_ID","STUDY_PROTOCOL","STUDY_PROMPT_SHA256"):
            env[key] = os.environ[key]
    for key in ('SLURM_JOB_ID', 'SLURM_CPUS_PER_TASK'):
        if key in os.environ:
            env[key] = os.environ[key]
    args = ['taskset', '-c', ','.join(map(str, cpus)), 'bwrap', '--die-with-parent',
            '--new-session', '--unshare-all', '--clearenv', '--proc', '/proc', '--dev', '/dev',
            '--tmpfs', '/tmp', '--dir', '/tmp/home', '--dir', '/dev/shm',
            '--bind', str(work), '/work', '--chdir', '/work']
    for folder in ['bin','sbin','lib','lib64']:
        p = Path('/')/folder
        if p.is_symlink():
            args.extend(['--symlink', os.readlink(p), str(p)])
        elif p.is_dir():
            args.extend(['--ro-bind', str(p), str(p)])
    def mount(p, target=None):
        args.extend(['--ro-bind', str(p), str(target or p)])
    for p in ('/usr','/etc/ld.so.cache','/etc/alternatives','/etc/passwd','/etc/group',
              '/etc/nsswitch.conf','/etc/hosts','/etc/localtime','/etc/ssl/certs',
              '/sys/devices/system/cpu','/sys/fs/cgroup','/vast/parcc/spack/sw/apps'):
        if Path(p).exists():
            mount(p)
    for rel in ['source-revision.txt', 'envs/tools', 'node', 'cargo', 'rustup','cache/l4/node_modules']:
        if (root/rel).exists():
            mount(root/rel)
    # Vitest writes results and transformed files here. Never share a writable cache.
    if task.startswith('c4'):
        if os.environ.get('STUDY_PROTOCOL') in FRESH_C4_PROTOCOLS:
            if proxy:
                check_c4_start(work/'repo', root)
            else:
                c4_modules(root)  # Only the shared mount, never alter a graded workspace.
        cache = root/'cache/l4/node_modules/.vite'
        cache.mkdir(exist_ok=True)
        args.extend(['--tmpfs',str(cache)])
    if source:
        mount(source, '/input')
    if proxy:
        mount(proxy, '/model.sock')
        env.update(STUDY_PROXY_SOCKET='/model.sock', OPENAI_BASE_URL='http://localhost/v1')
    for k,v in env.items():
        args.extend(['--setenv', k, v])
    mount(CODE/'harness','/study/harness')
    w = CODE/'workloads'/task
    mount(w/'task.md', f'/study/{task}/task.md')
    if grade:
        for item in ['check.sh', 'ref']:
            if (w/item).exists():
                mount(w/item, f'/study/{task}/{item}')
        if task.startswith('c4'):
            mount(w.parent/'_l4_common', '/study/_l4_common')
    return args + ['--']


def require_validation(root):
    for marker in (root/'logs').glob('validation_*/validated'):
        counts = marker.with_name('checks.txt')
        if counts.exists():
            scores = {(t, phase): int(rc) for t, phase, rc in
                      (s.split() for s in counts.read_text().splitlines())}
            if all(scores.get((t,'starter'),0) != 0 and scores.get((t,'solution')) == 0
                   for t, _ in recordings()):
                return
    raise RuntimeError('No complete 20-task workload validation. Inspect validation logs.')


def skipped(name, names):
    if name.endswith('/repo'):
        return set(names).intersection({'build','target','dist','__pycache__'})
    return set()


def capture(root, cpus, task, rep, proxy):
    if record_exists(root, task, rep):
        return
    run = f"{task}__rec_c8_r{rep}_j{os.environ.get('SLURM_JOB_ID', time.time_ns())}"
    print('Recording', run, cpus, flush=True)
    pending = root/'staging'/run
    pending.mkdir()
    with tempfile.TemporaryDirectory(prefix='study_') as name:
        work = Path(name)
        shutil.copytree(CODE/'workloads'/task/'repo', work/'repo', symlinks=True)
        cmd = sandbox(root, work, cpus, task, proxy=proxy, rep=rep)
        result = subprocess.run(cmd + ['python3', '/study/harness/agent.py', '--task',
            f'/study/{task}/task.md','--repo','/work/repo','--trace','/work/trace.jsonl',
            '--run-id',run], timeout=4*3600)
        for f in ['trace.jsonl', 'trace.jsonl.samples']:
            if (work/f).is_file() and not (work/f).is_symlink():
                shutil.copyfile(work/f, pending/f)
        result.check_returncode()
        rows = event_file(pending/'trace.jsonl')
        if rows[0]['affinity'] != len(cpus) or rows[-1].get('status') not in ('complete','max_steps'):
            raise RuntimeError('unexpected affinity or incomplete trace')
        with (pending/'check.log').open('wb') as log:
            grade = subprocess.run(sandbox(root,work,cpus,task,grade=True) +
                ['bash',f'/study/{task}/check.sh','/work/repo'],stdout=log,
                stderr=subprocess.STDOUT,timeout=3600)
        if grade.returncode in (126, 127) or grade.returncode < 0:
            raise RuntimeError('acceptance harness failed')
        if ((work/'repo').is_symlink() or (work/'repo/.git').is_symlink()
                or (work/'repo/.git/HEAD').is_symlink() or not (work/'repo/.git/HEAD').is_file()):
            raise RuntimeError('lost repository')
        shutil.copytree(work/'repo',pending/'repo',symlinks=True,ignore=skipped)
        (pending/'check.txt').write_text('pass\n' if not grade.returncode else 'fail\n')
        if os.environ.get('STUDY_ID'):
            signature=experiment.grade_signature((pending/'check.log').read_text(errors='replace'))
            if signature=='infrastructure-error':
                raise RuntimeError("grader reported a system error, inspect the pending trace")
            (pending/'grade.json').write_text(json.dumps(dict(rc=grade.returncode,signature=signature))+'\n')
    validated_record(root, pending)
    pending.rename(root/'runs'/run)
    print('Graded',run,grade.returncode,flush=True)


def validate_replay(root, path, run, cores):
    record = validated_record(root, root/'runs'/run)
    campaign = experiment.read(root) if os.environ.get('STUDY_ID') else None
    rows = list(analyze.replay(root, path, {run: record}, 'legacy', campaign))
    # Keep scientific negatives. Re-running them until they pass biases the study.
    outcomes = {'failed_grade', 'replay_timeout', 'rc_mismatch','grade_mismatch','source_mismatch'}
    if [r['rep'] for r in rows] != [0, 1, 2]:
        raise RuntimeError(f'incomplete or duplicate replay repetitions in {path}')
    for row in rows:
        reasons = set(filter(None, row['reason'].split(',')))
        if (row['cores'] != cores or row['check'] not in ('pass', 'fail')
                or reasons - outcomes):
            raise RuntimeError(f"invalid replay in {path} ({row['reason']})")
    for event in event_file(path):
        if event['type'] == 'replay_end':
            rc = event.get('check_rc')
            if (type(rc) is not int or rc < 0 or rc in (126, 127)
                    or (rc == 0) != (event['check'] == 'pass')):
                raise RuntimeError(f'acceptance harness failed in {path}')
    require_samples(root, rows)


def replay_ready(root, run, cores):
    existing = list((root/'replays').glob(f'{run}__c{cores}_*.jsonl'))
    if not existing:
        return False
    if len(existing) != 1:
        raise RuntimeError(f'duplicate replays of {run} at {cores} CPUs')
    validate_replay(root, existing[0], run, cores)
    return True


def replay_cell(root, cpus, run):
    cores = len(cpus)
    if cores not in SIZES or len(set(cpus)) != cores:
        raise ValueError('invalid replay CPU allocation')
    # A full sweep and a single-cell invocation share this gate. Check inside it.
    with (root/'locks'/f'{run}_{cores}').open('a') as gate:
        fcntl.flock(gate, fcntl.LOCK_EX)
        if not replay_ready(root, run, cores):
            run_replay(root, cpus, run)


def run_replay(root, cpus, run):
    cores = len(cpus)
    stem = f'{run}__c{cores}_'
    print('Replaying', run, cores, flush=True)
    task = run.split('__')[0]
    out = stem + 'j' + str(os.environ.get('SLURM_JOB_ID',time.time_ns()))+'.jsonl'
    pending = root/'staging'/out
    samples = pending.with_name(out+'.samples')
    with pending.open('xb') as trace, samples.open('xb') as series, (root/'logs'/(out+'.log')).open('xb') as log:
        for rep in range(3):
            # Match the live /work/repo path and host scratch filesystem.
            # A fresh namespace also resets /tmp, HOME and Vite caches per rep.
            with tempfile.TemporaryDirectory(prefix='replay_') as name:
                work = Path(name)
                cmd = sandbox(root, work, cpus, task, grade=True, source=root/'runs'/run)
                result = subprocess.run(cmd+['python3','/study/harness/replay.py','--trace','/input/trace.jsonl',
                    '--repo','/input/repo','--out','/work/replay.jsonl','--study-rep',str(rep),
                    '--check-script',f'/study/{task}/check.sh'], stdout=log,stderr=subprocess.STDOUT)
                for filename, stream in [('replay.jsonl', trace), ('replay.jsonl.samples', series)]:
                    path = work/filename
                    if path.is_symlink() or not path.is_file():
                        raise RuntimeError(f'missing or unsafe replay output {filename}')
                    with path.open('rb') as src:
                        shutil.copyfileobj(src, stream)
                    stream.flush()
                result.check_returncode()
    validate_replay(root, pending, run, cores)
    samples.rename(root/'replays'/(out+'.samples'))
    pending.rename(root/'replays'/out)


def parallel_replays(root, allowed, jobs, limit):
    """Submit in seeded order, using disjoint slices of the first 64 allowed CPUs."""
    cpus = allowed[:max(SIZES)]
    if len(set(cpus)) != max(SIZES) or not 2 <= limit <= 4:
        raise ValueError('parallel replay needs 64 distinct CPUs and 2 to 4 workers')
    # Skip finished jobs before reserving CPUs. replay_cell rechecks under its lock.
    queue = [(run, n) for run, n in jobs if not replay_ready(root, run, n)]
    live = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=limit) as pool:
        for run, n in queue:
            if n not in SIZES:
                raise ValueError('invalid replay CPU allocation')
            while True:
                # Finish the paired pilot sizes before starting intermediate sizes.
                barrier = n not in (1, 8, 64) and any(len(mask) in (1, 8, 64) for mask in live.values())
                if len(live) < limit and not barrier and not any(f.done() for f in live):
                    busy = set().union(*live.values())
                    # All sizes divide 64. A 64-CPU cell only fits on an idle host.
                    for start in range(0, len(cpus), n):
                        mask = cpus[start:start+n]
                        if busy.isdisjoint(mask):
                            break
                    else:
                        mask = None
                    if mask:
                        live[pool.submit(replay_cell, root, mask, run)] = mask
                        break
                done, _ = concurrent.futures.wait(live, return_when=concurrent.futures.FIRST_COMPLETED)
                for future in done:
                    # Stop submitting on failure. Let other active cells finish and publish.
                    future.result()
                    del live[future]
        for future in concurrent.futures.as_completed(live):
            future.result()


def verify(root, cpus):
    """Verify timing and isolation without asking the model for a response."""
    task = 'c4_t01' if os.environ.get('STUDY_PROTOCOL') in FRESH_C4_PROTOCOLS else PILOT[0]
    for n in (1, min(len(cpus),8)):
        with tempfile.TemporaryDirectory(prefix='preflight_') as d:
            cmd = sandbox(root,Path(d),cpus[:n],task)
            subprocess.run(cmd+['python3','/study/harness/verify_cpu.py',str(n)],check=True)


def review_pilot(root):
    """A short, opt-in review window to reuse a paired Betty allocation."""
    gpu = os.environ.get('GPU_JOB', '')
    cpu = os.environ.get('SLURM_JOB_ID', '')
    if os.environ.get('STUDY_PLATFORM') != 'betty' or not gpu.isdigit() or not cpu.isdigit():
        return None
    pair = root / 'tmp' / f'pair_{gpu}'
    if not (pair / 'review').is_file():
        return None
    # Validate all four attempts before enabling continuation. Failed grades count.
    eligible = list(successful(root, True))
    if not eligible:
        print('No eligible pilot traces. Inspect before continuing.', flush=True)
        return None
    # A fresh challenge prevents stale approvals from authorizing a new pairing.
    import secrets
    request = f'{cpu}-{secrets.token_hex(8)}'
    (pair / 'reviewing').write_text(request + '\n')
    print('Ready for review.', len(eligible), 'eligible records. Waiting up to five minutes.', flush=True)
    try:
        for _ in range(60):
            if (pair / 'stop').exists() or (pair / 'stopped').exists():
                return None
            decision = pair / 'continue'
            if decision.is_file() and decision.read_text().strip() == request:
                return pair
            time.sleep(5)
        return None
    finally:
        (pair / 'reviewing').unlink(missing_ok=True)


def time_remaining(pair):
    """Allow a five-minute margin for grading and publishing before the GPU exits."""
    if any((pair / name).exists() for name in ('stop', 'stopped')):
        return False
    try:
        end = int((pair / 'end_epoch').read_text().strip())
        cpu_end = int(os.environ.get('SLURM_JOB_END_TIME', end))
    except (OSError, ValueError):
        return False
    return time.time() + 300 < min(end, cpu_end)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('phase',choices=['verify','pilot','record','pilot-replay','replay','orders','cell'])
    p.add_argument('--cell',nargs=2,metavar=('RUN','CPUS'))
    p.add_argument('--cohort', choices=['pilot-replay', 'priority-replay', 'replay'],
                   help='orders only. Priority covers all published slots at 1, 8 and 64 CPUs.')
    p.add_argument('--parallel-replays', type=int, choices=range(1, 5), default=1,
                   help='AWS standalone replay or pilot-replay only. Default 1, maximum 4 cells.')
    args = p.parse_args()
    if args.cohort and args.phase != 'orders':
        p.error('--cohort is only available for orders')
    if args.parallel_replays > 1 and (args.phase not in ('pilot-replay', 'replay')
                                    or os.environ.get('STUDY_PLATFORM') != 'aws'
                                    or os.environ.get('SLURM_JOB_ID')):
        p.error('parallel replay is only available for standalone AWS replay or pilot-replay')
    root = Path(os.environ['SWEEP']).absolute()
    os.umask(0o077)
    for sub in ['logs','staging','runs','replays','locks']:
        (root/sub).mkdir(exist_ok=True)
    allowed = sorted(os.sched_getaffinity(0))
    if args.phase == 'verify':
        verify(root,allowed)
        return
    require_validation(root)
    lock = 'live' if args.phase in ('record','pilot') else 'replays'
    if args.phase=='cell':
        if not args.cell:
            p.error('cell requires --cell RUN CPUS')
        run, size = args.cell[0], analyze.integer(args.cell[1])
        if size not in SIZES or size != len(allowed) or not eligible_source(root, run):
            p.error('invalid replay cell or CPU allocation')
        replay_cell(root,allowed,run)
        return
    with (root/'locks'/lock).open('a') as gate:
        fcntl.flock(gate,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if args.phase in ('pilot','record'):
            workers = int(os.environ.get('STUDY_RECORD_WORKERS', '2'))
            if workers not in (1,2) or len(allowed)<8*workers:
                p.error('recording requires 8 distinct logical CPUs per worker, for one or two workers')
            url = os.environ['OPENAI_BASE_URL']
            key = Path(os.environ['STUDY_KEY_FILE']).read_text().strip()
            os.environ['MODEL'] = MODEL
            print(relay.probe(url,key,MODEL,timeout=90),flush=True)
            verify(root,allowed)
            slots = recordings()[:4] if args.phase=='pilot' else recordings()
            with tempfile.TemporaryDirectory(prefix='llm_') as tmp:
                sock = Path(tmp)/'relay.sock'
                with relay.serve(sock,url,key), concurrent.futures.ThreadPoolExecutor(workers) as pool:
                    def lane(i, pair=None):
                        for task,rep in slots[i::workers]:
                            if pair and not time_remaining(pair):
                                print('Stopped before', task, rep, 'Resume with record.', flush=True)
                                break
                            capture(root,allowed[8*i:8*i+8],task,rep,sock)
                    for _ in pool.map(lane, range(workers)):
                        pass
                    if args.phase == 'pilot':
                        pair = review_pilot(root)
                        if pair and time_remaining(pair):
                            print('Continuing reviewed pilot in the current allocation.', flush=True)
                            slots = recordings()[4:]
                            for _ in pool.map(lane, range(workers), [pair]*workers):
                                pass
        else:
            pilot = args.phase == 'pilot-replay' or args.cohort == 'pilot-replay'
            if args.cohort == 'priority-replay':
                jobs = list(replay_order(successful(root,False,available=True),True))
            else:
                jobs = list(replay_order(successful(root,pilot),pilot))
            if args.phase=='orders':
                pending = [(run,size) for run,size in jobs if not replay_ready(root,run,size)]
                for run,size in pending:
                    print(run,size)
                return
            if len(allowed)<max(SIZES):
                p.error('replay requires 64 CPUs or the cell subcommand')
            if args.parallel_replays > 1:
                # A shared cgroup would attribute every worker's CPU time to each of them.
                os.environ['STUDY_DEDICATED_CGROUP'] = '0'
                parallel_replays(root, allowed, jobs, args.parallel_replays)
                return
            for run,size in jobs:
                replay_cell(root,allowed[:size],run)


if __name__=='__main__':
    main()
