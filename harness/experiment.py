"""Immutable experimental conditions and reproducibility checks for the follow-up."""
import hashlib
import json
import os
from pathlib import Path
import random
import re
import subprocess

SEED = 20261216
V2 = """You are a software engineering agent in a Git repository. Solve the user's entire task, including any requested tests. You have shell access and no network.
Send EXACTLY ONE fenced bash code block per reply. Your whole reply is that block. You can run multiple shell commands and write multiple files inside that one block. Never put triple backticks in its contents. The harness will return command output. If you send zero or multiple blocks, NONE of the commands run. Resend the work as one block, then inspect what actually changed.

Example of a single reply writing two unrelated example files together (illustration only, do not create these files):
```bash
cat > example-a.txt <<'FIRST'
alpha
FIRST
cat > example-b.txt <<'SECOND'
beta
SECOND
git status --short
```

Inspect the repository, implement the requested changes, and check the files on disk. Use non-interactive, bounded commands that exit. Do not leave servers or watchers running. Run the required builds and tests, inspect the output, and correct errors. Verify that your changes satisfy the original request before finishing.
When done, your entire final response must be the following separate reply:
```bash
echo TASK_COMPLETE
```"""

V3 = """You are a software engineering agent in a Git repository. Implement the entire web app and tests requested by the user. Inspect the starter files first.

Send one or more complete fenced bash blocks per reply. Start each block with ```bash on its own line and end it with ``` on its own line. The blocks run in order as one shell action from the repository root, with set -e for multiple blocks. Only fenced shell commands run. Use quoted heredocs to write files. Keep replies short enough to finish each file in full.

The environment is offline. Dependencies are already available. Leave node_modules and package files intact. Never install or download packages. Use bounded commands that exit. Do not start a server or watcher.

Implement both the API and the UI. Match the user's exact wording for labels and accessible names. Associate each form label with its input. A placeholder alone is insufficient. Write and keep meaningful Vitest tests of your app in a .test.js or .test.jsx file. Check the files on disk.

After the last edit, send a separate reply containing just this check using the installed tools:
```bash
npx vitest run && npm run build
```
Inspect the output, fix any errors and repeat the check. Once verified, send a separate final reply:
```bash
echo TASK_COMPLETE
```"""

V4 = """You are a coding agent working in a Git repository. Implement the user's entire app, including its API, working React UI and tests.

Choose just the next action. Reply with one fenced bash block, then stop and wait for the real exit code and output. Only the first block runs. Every later block is discarded. Each action starts at the repository root. Use quoted heredocs to write files. Keep edits small enough to finish the block.

Inspect package.json and the starter files first. This is an offline ES module (ESM) project. Use imports and installed packages only. Leave the package files, configuration and node_modules intact. Never install packages or start a persistent server or watcher.

Implement all requested behavior. Check the files on disk and match the user's exact UI labels and accessible names. Write and retain meaningful Vitest tests of your implementation in .test.js or .test.jsx files. Use the installed test environments and libraries.

After your edits, send this exact block as a separate action:
```bash
npx vitest run && npm run build
```
Read the result. If the command fails, fix the problem and try again. If you take another action, repeat the check. Only after a successful check, finish with:
```bash
echo TASK_COMPLETE
```"""


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def schedule(tasks):
    """Shuffle within rounds, with each task visiting both CPU masks over three rounds."""
    if not tasks or len(set(tasks)) != len(tasks) or any(
            not re.fullmatch('c[1-4]_t0[1-5]', t) for t in tasks):
        raise ValueError('invalid task list')
    rng = random.Random(SEED)
    initial = {}
    for level in sorted({t[:2] for t in tasks}):
        group = sorted(t for t in tasks if t.startswith(level))
        rng.shuffle(group)
        initial.update({task: (i + int(level[1])) % 2 for i, task in enumerate(group)})
    lanes = [[], []]
    for rep in range(1, 4):
        for lane in range(2):
            block = [task for task in sorted(tasks) if (initial[task] + rep - 1) % 2 == lane]
            rng.shuffle(block)
            if rep == 1 and any(t.startswith(f'c{3+lane}') for t in block):
                block.insert(0, block.pop(next(i for i,t in enumerate(block) if t.startswith(f'c{3+lane}'))))
            lanes[lane].extend(dict(task=t, rep=rep, lane=lane) for t in block)
    return sorted(lanes[0]+lanes[1], key=lambda r: (lanes[r['lane']].index(r),r['lane']))


