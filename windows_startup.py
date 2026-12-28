"""Generate a reviewable Windows Task Scheduler definition. Never register it."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent
SCHEMA = 'http://schemas.microsoft.com/windows/2004/02/mit/task'


def definition(root, executable, user, boot=False, warmup=180, *, desktop=False):
    if desktop and boot:
        raise ValueError('Tray startup requires an interactive sign-in')
    if type(warmup) is not int or not 0 <= warmup <= 1800:
        raise ValueError('Warmup must be 0 to 1800 seconds')
    if not root.is_absolute() or not executable.is_absolute() or not user:
        raise ValueError('Use absolute paths and a Windows account')
    # Task Scheduler expands environment variables in action fields.
    if any(c in str(path) for path in (root, executable) for c in ('%', '"', '\n', '\r')):
        raise ValueError('Use simple paths without quotes, percent signs or line breaks')
    task = ET.Element('Task', version='1.2', xmlns=SCHEMA)
    add = ET.SubElement
    trigger = add(add(task, 'Triggers'), 'BootTrigger' if boot else 'LogonTrigger')
    if not boot:
        add(trigger, 'UserId').text = user
    add(trigger, 'Delay').text = 'PT30S'
    principal = add(add(task, 'Principals'), 'Principal', id='Owner')
    add(principal, 'UserId').text = user
    add(principal, 'LogonType').text = 'Password' if boot else 'InteractiveToken'
    add(principal, 'RunLevel').text = 'LeastPrivilege'
    settings = add(task, 'Settings')
    add(settings, 'MultipleInstancesPolicy').text = 'IgnoreNew'
    add(settings, 'DisallowStartIfOnBatteries').text = 'false'
    add(settings, 'StopIfGoingOnBatteries').text = 'false'
    add(settings, 'StartWhenAvailable').text = 'true'
    add(settings, 'ExecutionTimeLimit').text = 'PT0S'
    restart = add(settings, 'RestartOnFailure')
    add(restart, 'Interval').text = 'PT1M'
    add(restart, 'Count').text = '3'
    action = add(add(task, 'Actions', Context='Owner'), 'Exec')
    add(action, 'Command').text = str(executable)
    script = root / ('desktop.py' if desktop else 'server.py')
    args = [str(script), '--require-config', '--docker-warmup', str(warmup)]
    if desktop:
        args.append('--tray')
    add(action, 'Arguments').text = subprocess.list2cmdline(args)
    add(action, 'WorkingDirectory').text = str(root)
    ET.indent(task)
    return ET.tostring(task, encoding='utf-16', xml_declaration=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--boot', action='store_true', help='Generate a pre-login boot trigger')
    parser.add_argument('--docker-warmup', type=int, default=180, metavar='SECONDS')
    args = parser.parse_args()
    if os.name != 'nt':
        parser.error('Generate on the target Windows machine')
    pythonw = Path(sys.executable).with_name('pythonw.exe')
    if not pythonw.is_file() or not (ROOT / 'server.py').is_file():
        parser.error('Expected pythonw.exe alongside Python and server.py alongside this generator')
    account = os.environ['USERDOMAIN'] + '\\' + os.environ['USERNAME']
    data = definition(ROOT, pythonw, account, args.boot, args.docker_warmup)
    path = ROOT / 'ServerByte-startup.xml'
    with path.open('xb') as output:
        output.write(data)
    print(f'Created {path} for review. No task registered.')


if __name__ == '__main__':
    main()
