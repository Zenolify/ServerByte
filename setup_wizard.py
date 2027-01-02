"""Local, interactive ServerByte setup. Importing this module never probes or writes."""
import copy
import errno
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from uuid import uuid4

import integrations
import notifications
from local_files import checked_directory, outside_public, read_bounded, regular_stat
from server import Access
from settings_env import setting
from setup_detection import PRESETS, detect
from setup_troubleshooting import TroubleshootingWizard
import windows_startup

ROOT = Path(__file__).resolve().parent
LIMIT = 1024 * 1024
TASK = 'ServerByte-setup.xml'
RECEIPT = '.serverbyte-setup.sha256'
DASHBOARD_ENDPOINT = ('127.0.0.1', 8000)
DASHBOARD_URL = f'http://{DASHBOARD_ENDPOINT[0]}:{DASHBOARD_ENDPOINT[1]}'


class SetupConfigError(ValueError):
    """A fixed, user-facing instruction which contains no configuration values."""


def dashboard_port_hint():
    """Try the dashboard's one loopback bind and immediately release it."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if os.name == 'nt':
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(DASHBOARD_ENDPOINT)
    except OSError as error:
        if error.errno == errno.EADDRINUSE or getattr(error, 'winerror', None) == 10048:
            return ('Port 8000 is already in use. If ServerByte is running, open it from the tray. '
                    'To launch with new settings, stop the existing copy first.')
        if error.errno == errno.EACCES or getattr(error, 'winerror', None) == 10013:
            return ('Port 8000 may be reserved or held exclusively by another app. '
                    'Check for a running ServerByte copy, then ask your administrator about the port if needed.')
        return 'Could not check port 8000. If launch fails, see the dashboard troubleshooting in docs/setup.md.'
    return 'Dashboard port 8000 was available when checked.'


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('Duplicate JSON keys')
    return obj


def _read(path):
    try:
        return read_bounded(path, LIMIT)
    except FileNotFoundError:
        return None


def _publish(path, data, prior=None):
    """Stage beside the destination. Keep original bytes before replacing a configuration."""
    if len(data) > LIMIT:
        raise ValueError('File too large')
    checked_directory(path.parent)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.serverbyte-', suffix='.tmp',
                                     delete=False) as stream:
        tmp = Path(stream.name)
        identity = os.fstat(stream.fileno())
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except OSError:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        if not os.path.samestat(identity, regular_stat(tmp)) or _read(path) != prior:
            raise ValueError('Files changed during setup')
        if prior is None:
            # Atomic exclusive creation, including a second wizard saving concurrently.
            if os.name == 'nt':
                tmp.rename(path)
            else:
                os.link(tmp, path)
                tmp.unlink()
            return
        backup = path.with_name('.serverbyte-' + uuid4().hex + '.bak')
        if os.name == 'nt':
            # Preserve Windows file permissions and keep the replaced file.
            import ctypes
            from ctypes import wintypes
            replace = ctypes.WinDLL('kernel32', use_last_error=True).ReplaceFileW
            replace.argtypes = [wintypes.LPCWSTR] * 3 + [wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
            replace.restype = wintypes.BOOL
            if not replace(str(path), str(tmp), str(backup), 0, None, None):
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            _publish(backup, prior)
            if _read(path) != prior:
                raise ValueError('Configuration changed')
            tmp.replace(path)
    finally:
        if os.path.lexists(tmp) and os.path.samestat(identity, regular_stat(tmp)):
            tmp.unlink()


def remove_setup(root):
    """Remove only an unchanged wizard export. Never alter Task Scheduler or data."""
    root = checked_directory(root)
    xml, receipt = root / TASK, root / RECEIPT
    if not os.path.lexists(xml) or not os.path.lexists(receipt):
        return False
    original_xml, original_receipt = regular_stat(xml), regular_stat(receipt)
    data = _read(xml)
    if data is None or _read(receipt) != hashlib.sha256(data).hexdigest().encode('ascii'):
        return False
    if not os.path.samestat(original_xml, regular_stat(xml)) or _read(xml) != data:
        return False
    if not os.path.samestat(original_receipt, regular_stat(receipt)):
        return False
    xml.unlink()
    receipt.unlink()
    return True


def config_hint(error):
    if isinstance(error, SetupConfigError):
        return str(error)
    return ('Check that the configuration and data locations are private local paths and that the JSON file '
            'is readable. Check SERVERBYTE_CONFIG and SERVERBYTE_DATA_DIR if you use custom paths.')


def launch_prerequisite_hint(root, executable):
    """Check launcher files without executing them or writing a probe file."""
    required = (executable,) if executable else (root / 'server.py', root / 'desktop.py')
    try:
        for path in required:
            regular_stat(path)
    except OSError:
        if executable:
            return 'The installed app is unavailable. Check the ServerByte installation.'
        return 'The portable app files are unavailable. Extract the complete ZIP into a local folder.'
    if not executable and not Path(sys.executable).with_name('pythonw.exe').is_file():
        return 'Desktop launch needs pythonw.exe. Check your Python installation or use Console after saving.'
    return 'Launch files are present.'


class Plan:
    def __init__(self, root, *, executable=None):
        self.root = checked_directory(root)
        self.executable = executable
        self.path = outside_public(setting('CONFIG', self.root / 'home.json'))
        self.data = outside_public(setting('DATA_DIR', self.root / '.data'), directory=True)
        public = (self.root / 'public').resolve()
        if any(path.resolve().is_relative_to(public) for path in (self.path, self.data)):
            raise ValueError('Private files belong outside public')
        if (self.path.suffix.lower() != '.json' or self.path == self.data
                or self.path.is_relative_to(self.data) and self.path.name.lower() in ('notes.json', 'mcp-health.json')):
            raise SetupConfigError('Choose a private .json configuration file separate from the data files.')
        try:
            self.original = _read(self.path)
        except ValueError:
            raise SetupConfigError('The configuration exceeds 1 MiB. Review its size before retrying.') from None
        if self.original is None and setting('CONFIG') is not None:
            raise SetupConfigError('The custom configuration is missing. Check SERVERBYTE_CONFIG or its legacy equivalent.')
        if self.original is None:
            try:
                checked_directory(self.path.parent)
            except OSError:
                raise SetupConfigError('Create or choose a private local folder for the configuration before retrying.') from None
        try:
            self.base = (json.loads(self.original.decode('utf-8-sig'), object_pairs_hook=_unique)
                         if self.original is not None else {'services': {}})
        except json.JSONDecodeError as error:
            raise SetupConfigError(f'Fix the JSON syntax at line {error.lineno}, column {error.colno}.') from None
        except UnicodeDecodeError:
            raise SetupConfigError('Save the configuration as UTF-8 and retry.') from None
        except (ValueError, RecursionError):
            raise SetupConfigError('Check the JSON for duplicate keys or unsupported nesting or values.') from None
        self.preview([])

    def preview(self, labels):
        try:
            cfg = copy.deepcopy(self.base)
        except RecursionError:
            raise SetupConfigError('Reduce the nesting in the configuration and retry.') from None
        if not isinstance(cfg, dict):
            raise SetupConfigError('The configuration must contain a JSON object.')
        services = cfg.get('services', {})
        if not isinstance(services, dict):
            raise SetupConfigError('Use a JSON object for the services settings.')
        for label in labels:
            if label not in PRESETS:
                raise ValueError('Unknown service')
            spec = PRESETS[label]
            if any(existing.casefold() == label.casefold() for existing in services):
                continue
            cfg.setdefault('services', {})[label] = dict(spec, policy='observe')
        for validate, hint in (
            (integrations.validate_config, 'Check service, peer and monitoring settings in the configuration.'),
            (Access, 'Check browser access settings and the required password environment variables.'),
            (notifications.validate, 'Check notification settings and the required environment variables.'),
        ):
            try:
                validate(cfg)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
                raise SetupConfigError(hint) from None
        try:
            json.dumps(cfg, allow_nan=False)
        except (ValueError, RecursionError):
            raise SetupConfigError('Replace non-finite numbers or deeply nested values in the configuration.') from None
        return cfg

    def launch_prerequisite_hint(self):
        return launch_prerequisite_hint(self.root, self.executable)

    def _check_current(self):
        if outside_public(setting('CONFIG', self.root / 'home.json')) != self.path or _read(self.path) != self.original:
            raise ValueError('Configuration changed. Reopen setup.')
        if outside_public(setting('DATA_DIR', self.root / '.data'), directory=True) != self.data:
            raise ValueError('Data location changed')

    def save(self, labels):
        cfg = self.preview(labels)
        self._check_current()
        if self.original is not None and cfg == self.base:
            return
        raw = (json.dumps(cfg, indent=2, allow_nan=False) + '\n').encode()
        _publish(self.path, raw, self.original)
        self.original, self.base = raw, cfg
        self._check_current()

    def _ready(self):
        self._check_current()
        if self.original is None:
            raise ValueError('Save first')
        self.preview([])
        regular_stat(self.executable or self.root / 'server.py')

    def startup(self, *, desktop=False):
        self._ready()
        if self.executable:
            raise ValueError('Use the installed app startup instructions')
        if setting('CONFIG') is not None or setting('DATA_DIR') is not None:
            raise ValueError('Review custom paths with the standalone startup guide')
        executable = Path(sys.executable).with_name('pythonw.exe')
        if not executable.is_file() or not all(os.getenv(key) for key in ('USERDOMAIN', 'USERNAME')):
            raise ValueError('Windows account and pythonw.exe required')
        account = os.environ['USERDOMAIN'] + '\\' + os.environ['USERNAME']
        if desktop:
            regular_stat(self.root / 'desktop.py')
        data = windows_startup.definition(self.root, executable, account, desktop=desktop)
        xml, receipt = self.root / TASK, self.root / RECEIPT
        if os.path.lexists(xml) or os.path.lexists(receipt):
            raise FileExistsError('Setup export exists')
        digest = hashlib.sha256(data).hexdigest().encode('ascii')
        _publish(receipt, digest)
        identity = regular_stat(receipt)
        try:
            _publish(xml, data)
        except (ValueError, OSError):
            if os.path.samestat(identity, regular_stat(receipt)) and _read(receipt) == digest:
                receipt.unlink()
            raise

    def uninstall(self):
        return remove_setup(self.root)

    def launch_desktop(self, *, open_dashboard=False):
        self._ready()
        options = ['--open-dashboard'] if open_dashboard else []
        if self.executable:
            return subprocess.Popen([str(self.executable), *options], cwd=self.executable.parent)
        executable = Path(sys.executable).with_name('pythonw.exe')
        script = self.root / 'desktop.py'
        regular_stat(script)
        if not executable.is_file():
            raise FileNotFoundError('Missing pythonw.exe')
        return subprocess.Popen([str(executable), str(script), '--require-config', *options], cwd=self.root)

    def launch(self):
        self._ready()
        return subprocess.Popen([sys.executable, str(self.root / 'server.py'), '--require-config'],
                                cwd=self.root, creationflags=getattr(subprocess, 'CREATE_NEW_CONSOLE', 0))


class Wizard:
    """Windows setup and first-run checklist. Hardware checks run only on request."""

    def __init__(self, window, root=ROOT, *, executable=None):
        import tkinter as tk
        from tkinter import ttk, messagebox
        self.window, self.root = window, root
        self.executable = executable
        self.tk, self.ttk, self.dialog = tk, ttk, messagebox
        window.title('ServerByte setup')
        window.resizable(False, False)
        self.body = ttk.Frame(window, padding=(22, 14))
        self.body.pack(fill='both', expand=True)
        self.body.columnconfigure(0, weight=1)
        self.start = tk.BooleanVar(window, False)
        self.open_dashboard = tk.BooleanVar(window, False)
        self.choices = {}
        self.results = None
        self.scanning = False
        self.show_choices()

    def page(self, title, caption):
        for widget in self.body.winfo_children():
            widget.destroy()
        ttk = self.ttk
        ttk.Label(self.body, text='SERVERBYTE    /    WINDOWS', foreground='#176884',
                  font=('Segoe UI', 9, 'bold')).grid(sticky='w')
        ttk.Label(self.body, text=title, font=('Segoe UI', 17, 'bold')).grid(sticky='w', pady=(3, 4))
        self.note(caption)

    def note(self, text):
        self.ttk.Label(self.body, text=text, wraplength=self.window.winfo_fpixels('360p'),
                       justify='left').grid(sticky='w', pady=(0, 9))

    def actions(self, buttons):
        bar = self.ttk.Frame(self.body)
        bar.grid(sticky='ew', pady=(10, 2))
        for label, command in buttons:
            self.ttk.Button(bar, text=label, command=command).pack(side='left', padx=(0, 8))

    def show_choices(self):
        if not hasattr(self, 'plan'):
            try:
                self.plan = Plan(self.root, executable=self.executable)
            except (OSError, ValueError) as error:
                self.page('Setup health check', config_hint(error))
                buttons = [('Retry', self.show_choices),
                           ('Troubleshoot…', lambda: self.troubleshoot('configuration'))]
                if not self.executable:
                    buttons.append(('Uninstall…', self.remove))
                self.actions(buttons + [('Close', self.window.destroy)])
                return
        self.page('1   Choose what to monitor', 'Host and drive monitoring is automatic. Select only services you '
                  'recognize. Existing settings and checks stay in place.')
        ttk = self.ttk
        self.scan_button = ttk.Button(self.body, text='Check this PC', command=self.scan)
        self.scan_button.grid(sticky='w')
        self.status = ttk.Label(self.body, justify='left')
        self.status.grid(sticky='w', pady=(5, 7))
        table = ttk.Frame(self.body)
        table.grid(sticky='ew')
        self.hints = {}
        existing = {label.casefold() for label in self.plan.base.get('services', {})}
        for i, (name, spec) in enumerate(PRESETS.items()):
            keep = name.casefold() in existing
            if name not in self.choices:
                self.choices[name] = self.tk.BooleanVar(self.window, keep)
            option = ttk.Checkbutton(table, text=name, variable=self.choices[name])
            option.grid(row=i, column=0, sticky='w', padx=(0, 25))
            if keep:
                option.state(['disabled'])
                ttk.Label(table, text='Existing settings kept').grid(row=i, column=1, columnspan=2, sticky='w')
            else:
                ttk.Label(table, text=str(spec['port'])).grid(row=i, column=1, sticky='w', padx=(0, 26))
                hint = ttk.Label(table)
                hint.grid(row=i, column=2, sticky='w')
                self.hints[name] = hint
        self.refresh()
        self.note('An open port is a hint. Confirm the app before selecting it. Minecraft, HTTPS and Syncthing '
                  'presets only check TCP reachability.')
        buttons = [('Review changes', self.review), ('Troubleshoot…', self.troubleshoot)]
        if not self.executable:
            startup = ttk.Checkbutton(self.body, text='Prepare a tray app sign-in task for manual import',
                                      variable=self.start)
            startup.grid(sticky='w')
            if setting('CONFIG') is not None or setting('DATA_DIR') is not None:
                startup.state(['disabled'])
                self.note('For custom paths, use the Windows startup guide.')
            buttons.append(('Uninstall…', self.remove))
        self.actions(buttons + [('Cancel', self.window.destroy)])

    def refresh(self):
        if self.results is None:
            text = f'Python {sys.version.split()[0]}  ·  Optional check of Docker, C:, D: and seven local ports'
        else:
            result = self.results
            text = result['python'] + '  ·  ' + result['docker'] + '\n' + '\n'.join(
                f'{key}   {value}' for key, value in result['drives'].items())
            for label, hint in self.hints.items():
                hint.configure(text='Port open' if result['services'][label] else 'No response')
        self.status.configure(text=text)

    def scan(self):
        import queue
        import threading
        if self.scanning:
            return
        self.scanning = True
        self.scan_button.state(['disabled'])
        self.status.configure(text='Checking this PC…')
        ready = queue.SimpleQueue()

        def worker():
            try:
                ready.put(detect())
            except Exception:
                ready.put(None)

        def finish():
            try:
                self.results = ready.get_nowait()
            except queue.Empty:
                self.window.after(80, finish)
                return
            self.scanning = False
            self.scan_button.state(['!disabled'])
            self.refresh()
            if self.results is None:
                self.status.configure(text='Check unavailable. You can still select services manually.')

        threading.Thread(target=worker, daemon=True).start()
        finish()

    def review(self):
        if self.scanning:
            return
        self.selected = [key for key, value in self.choices.items() if value.get()]
        try:
            cfg = self.plan.preview(self.selected)
        except (ValueError, OSError):
            self.dialog.showerror('Review failed', 'Check your configuration and environment, then reopen setup.')
            return
        existing = self.plan.base.get('services', {})
        added = [k for k in cfg.get('services', {}) if k not in existing]
        self.page('2   Review changes', 'New checks are observe-only. Saving does not launch the dashboard.')
        self.note('Add   ·   ' + (', '.join(added) or 'No new services'))
        self.note(f'Keep   ·   {len(existing)} existing checks and all saved settings')
        if any(s.get('policy') in ('approve', 'auto') for s in existing.values()):
            self.note('Recovery is configured. Launching keeps existing permissions, including any automatic actions.')
        self.note('Destination   ·   ' + ('Custom JSON from your environment' if setting('CONFIG') is not None else 'home.json'))
        if self.plan.original is not None and added:
            self.note('A private .bak copy will be saved beside the original file.')
        self.note('Dashboard   ·   127.0.0.1:8000   ·   ' + ('Password required' if cfg.get('privateAccess')
                  else 'Local access has full controls. Use only on a trusted PC.'))
        if self.start.get():
            self.note('Create ServerByte-setup.xml. Startup stays off until you import it into Task Scheduler.')
        self.health = self.ttk.Label(self.body, wraplength=self.window.winfo_fpixels('360p'), justify='left')
        self.health.grid(sticky='w', pady=(0, 9))
        self.refresh_health()
        self.ttk.Button(self.body, text='Recheck setup health', command=self.refresh_health).grid(sticky='w')
        self.actions([('Save settings', self.save), ('Troubleshoot…', self.troubleshoot),
                      ('Back', self.show_choices), ('Cancel', self.window.destroy)])

    def refresh_health(self):
        self.health.configure(text='Setup health check\n' + self.plan.launch_prerequisite_hint() + '\n' +
                              dashboard_port_hint())

    def save(self):
        try:
            self.plan.save(self.selected)
        except (ValueError, OSError):
            self.dialog.showerror('Cannot save', 'Check file permissions and available space. If the configuration '
                                  'changed, reopen setup. No dashboard was launched.')
            return
        self.show_completion()

    def show_completion(self):
        self.page('Setup complete', 'Your settings are saved. Work through this checklist to start monitoring.')
        self.open_dashboard.set(False)
        self.ttk.Checkbutton(self.body, text='Open dashboard in browser when the desktop app starts',
                             variable=self.open_dashboard).grid(sticky='w', pady=(0, 8))
        self.note('1. Stop any previous copy of ServerByte, then choose Open desktop app below.')
        if self.executable:
            self.note('2. Next time, open Start and search for ServerByte, or double-click this installed app:')
            launcher = self.executable
        else:
            self.note('2. Next time, open your extracted ServerByte folder in File Explorer and double-click '
                      'Start-ServerByte.cmd:')
            launcher = self.plan.root / 'Start-ServerByte.cmd'
        self.note(str(launcher))
        self.note('3. After launch, choose Open monitor or paste the local dashboard address into a browser on this PC.')
        address_row = self.ttk.Frame(self.body)
        address_row.grid(sticky='w', pady=(0, 9))
        address = self.ttk.Entry(address_row, width=26)
        address.insert(0, DASHBOARD_URL)
        address.configure(state='readonly')
        address.pack(side='left')
        copy_button = self.ttk.Button(address_row, text='Copy address')
        copy_button.configure(command=lambda: self.copy_address(copy_button))
        copy_button.pack(side='left', padx=(8, 0))
        self.note('4. When minimised to the tray, click the ServerByte snowman beside the clock to restore it. '
                  'Check the hidden icons arrow. If the tray is unavailable, minimise to the taskbar.')
        if self.start.get():
            try:
                self.plan.startup(desktop=True)
            except (OSError, ValueError):
                self.note('Startup export failed. Check for an existing export, pythonw.exe and your Windows account. '
                          'No task was registered.')
            else:
                self.note('To enable sign-in startup, review ServerByte-setup.xml and use Task Scheduler → Import Task. '
                          'See docs/windows-startup.md before importing.')
        buttons = [('Open desktop app', self.launch_desktop), ('Troubleshoot…', self.troubleshoot)]
        if not self.executable:
            buttons.append(('Console', self.launch))
        self.actions(buttons + [('Finish', self.window.destroy)])

    def troubleshoot(self, topic=None):
        TroubleshootingWizard(
            self.window, configuration=self.current_config_hint,
            launcher=lambda: launch_prerequisite_hint(self.root, self.executable),
            port=dashboard_port_hint, installed=bool(self.executable), topic=topic,
        )

    def current_config_hint(self):
        try:
            plan = Plan(self.root, executable=self.executable)
        except (OSError, ValueError) as error:
            return config_hint(error)
        if plan.original is None:
            return 'No default configuration is saved yet. Use Setup to save the checks you want.'
        return 'The saved configuration passed validation.'

    def copy_address(self, button):
        try:
            self.window.clipboard_clear()
            self.window.clipboard_append(DASHBOARD_URL)
        except self.tk.TclError:
            self.dialog.showerror('Could not copy address', 'Select the dashboard address and copy it manually.')
            return
        button.configure(text='Address copied')

    def launch_desktop(self):
        try:
            self.plan.launch_desktop(open_dashboard=self.open_dashboard.get())
        except (ValueError, OSError):
            hint = 'Check the ServerByte installation and your saved settings.' if self.executable else (
                'Check pythonw.exe, desktop.py and your saved settings.')
            self.dialog.showerror('Cannot open desktop app', hint)
            return
        self.window.destroy()

    def launch(self):
        try:
            self.plan.launch()
        except (ValueError, OSError):
            self.dialog.showerror('Cannot start', 'Check Python, server.py and the saved configuration. Reopen setup.')
            return
        self.window.destroy()

    def remove(self):
        if self.dialog.askyesno('Uninstall ServerByte', 'Remove the unchanged wizard sign-in export if present? '
                               'Your configuration, history, backups and services will stay. '
                               'Imported tasks must be removed separately.'):
            try:
                removed = remove_setup(self.root)
            except (ValueError, OSError):
                removed = False
            self.dialog.showinfo('Finish uninstall', ('Export removed.' if removed else 'No verified export removed.') +
                                 '\n\nStop ServerByte. Disable and delete only its imported task, if any. '
                                 'Keep home.json, .data and backups. You may archive the portable folder. '
                                 'See docs/setup.md for details.')
            self.window.destroy()


if __name__ == '__main__':
    import tkinter
    os.chdir(ROOT)
    try:
        app = tkinter.Tk()
    except tkinter.TclError:
        raise SystemExit('ServerByte could not start Tcl/Tk. Check your Python installation and retry Setup.') from None
    app.iconphoto(True, tkinter.PhotoImage(file=str(ROOT / 'public' / 'serverbyte.png')))
    Wizard(app)
    app.mainloop()
