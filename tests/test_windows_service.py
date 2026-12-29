import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import windows_service as service


class ServiceLifecycleTests(unittest.TestCase):
    def record_status(self, status):
        self.statuses.append((status.state, status.accepted_controls, status.win32_error))

    def setUp(self):
        self.statuses = []
        self.lifecycle = service.ServiceLifecycle(self.record_status)

    def test_stop_after_ready(self):
        def monitor(stop, ready):
            self.assertFalse(stop.is_set())
            ready()
            self.assertEqual(self.lifecycle.control(service.STOP), 0)
            self.assertTrue(stop.is_set())
            ready()

        self.lifecycle.run(monitor)
        self.assertEqual(self.statuses, [
            (service.START_PENDING, 0, 0),
            (service.RUNNING, 5, 0),
            (service.STOP_PENDING, 0, 0),
            (service.STOPPED, 0, 0),
        ])

    def test_shutdown_and_interrogate(self):
        def monitor(stop, ready):
            ready()
            self.assertEqual(self.lifecycle.control(service.INTERROGATE), 0)
            self.assertEqual(self.lifecycle.control(service.SHUTDOWN), 0)
            self.assertTrue(stop.is_set())

        self.lifecycle.run(monitor)
        self.assertEqual([status[0] for status in self.statuses], [
            service.START_PENDING, service.RUNNING, service.RUNNING,
            service.STOP_PENDING, service.STOPPED,
        ])

    def test_startup_error_reports_failure(self):
        def monitor(_stop, _ready):
            raise OSError('Port unavailable')

        self.lifecycle.run(monitor)
        self.assertEqual(self.statuses, [
            (service.START_PENDING, 0, 0),
            (service.STOPPED, 0, service.SERVICE_SPECIFIC_ERROR),
        ])

    def test_monitor_uses_fixed_state_and_no_inherited_credentials(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            data = root / 'service-data'
            data.mkdir()
            inherited = {'SERVERBYTE_CONFIG': 'desktop.json', 'FROSTBYTE_VIEW_PASSWORD': 'secret',
                         'TRIGGER_SECRET_KEY': 'secret'}
            with (patch.dict(os.environ, inherited, clear=True),
                  patch.object(service.sys, 'executable', str(root / 'ServerByte.exe')),
                  patch.object(service.os, 'chdir') as chdir,
                  patch('server.main') as server_main):
                service.monitor(self.lifecycle.stop, self.lifecycle.ready)
                self.assertEqual(dict(os.environ), {'SERVERBYTE_DATA_DIR': str(data)})
                chdir.assert_called_once_with(root)
                server_main.assert_called_once_with(
                    ['--port', str(service.PORT)], service_mode=True,
                    stop_event=self.lifecycle.stop, ready=self.lifecycle.ready,
                )


if __name__ == '__main__':
    unittest.main()
