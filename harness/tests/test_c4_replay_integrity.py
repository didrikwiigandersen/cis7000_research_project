"""Local C4 dependency checks. Use a disposable Git fixture and simulated commands."""
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from harness import replay, study


class C4IntegrityTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.assets = Path(temp.name).resolve()
        self.modules = self.assets / 'cache/l4/node_modules'
        (self.modules / '.bin').mkdir(parents=True)
        for name in ('vite', 'vitest'):
            cli = self.modules / name
            cli.touch(mode=0o755)
            (self.modules / '.bin' / name).symlink_to('../' + name)
        self.work = self.assets / 'live'
        self.repo = self.work / 'repo'
        self.repo.mkdir(parents=True)
        self.link = self.repo / 'node_modules'
        env = patch.dict(os.environ, STUDY_ID='c4-test', STUDY_PROTOCOL='v3',
                         STUDY_PLATFORM='fixture', STUDY_PROMPT_SHA256='test',
                         STUDY_ASSETS=str(self.assets), SWEEP=str(self.assets))
        env.start()
        self.addCleanup(env.stop)

    def test_live_link_checked_before_agent_but_graded_as_left(self):
        def live():
            return study.sandbox(self.assets, self.work, [0], 'c4_t01', proxy='socket')

        for protocol in ('v3', 'v4'):
            with self.subTest(protocol=protocol), patch.dict(os.environ, STUDY_PROTOCOL=protocol):
                with self.assertRaisesRegex(ValueError, 'starter'):
                    live()
                self.link.symlink_to(self.assets)
                with self.assertRaisesRegex(ValueError, 'starter'):
                    live()
                self.link.unlink()
                self.link.symlink_to(self.modules)
                args = live()
                self.assertIn('npm_config_offline', args)
                self.assertIn(str(self.modules / '.vite'), args)
                self.link.unlink()
                study.sandbox(self.assets, self.work, [0], 'c4_t01', grade=True)
                self.assertFalse(self.link.is_symlink())

    def test_rejects_broken_or_outside_executable(self):
        cli = self.modules / '.bin/vitest'
        cli.unlink()
        with self.assertRaisesRegex(ValueError, 'vitest'):
            replay.c4_modules(self.assets)
        outside = self.assets / 'outside'
        outside.touch(mode=0o755)
        cli.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, 'vitest'):
            replay.c4_modules(self.assets)

    def test_calibration_mount_matches_bundle(self):
        for protocol, task in (('v4', 'c4_t01'), ('v3', 'c4_t01'), ('v2', study.PILOT[0])):
            with patch.dict(os.environ, STUDY_PROTOCOL=protocol), \
                    patch.object(study, 'sandbox', return_value=[]) as box, \
                    patch.object(study.subprocess, 'run'):
                study.verify(self.assets, list(range(8)))
                self.assertEqual([c.args[3] for c in box.call_args_list], [task, task])

    def test_ignored_dependency_recreated_once_for_each_cold_start(self):
        def git(*args):
            return subprocess.check_output(['git', '-c', 'user.name=test', '-c',
                                            'user.email=test@example.org', *args],
                                           cwd=self.repo, text=True).strip()

        (self.repo / '.gitignore').write_text('node_modules\n')
        git('init', '-q')
        git('add', '.gitignore')
        git('commit', '-qm', 'starter')
        head = git('rev-parse', 'HEAD')
        # The recorded attempt has replaced the ignored starter link with a directory.
        self.link.mkdir()
        (self.link / 'sentinel').write_text('final')
        tools = [dict(step=i, cmd='fixture', git_before=head, git_after=head, rc=0, wall=.1)
                 for i in (1, 2)]
        check = self.assets / 'check.sh'
        check.write_text('test ! -L "$1/node_modules"\n')
        (self.work / 'check.txt').write_text('pass\n')
        (self.work / 'check.log').touch()

        for protocol, rep in [('v4', 0), ('v4', 1), ('v3', 0), ('v3', 1), ('v2', 0)]:
            work = self.assets / f'{protocol}-{rep}'
            work.mkdir()
            args = SimpleNamespace(out=work / 'trace', repo=self.repo, study_rep=rep,
                                   check_script=str(check), tool_timeout=600)
            meta = dict(task_id='c4_t01', git_init=head, protocol=protocol)
            out = StringIO()
            observed = []

            def tool(cmd, repo, timeout):
                link = Path(repo) / 'node_modules'
                observed.append(link.is_symlink())
                if link.is_symlink():
                    self.assertEqual(os.readlink(link), str(self.modules))
                    link.unlink()  # Simulate an install detaching the supplied link.
                return dict(rc=0, timed_out=False, wall=.1), ''

            with patch.dict(os.environ, STUDY_PROTOCOL=protocol), \
                    patch.object(replay, 'STUDY_INPUT', self.work), \
                    patch.object(replay, 'run_tool', side_effect=tool):
                replay.replay(args, out, meta, tools, 'fixture', rep, work,
                              dict(cores=1, slurm_cpus=1, host='fixture'))
            end = json.loads(out.getvalue().splitlines()[-1])
            self.assertTrue(end['source_match'])
            self.assertTrue(end['grade_match'])
            self.assertEqual(observed, [protocol in ('v3', 'v4'), False])
            if protocol in ('v3', 'v4'):
                self.assertEqual(end['c4_dependencies'], 'starter-link')
            else:
                self.assertNotIn('c4_dependencies', end)
                self.assertTrue((work / 'repo/node_modules/sentinel').is_file())
            self.assertEqual((self.link / 'sentinel').read_text(), 'final')

    def test_v4_rejects_v3_trace_before_tools_run(self):
        work = self.assets / 'scratch'
        work.mkdir()
        args = SimpleNamespace(out=work / 'trace', repo=self.repo, study_rep=0,
                               check_script=None, tool_timeout=600)
        meta = dict(task_id='c4_t01', git_init='a' * 40, protocol='v3')
        out = StringIO()
        with patch.dict(os.environ, STUDY_PROTOCOL='v4'), patch.object(replay, 'restore'), \
                patch.object(replay, 'run_tool') as tool, \
                self.assertRaisesRegex(ValueError, 'initial v4 Git snapshot'):
            replay.replay(args, out, meta, [{}], 'fixture', 0, work, dict(cores=1))
        tool.assert_not_called()
        end = json.loads(out.getvalue().splitlines()[-1])
        self.assertEqual(end['status'], 'error')
        self.assertNotIn('c4_dependencies', end)


if __name__ == '__main__':
    unittest.main()
