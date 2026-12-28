from concurrent.futures import ThreadPoolExecutor
import json
import subprocess
import sys
from threading import Event, Lock
import unittest
from unittest.mock import patch

import integrations as io


PYTHON_PROCESS = subprocess.Popen
CONTAINER_ID = 'a' * 64


@unittest.skipUnless(sys.platform in ('win32', 'linux'), 'No local Docker endpoint on this platform')
class DockerBudget(unittest.TestCase):
    def test_exact_shared_limit_preserves_stdout_and_log_stderr(self):
        script = "import os; os.write(1, b'a\\r\\n'); os.write(2, b'b\\r\\n')"
        with patch.object(io, 'DOCKER_OUTPUT_LIMIT', 6), patch.object(
                io.subprocess, 'Popen', side_effect=lambda _, **opts: PYTHON_PROCESS(
                    [sys.executable, '-c', script], **opts)):
            self.assertEqual(io.docker('logs', '--tail', '60', CONTAINER_ID), 'a\nb\n')
            self.assertEqual(io.docker('start', CONTAINER_ID), 'a\n')

    def test_overflow_is_rejected_on_either_pipe_or_combined(self):
        for stdout, stderr in ((16385, 0), (0, 16385), (8192, 8193)):
            with self.subTest(stdout=stdout, stderr=stderr):
                script = f"import os; os.write(1, b'x'*{stdout}); os.write(2, b'y'*{stderr})"
                with patch.object(io, 'DOCKER_OUTPUT_LIMIT', 16384), patch.object(
                        io.subprocess, 'Popen', side_effect=lambda _, **opts: PYTHON_PROCESS(
                            [sys.executable, '-c', script], **opts)):
                    with self.assertRaisesRegex(OSError, '^Docker output limit exceeded$'):
                        io.docker(*io.DOCKER_INVENTORY[0])

    def test_log_overflow_is_optional_with_no_partial_summary(self):
        def launch(args, **opts):
            script = (f"print({json.dumps([CONTAINER_ID, '/app', 'exited'])!r})" if 'inspect' in args
                      else "import os; os.write(2, b'private log line\\n'*2048)")
            return PYTHON_PROCESS([sys.executable, '-c', script], **opts)

        with patch.object(io, 'DOCKER_OUTPUT_LIMIT', 1024), patch.object(io.subprocess, 'Popen', side_effect=launch):
            self.assertEqual(io.inspect('app'), (io.ContainerIdentity(CONTAINER_ID, '/app', 'exited'),
                                                'Logs unavailable'))

    def test_timeout_reaps_child_and_allows_retry(self):
        children = []

        def launch(_, **opts):
            script = "import time; time.sleep(60)" if not children else "print('ready')"
            child = PYTHON_PROCESS([sys.executable, '-c', script], **opts)
            children.append(child)
            return child

        with patch.object(io.subprocess, 'Popen', side_effect=launch):
            with patch.object(io, 'DOCKER_READ_TIMEOUT', 0.25):
                with self.assertRaisesRegex(OSError, '^Docker request timed out$'):
                    io.docker(*io.DOCKER_INVENTORY[0])
            self.assertIsNotNone(children[0].poll())
            self.assertEqual(io.docker(*io.DOCKER_INVENTORY[0]), 'ready\n')

    def test_nonzero_exit_omits_process_output(self):
        script = "import sys; print('private error', file=sys.stderr); sys.exit(1)"
        with patch.object(io.subprocess, 'Popen', side_effect=lambda _, **opts: PYTHON_PROCESS(
                [sys.executable, '-c', script], **opts)):
            with self.assertRaisesRegex(OSError, '^Docker request failed$'):
                io.docker('logs', '--tail', '60', CONTAINER_ID)

    def test_inventory_and_recovery_can_overlap_but_third_call_is_rejected(self):
        both_started = Event()
        lock = Lock()
        children = []

        def launch(_, **opts):
            child = PYTHON_PROCESS([sys.executable, '-c', 'import time; time.sleep(60)'], **opts)
            with lock:
                children.append(child)
                if len(children) == 2:
                    both_started.set()
            return child

        with patch.object(io.subprocess, 'Popen', side_effect=launch) as popen, ThreadPoolExecutor(2) as pool:
            pending = [pool.submit(io.docker, *io.DOCKER_INVENTORY[0]), pool.submit(io.docker, 'start', CONTAINER_ID)]
            try:
                self.assertTrue(both_started.wait(timeout=5))
                with self.assertRaisesRegex(OSError, '^Docker request budget busy$'):
                    io.docker('logs', '--tail', '60', CONTAINER_ID)
                self.assertEqual(popen.call_count, 2)
            finally:
                for child in children:
                    if child.poll() is None:
                        child.kill()
            for task in pending:
                with self.assertRaisesRegex(OSError, '^Docker request failed$'):
                    task.result(timeout=5)

        with patch.object(io.subprocess, 'Popen', side_effect=lambda _, **opts: PYTHON_PROCESS(
                [sys.executable, '-c', "print('ready')"], **opts)):
            self.assertEqual(io.docker(*io.DOCKER_INVENTORY[0]), 'ready\n')
