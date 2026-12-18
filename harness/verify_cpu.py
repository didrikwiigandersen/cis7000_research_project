"""Check idle, serial and parallel CPU work before launching a campaign."""
import os
import sys
from metrics import run_tool, worker_metadata

n = int(sys.argv[1])
assert len(os.sched_getaffinity(0)) == n
assert not os.path.exists('/root/.ssh') and not os.path.exists('/home/ubuntu/.aws')
assert not os.getenv('OPENAI_API_KEY')
rc, out = run_tool('nproc', '/work', 5)
assert rc['rc'] == 0 and int(out.strip()) == n
info = worker_metadata()
print('effective limits',info['affinity_cpus'],info['cpu_quota'],info['memory_limit_bytes'],flush=True)
# Fork from one local interpreter to avoid measuring cold imports over shared storage.
def burn(count):
    return f"""exec /usr/bin/python3 -S - <<'SPIN'
import os, time
end = time.monotonic() + 2.0
for _ in range({count}):
    if not os.fork():
        while time.monotonic() < end: pass
        os._exit(0)
for _ in range({count}): os.wait()
SPIN"""

busy = []
for kind, cmd in [('wait','sleep 0.5'),('single',burn(1)),('parallel',burn(n))]:
    event, text = run_tool(cmd, '/work', 20)
    assert event['rc'] == 0 and not text, (event, text)
    busy.append(event['cpu']/event['wall'])
    print(n, kind, round(busy[-1],3), 'average busy CPUs',flush=True)
assert busy[0]<0.25 and 0.35<busy[1]<1.25 and (n==1 or busy[2]>1.4), busy
