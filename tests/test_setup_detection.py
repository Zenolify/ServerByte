"""Detection fixtures never connect to sockets, disks or Docker pipes."""
import os
from pathlib import PureWindowsPath
import socket
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import checks
import setup_detection as detection


class SetupDetectionTests(unittest.TestCase):
    def test_inventory_handles_missing_d_and_returns_all_fixed_presets(self):
        expected_ports = {
            'Immich': 2283, 'Jellyfin': 8096, 'Nextcloud': 8080, 'Tinsel FM': 3000,
            'Minecraft': 25565, 'HTTPS TCP': 443, 'Syncthing TCP': 8384,
        }
        with (
            patch.object(detection.sys, 'platform', 'win32'),
            patch.object(detection, '_docker_status', return_value='fixture Docker'),
            patch.object(detection.drives, 'capacity', side_effect=[
                SimpleNamespace(free=12_500_000_000, total=256_000_000_000), FileNotFoundError,
            ]) as capacity,
            patch.object(detection, '_tcp_reachable', side_effect=lambda port: port == 2283) as reachable,
        ):
            result = detection.detect()

        self.assertRegex(result['python'], r'^Python \d+\.\d+\.\d+$')
        self.assertEqual(result['docker'], 'fixture Docker')
        self.assertEqual(result['drives'], {
            'C:': '12.5 GB free of 256.0 GB', 'D:': 'Missing or unavailable local fixed drive',
        })
        self.assertEqual(capacity.call_args_list, [call('C:'), call('D:')])
        self.assertEqual(result['services'], {label: port == 2283 for label, port in expected_ports.items()})
        self.assertEqual(reachable.call_args_list, [call(port) for port in expected_ports.values()])

    def test_presets_validate_without_configuration_or_recovery_details(self):
        for label, spec in detection.PRESETS.items():
            with self.subTest(label=label):
                checks.validate(spec)
                self.assertEqual(spec['policy'], 'observe')
                self.assertTrue(spec.keys() <= {'kind', 'port', 'policy', 'edition'})
        self.assertEqual(detection.PRESETS['Minecraft']['edition'], 'unknown')
        self.assertEqual(detection.PRESETS['HTTPS TCP']['kind'], 'tcp')
        self.assertEqual(detection.PRESETS['Syncthing TCP']['kind'], 'tcp')

    def test_tcp_uses_only_bounded_ipv4_loopback_connect_and_closes(self):
        for error in (None, TimeoutError, ConnectionRefusedError):
            with self.subTest(error=error), patch.object(detection.socket, 'socket') as factory:
                sock = factory.return_value
                sock.__enter__.return_value = sock
                sock.connect.side_effect = error
                self.assertEqual(detection._tcp_reachable(8096), error is None)
                factory.assert_called_once_with(socket.AF_INET, socket.SOCK_STREAM)
                self.assertEqual([entry for entry in sock.mock_calls if entry[0] != '__exit__'], [
                    call.__enter__(), call.settimeout(0.25), call.connect(('127.0.0.1', 8096)),
                ])
                sock.__exit__.assert_called_once()

    def test_local_docker_executable_search_skips_relative_and_unc_entries(self):
        path = r'relative;C:relative;\\server\share;Z:\mapped;"C:\Program Files\Docker\bin"'
        with (
            patch.dict(os.environ, PATH=path, DOCKER_HOST='tcp://fixture.invalid:2375'),
            patch.object(detection, 'regular_stat', side_effect=[OSError, Mock()]) as stat,
        ):
            self.assertTrue(detection._docker_cli_available())
        self.assertEqual(stat.call_args_list, [
            call(PureWindowsPath(r'Z:\mapped\docker.exe')),
            call(PureWindowsPath(r'C:\Program Files\Docker\bin\docker.exe')),
        ])

    def test_pipe_availability_is_bounded_and_does_not_claim_engine_health(self):
        for outcomes, available in (([False, True], True), ([False, False], False)):
            with (
                self.subTest(outcomes=outcomes),
                patch.object(detection.sys, 'platform', 'win32'),
                patch.object(detection, '_docker_cli_available', return_value=True),
                patch.object(detection.ctypes, 'windll', create=True) as dll,
            ):
                wait = dll.kernel32.WaitNamedPipeW
                wait.side_effect = outcomes
                availability = 'available' if available else 'unavailable'
                self.assertEqual(detection._docker_status(),
                                 f'Docker CLI found; local pipe {availability} (engine unverified)')
                self.assertEqual(wait.call_args_list, [
                    call(r'\\.\pipe\docker_engine', 1), call(r'\\.\pipe\dockerDesktopLinuxEngine', 1),
                ])

    def test_no_pipe_check_when_docker_cli_is_missing(self):
        with (
            patch.object(detection.sys, 'platform', 'win32'),
            patch.object(detection, '_docker_cli_available', return_value=False),
            patch.object(detection.ctypes, 'windll', create=True) as dll,
        ):
            self.assertEqual(detection._docker_status(), 'Docker CLI not found on local PATH')
            dll.kernel32.WaitNamedPipeW.assert_not_called()

    def test_other_platforms_skip_windows_apis(self):
        with (
            patch.object(detection.sys, 'platform', 'linux'),
            patch.object(detection.drives, 'capacity') as capacity,
            patch.object(detection, '_docker_cli_available') as docker_cli,
            patch.object(detection, '_tcp_reachable', return_value=False),
        ):
            result = detection.detect()
        self.assertEqual(result['docker'], 'Windows Docker check unavailable')
        self.assertEqual(set(result['drives'].values()), {'Windows drive check unavailable'})
        capacity.assert_not_called()
        docker_cli.assert_not_called()
