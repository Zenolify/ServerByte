"""Offline checks for the native installer repair boundaries."""
from pathlib import Path
import re
import unittest


RECIPE = (Path(__file__).resolve().parents[1] / 'ServerByte.iss').read_text(encoding='utf-8')


def section(name):
    return re.search(rf'^\[{name}\]\n(.*?)(?=^\[|\Z)', RECIPE, re.M | re.S).group(1)


def routine(name):
    return re.search(
        rf'^(?:function|procedure) {name}\b.*?^end;', RECIPE, re.M | re.S
    ).group()


class WindowsRepairRecipeTests(unittest.TestCase):
    def test_repair_requires_matching_interactive_install_and_explicit_selection(self):
        detection = routine('InitializeWizard')
        for condition in ("'DisplayVersion'", "InstalledVersion = '{#AppVersion}'",
                          "'InstallLocation'", 'not WizardSilent', 'not HasExplicitTaskChoices'):
            self.assertIn(condition, detection)
        self.assertIn('SelectedValueIndex := 0', detection)
        self.assertIn(
            'Repairing := CanRepair and (MaintenancePage.SelectedValueIndex = 1)',
            routine('NextButtonClick'),
        )
        self.assertIn('(PageID = wpSelectTasks) and Repairing', routine('ShouldSkipPage'))

    def test_repair_writes_packaged_paths_and_respects_previous_shortcut_choices(self):
        destinations = set(re.findall(r'DestDir: "([^"]+)"', section('Files')))
        self.assertEqual(destinations, {r'{app}', r'{app}\_internal'})
        self.assertIn('UsePreviousTasks=yes', section('Setup'))
        icons = section('Icons')
        for task in ('desktopapp', 'desktopsetup', 'bootservice'):
            self.assertRegex(icons, rf'Tasks: {task}; Check: ShouldWrite')
        self.assertIn('not FileExists(ExpandConstant(Path))', routine('ShouldWriteShortcut'))
        self.assertIn('ServiceExists and ShouldWriteShortcut', routine('ShouldWriteBootShortcut'))
        self.assertIn('Check: CanOfferLaunch', section('Run'))
        self.assertIn('Result := not Repairing', routine('CanOfferLaunch'))

    def test_repair_restores_running_service_without_changing_configuration(self):
        preparation = routine('PrepareRepairService')
        self.assertIn('if State = ServiceRunning then', preparation)
        self.assertLess(preparation.index('StartMode >= ServiceStartDisabled'),
                        preparation.index('RestoreRunningService := True'))
        self.assertIn('WaitForService(ServiceStopped, True)', preparation)
        restore = routine('RestoreRepairService')
        self.assertIn("RunAdmin('sc.exe', 'start ' + ServiceName)", restore)
        for operation in ('create ', 'config ', 'delete ', 'sidtype ', 'privs ', 'icacls.exe'):
            self.assertNotIn(operation, preparation + restore)
        completion = routine('CurStepChanged')
        self.assertIn('if not RestoreRepairService then', completion)
        self.assertRegex(completion, r'end else begin\s+WizardForm\.StatusLabel.*?;\s+'
                         r'WizardForm\.StatusLabel\.Update;\s+ConfigureBootService;')
        self.assertIn('RestoreRunningService and not RestoreRepairService',
                      routine('DeinitializeSetup'))


if __name__ == '__main__':
    unittest.main()
