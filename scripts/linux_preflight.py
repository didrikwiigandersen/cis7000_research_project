"""Run on a disposable Linux worker with all workloads prepared. No study results written."""
from pathlib import Path
import argparse
import json
import os
import shutil
from http.server import BaseHTTPRequestHandler
import socketserver
import subprocess
import sys
import tempfile
import threading

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from harness import study, relay

class Local(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert self.headers['Authorization'] == 'Bearer fixture'
        if len(body['messages'])==2:
            cmd = """python3 - <<'END'
import csv, json
with open('data.csv') as source, open('data.json','w') as target:
    json.dump([dict(row, age=int(row['age'])) for row in csv.DictReader(source)],target)
END"""
        else:
            cmd = 'echo TASK_COMPLETE'
        ticks = chr(96)*3
        answer = dict(choices=[dict(delta=dict(content=ticks+'bash\n'+cmd+'\n'+ticks))])
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.end_headers()
        self.wfile.write(('data: '+json.dumps(answer)+'\n\ndata: [DONE]\n\n').encode())


def test(full=False):
    cpus = sorted(os.sched_getaffinity(0))[:8]
    assert len(cpus)==8
    os.environ.update(STUDY_PLATFORM='fixture', MODEL=study.MODEL)
    original=Path(os.environ['SWEEP'])
    with tempfile.TemporaryDirectory(prefix='scratch_test_') as temp:
        root = Path(temp)
        for p in ('runs','replays','staging','logs','locks'):
            (root/p).mkdir()
        for p in ('node','envs','cache','rustup','cargo','source-revision.txt'):
            (root/p).symlink_to(original/p)
        with socketserver.ThreadingTCPServer(('127.0.0.1',0),Local) as server:
            threading.Thread(target=server.serve_forever,daemon=True).start()
            url = f'http://127.0.0.1:{server.server_address[1]}/v1'
            with relay.serve(root/'fake.sock',url,'fixture'):
                study.capture(root,cpus,'c1_t05',1,root/'fake.sock')
            server.shutdown()
        run = next((root/'runs').iterdir()).name
        assert study.record_slot(root,'c1_t05',1)['eligible']
        study.replay_cell(root,cpus,run)
        assert study.replay_ready(root,run,len(cpus))
        assert all(e['check']=='pass' and not e['rc_mismatches'] for e in
                   study.event_file(next((root/'replays').glob('*.jsonl'))) if e['type']=='replay_end')
        print('Isolated synthetic capture and all three replays passed')
        tasks = (sorted({task for task, _ in study.recordings()}) if full else
                 ['c4_t01','c3_t04','c2_t02'])
        for task in tasks:
            w = study.CODE/'workloads'/task
            scratch=root/task
            scratch.mkdir()
            shutil.copytree(w/'repo',scratch/'repo',symlinks=True)
            shutil.copytree(w/'solution',scratch/'repo',dirs_exist_ok=True)
            cmd=study.sandbox(original,scratch,cpus,task,grade=True)
            if task=='c3_t04' and not full:
                args=['bash','-ec','cd repo; cargo metadata --locked --offline --format-version 1 >/dev/null']
            else:
                args=['bash',f'/study/{task}/check.sh','/work/repo']
            subprocess.run(cmd+args,check=True)
            print('Isolated environment passed',task,flush=True)
            shutil.rmtree(scratch)
if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--full', action='store_true',
                        help='Run the real acceptance test on each of the 20 reference solutions in isolation')
    test(parser.parse_args().full)
