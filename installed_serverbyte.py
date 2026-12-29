"""Entry point for the opt-in Windows installer build."""
import argparse
import os
from pathlib import Path
import sys
import tkinter as tk
import webbrowser
from tkinter import messagebox

import desktop
from local_files import checked_directory, outside_public
from settings_env import setting
from setup_wizard import Wizard
import windows_service
from windows_host import BootHost
from windows_updates import Updates


def state_directory(local_appdata):
    base = Path(local_appdata)
    if not base.is_absolute():
        raise ValueError('Expected an absolute LocalAppData path')
    root = outside_public(base / 'ServerByte', directory=True)
    checked_directory(base)
    root.mkdir(exist_ok=True)
    return checked_directory(root)


def defaults(root):
    """Resolve validated private paths while honoring both environment prefixes."""
    config = outside_public(setting('CONFIG', root / 'home.json'))
    data = outside_public(setting('DATA_DIR', root / '.data'), directory=True)
    return config, data


def setup(root, executable):
    window = tk.Tk()
    image = tk.PhotoImage(file=str(desktop.IMAGE))
    window.iconphoto(True, image)
    Wizard(window, root, executable=executable)
    window.mainloop()


def main():
    if sys.platform != 'win32' or not getattr(sys, 'frozen', False):
        raise SystemExit('Use Setup-ServerByte.cmd from a source checkout.')
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--windows-service', action='store_true', help=argparse.SUPPRESS)
    mode.add_argument('--service-dashboard', action='store_true')
    mode.add_argument('--setup', action='store_true')
    parser.add_argument('--tray', action='store_true')
    parser.add_argument('--mini', action='store_true')
    parser.add_argument('--docker-warmup', type=int, default=0)
    options = parser.parse_args()
    if options.windows_service:
        return windows_service.dispatch()
    if options.service_dashboard:
        webbrowser.open(windows_service.DASHBOARD)
        return 0
    try:
        root = state_directory(os.environ.get('LOCALAPPDATA', ''))
        config, data = defaults(root)
    except (OSError, ValueError):
        window = tk.Tk()
        window.withdraw()
        messagebox.showerror('ServerByte setup', 'Check your private configuration and data locations.', parent=window)
        window.destroy()
        return 1
    if options.setup or setting('CONFIG') is None and not config.exists():
        if options.tray and not options.setup:
            return 0  # A first sign-in launch does not open a setup window.
        setup(root, Path(sys.executable))
        return 0
    # Set defaults only after the wizard has written a configuration. Preserve
    # explicit values, including legacy credentials and custom data locations.
    if setting('CONFIG') is None:
        os.environ['SERVERBYTE_CONFIG'] = str(config)
    if setting('DATA_DIR') is None:
        os.environ['SERVERBYTE_DATA_DIR'] = str(data)
    try:
        boot_host = BootHost()
    except (OSError, AttributeError):
        boot_host = None
    desktop.main(start_hidden=options.tray, warmup=options.docker_warmup, mini=options.mini,
                 boot_host=boot_host, updater=Updates(root, Path(sys.executable)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