def setup(root, protocol, slots, prompt):
    root=Path(root)
    obj = dict(study_id=root.name, protocol=protocol, seed=SEED, slots=slots,
               prompt_sha256=digest(prompt), model='Qwen/Qwen3-Coder-30B-A3B-Instruct',
               revision='b2cff646eb4bb1d68355c01b18ae02e7cf42d120', dtype='bfloat16',
               temperature=0.7, max_steps=40, max_tokens=4096, tool_timeout=600,
               record_cpus=8, sizes=[1,2,4,8,16,32,64], repetitions=3,
               eligibility='Intact traces with measured tool time and no timeout. Separate by recorded grade.',
               bottleneck='Tool wall time exceeds recorded model time. Inspect CPU use separately.',
               primary='Successful recordings, three matching repetitions at every CPU count.',
               coverage='Below three distinct tasks, estimates are exploratory.')
    for name, value in [('prompt.txt',prompt),('experiment.json',json.dumps(obj,indent=2)+'\n')]:
        path=root/name
        if path.exists():
            if path.read_text()!=value:
                raise ValueError(f'conflict with frozen {path}')
        else:
            with path.open('x') as f:
                f.write(value)
    return obj


def read(root):
    path=Path(root)/'experiment.json'
    obj=json.loads(path.read_text())
    if (obj['study_id'] != Path(root).name or obj['protocol'] not in ('v1','v2','v3','v4') or
            digest(path.with_name('prompt.txt').read_text())!=obj['prompt_sha256']):
        raise ValueError('study identity or prompt mismatch')
    return obj


def metadata():
    if not os.environ.get('STUDY_ID'):
        return {}
    return dict(study_id=os.environ['STUDY_ID'],protocol=os.environ['STUDY_PROTOCOL'],
                prompt_sha256=os.environ['STUDY_PROMPT_SHA256'])


def grade_signature(text):
    """Stable grader evidence independent of timing, process IDs and temporary paths."""
    text=re.sub(r'\x1b\[[0-9;]*m','',text)
    if re.search(r'No space left on device|Cannot allocate memory|Out of memory|command not found|'
                 r'Cannot find module .vitest.|^Killed\s*$',text,re.M):
        return 'infrastructure-error'
    names=set()
    for line in text.splitlines():
        match=re.match(r'^\s*(?:FAIL(?:ED)?\s+|×\s+)(.+)',line)
        if match:
            name=re.split(r'\s+-\s+|\s+\d+(?:\.\d+)?m?s?\s*$|\s+\d+ms\s*$',match[1])[0]
            names.add(re.sub(r'\s+',' ',name.strip()))
    if names:
        return 'tests:'+digest('\n'.join(sorted(names)))
    for token in ('AssertionError','error:','FAILED','failed','Error','Aborted','Exception'):
        if token in text:
            return 'diagnostic:'+token
    return 'other' if text.strip() else 'silent'


def compare_sources(repo, final_commit):
    """Compare final Git contents before grading, outside all measurement windows."""
    if not re.fullmatch('[a-f0-9]{40}',final_commit):
        raise ValueError('invalid expected final commit')
    def git(*args):
        return subprocess.check_output(['git','--no-replace-objects',*args],cwd=repo,
                                       stderr=subprocess.PIPE)
    git('add','-A')
    delta=git('diff','--cached','--no-ext-diff','--no-textconv','--name-only','-z',final_commit,'--')
    names=[p.decode('utf-8','replace') for p in delta.split(b'\0') if p]
    # Generated binaries can embed timestamps. Keep the full difference count.
    changed=[p for p in names if not p.endswith(('.o','.a','.so','.lo','.pyc')) and p!='jq']
    return dict(source_match=not changed, changed_paths=changed[:20], git_differences=len(names),
                expected_tree=git('rev-parse',final_commit+'^{tree}').decode().strip(),
                observed_tree=git('write-tree').decode().strip())
