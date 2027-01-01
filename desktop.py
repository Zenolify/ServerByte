"""Interactive Windows dashboard. Only controls the server started here."""
from pathlib import Path
import argparse
import json
from http.client import HTTPException
import os
import queue
import subprocess
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import server
from desktop_configuration import DesktopConfiguration, ERRORS as CONFIG_ERRORS, UnsavedConfiguration
import release_check
import tray_health
from windows_tray import Tray
from windows_widget import MiniWidget
from windows_updates import check_test_build, label as version_label

IMAGE = Path(__file__).resolve().parent / 'public' / 'serverbyte.png'
URL = 'http://127.0.0.1:8000/'
UPDATE_ERRORS = (OSError, ValueError, RecursionError, HTTPException, subprocess.SubprocessError)
UPDATE_STATUS = {
    'unpublished': 'No release is accessible. For test builds, use the GitHub Actions artifact below.',
    'unchecked': 'Check for release information.',
    'checking': 'Checking release information…',
    'up-to-date': 'This installation is up to date on the selected channel.',
    'available': 'A newer release is available. Review its notes and choose an upgrade option.',
    'staging': 'Downloading and verifying signed installers…',
    'staged': 'A verified installer is ready to review.',
    'error': 'Could not check the release or verify the signed installers. Check your connection and the installer publisher.',
}
BG, CARD, TEXT, MUTED, ACCENT = '#101c30', '#1d304a', '#f2f7ff', '#b6cae1', '#78ebcd'


def readings(pet):
    vitals = pet.current_vitals()
    def percent(key):
        value = vitals.get(key)
        return f'{value:.0f}%' if vitals.get('hostFresh') and value is not None else '—'
    total = len(pet.station.specs)
    checks = f'{pet.station.healthy_count()} / {total}' if total else 'None'
    return percent('cpuPercent'), percent('memoryPercent'), percent('diskPercent'), checks


def monitor(events, warmup=0, boot_host=None, updater=None):
    try:
        options = {'boot_host': boot_host} if boot_host is not None else {}
        if updater is not None:
            options['installed_updater'] = updater
        server.main(['--require-config', '--docker-warmup', str(warmup)],
                    ready=lambda http, pet: events.put((http, pet)), **options)
    except (SystemExit, Exception):
        # Never show tracebacks, environment values or configuration details.
        events.put('failed')
    else:
        events.put('stopped')


class Dashboard:
    open_dashboard = False

    def __init__(self, root, *, start_hidden=False, warmup=0, boot_host=None, updater=None, mini=False,
                 open_dashboard=False):
        self.root = root
        self.start_hidden = start_hidden
        self.open_dashboard = open_dashboard
        root.title('ServerByte  •  Dashboard')
        root.configure(bg=BG, padx=24, pady=20)
        root.resizable(False, False)
        self.http = self.pet = None
        self.stopping = False
        self.failed = False
        self.events = queue.SimpleQueue()
        self.update_results = queue.SimpleQueue()
        self.checking_updates = False
        self.updater = updater
        self.updates_window = None
        self.configuration = None
        self.configuration_window = None
        self.configuration_status = ''
        self.updating = False
        self.update_progress = ''
        self.restore_check_message = ''
        self.pending_handoff = None
        self.handoff = None
        self.mini = None
        self.health = 'starting'
        self.image = tk.PhotoImage(file=str(IMAGE))
        root.iconphoto(True, self.image)
        self.logo = self.image.subsample(4)
        try:
            self.tray = Tray(IMAGE.read_bytes())
        except (OSError, AttributeError):
            self.tray = None

        def row():
            frame = tk.Frame(root, bg=BG)
            frame.pack(fill='x', pady=6)
            return frame

        def label(parent, title, size=10, color=MUTED, bold=False):
            return tk.Label(parent, text=title, bg=parent['bg'], fg=color,
                            font=('Segoe UI', size, 'bold' if bold else 'normal'))

        def button(parent, title, action, primary=False):
            return tk.Button(parent, text=title, command=action, relief='flat', bd=0,
                             bg=ACCENT if primary else CARD, fg=BG if primary else TEXT,
                             font=('Segoe UI', 10, 'bold'), padx=14, pady=9, cursor='hand2')

        head = row()
        tk.Label(head, image=self.logo, bg=BG).pack(side='left', padx=(0, 12))
        label(head, 'ServerByte', 19, TEXT, True).pack(anchor='w')
        self.status = label(head, 'Starting local monitor…', 10, ACCENT)
        self.status.pack(anchor='w')
        stats = row()
        self.values = []
        for title in ('CPU', 'Memory', 'Data disk', 'Checks OK'):
            tile = tk.Frame(stats, bg=CARD, padx=10, pady=12)
            tile.pack(side='left', expand=True, fill='both', padx=3)
            label(tile, title).pack(anchor='w')
            value = label(tile, '—', 16, TEXT, True)
            value.configure(width=8, anchor='w')
            value.pack()
            self.values.append(value)
        actions = row()
        self.links = []
        for title, page in [('Open monitor', 'monitor'), ('Settings', 'settings'), ('Companion', 'pet')]:
            link = button(actions, title, lambda page=page: self.open(page), page == 'monitor')
            link.pack(side='left', expand=True, fill='x', padx=3)
            link.configure(state='disabled')
            self.links.append(link)
        tools = row()
        button(tools, 'Mini widget', self.show_mini).pack(side='left')
        config_button = button(tools, 'Configuration backups', self.configuration_options)
        config_button.pack(side='left', padx=6)
        config_button.configure(state='disabled')
        self.links.append(config_button)
        footer = row()
        self.hide_button = button(footer, 'Minimise to tray', self.hide)
        self.hide_button.pack(side='left')
        self.update_button = button(
            footer, 'Update centre' if self.updater is not None else 'Check for updates', self.check_updates)
        self.update_button.pack(side='left', padx=6)
        self.exit_button = button(footer, 'Exit ServerByte', self.exit)
        self.exit_button.pack(side='right')
        self.hint = label(row(), 'Click the tray icon to restore. Right-click for shortcuts. Closing keeps monitoring active.')
        self.hint.pack(anchor='w')
        if not self.tray:
            self.fallback()
        root.protocol('WM_DELETE_WINDOW', self.hide)
        root.bind('<Unmap>', self.minimised)
        self.monitor_thread = threading.Thread(target=monitor, args=(self.events, warmup, boot_host, updater),
                                               daemon=True)
        self.monitor_thread.start()
        if mini:
            self.show_mini()
        if self.updater is not None:
            self.root.after(1500, self.automatic_tick)
        self.tick()
        self.update_values()
        self.root.after(1500, self.configuration_tick)

    def open(self, page=None):
        if self.http and not self.stopping:
            address = URL + '#' + page if page else URL
            try:
                os.startfile(address)
            except OSError:
                messagebox.showerror('Open in your browser', address)

    def fallback(self):
        self.hide_button.configure(state='disabled')
        self.hint.configure(text='Tray unavailable. Minimise to the taskbar or close to exit.')

    def minimised(self, event):
        if event.widget is self.root and self.tray and self.root.state() == 'iconic':
            self.root.after_idle(self.hide)

    def hide(self):
        if self.stopping:
            return
        if not self.tray:
            self.exit()
        elif self.tray.available():
            self.root.withdraw()
        else:
            self.lost_tray()

    def lost_tray(self):
        self.tray.close()
        self.tray = None
        self.fallback()
        self.show()

    def show(self):
        self.root.deiconify()
        self.root.lift()

    def exit(self):
        if self.stopping or not self.http:
            return
        self.show()
        if messagebox.askyesno('Exit ServerByte?', 'Stop this monitor and its dashboard?'):
            self.stop()

    def stop(self, handoff=None):
        self.pending_handoff = handoff
        self.stopping = True
        self.status.configure(text='Stopping and waiting for the monitor to finish…')
        self.set_health('stopping')
        if self.updater is not None:
            self.refresh_updates()
        http = self.http

        def shutdown():
            try:
                http.shutdown()
            except Exception:
                self.events.put('shutdown error')

        threading.Thread(target=shutdown, daemon=True).start()

    def show_mini(self):
        if self.mini is None or not self.mini.window.winfo_exists():
            self.mini = MiniWidget(self.root, lambda: self.open('monitor'),
                                   background=BG, foreground=TEXT, muted=MUTED)
        self.mini.window.lift()
        self.refresh_mini()

    def refresh_mini(self, values=None):
        if self.mini is None or not self.mini.window.winfo_exists():
            return
        available = self.http is not None and not self.stopping
        self.mini.update(tray_health.MESSAGES[self.health],
                         values if values is not None else readings(self.pet) if available else ('—',) * 4,
                         available)

    def configuration_options(self):
        if self.stopping or not self.configuration:
            return
        if self.configuration_window is not None and self.configuration_window.winfo_exists():
            self.configuration_window.lift()
            return
        window = self.configuration_window = tk.Toplevel(self.root)
        window.title('ServerByte configuration backups')
        window.configure(padx=18, pady=16)
        ttk.Label(window, text='Configuration backups', font=('Segoe UI', 16, 'bold')).pack(anchor='w')
        ttk.Label(window, wraplength=430, text=(
            'Portable exports contain basic monitor settings. Daily backups contain the complete saved '
            'configuration and stay in the private ServerByte data folder.')).pack(anchor='w', pady=(8, 12))
        for title, command in (
                ('Export monitor settings…', self.export_configuration),
                ('Import monitor settings…', self.import_configuration),
                ('Restore monitor settings from a daily backup…', self.restore_configuration)):
            ttk.Button(window, text=title, command=command).pack(anchor='w', pady=(0, 6))
        self.schedule_button = ttk.Button(window, command=self.toggle_configuration_schedule)
        self.schedule_button.pack(anchor='w', pady=(8, 6))
        self.configuration_notice = ttk.Label(window, wraplength=430)
        self.configuration_notice.pack(anchor='w')
        self.refresh_configuration_options()

    def refresh_configuration_options(self):
        window = self.configuration_window
        if window is None or not window.winfo_exists():
            return
        try:
            enabled = self.configuration.enabled()
        except CONFIG_ERRORS:
            self.schedule_button.configure(state='disabled', text='Daily backup schedule unavailable')
        else:
            title = 'Disable daily backups…' if enabled else 'Enable daily backups…'
            self.schedule_button.configure(state='normal', text=title)
        self.configuration_notice.configure(text=self.configuration_status)

    def configuration_tick(self):
        if self.http and not self.stopping:
            try:
                created = self.configuration.tick()
            except UnsavedConfiguration:
                self.configuration_status = 'Daily backup check failed. Save settings in ServerByte Setup first.'
            except CONFIG_ERRORS:
                self.configuration_status = 'Daily backup check failed. Check private storage and saved settings.'
            else:
                if created:
                    self.configuration_status = 'Today’s private daily backup is saved.'
                elif self.configuration_status.startswith('Daily backup check failed'):
                    self.configuration_status = ''
            self.refresh_configuration_options()
        self.root.after(60_000, self.configuration_tick)

    def export_configuration(self):
        if self.stopping:
            return
        window = self.configuration_window
        destination = filedialog.asksaveasfilename(parent=window, title='Export monitor settings to a new file',
                                                   initialfile='serverbyte-monitor-settings.json',
                                                   defaultextension='.json', filetypes=[('JSON files', '*.json')])
        if destination and not self.stopping:
            try:
                self.configuration.export(destination)
            except UnsavedConfiguration:
                messagebox.showerror('Export unavailable', 'Save settings in ServerByte Setup first.', parent=window)
            except CONFIG_ERRORS:
                messagebox.showerror('Export unavailable', 'Choose a new JSON file in a private local folder.',
                                     parent=window)
            else:
                messagebox.showinfo('Settings exported', 'The portable monitor settings were saved.', parent=window)

    def import_configuration(self):
        if self.stopping:
            return
        source = filedialog.askopenfilename(parent=self.configuration_window, title='Import portable monitor settings',
                                            filetypes=[('JSON files', '*.json')])
        if source:
            self.review_configuration(source)

    def restore_configuration(self):
        if self.stopping:
            return
        window = self.configuration_window
        try:
            snapshots = self.configuration.snapshots()
        except CONFIG_ERRORS:
            messagebox.showerror('Restore unavailable', 'The private backup folder could not be read.', parent=window)
            return
        if not snapshots:
            messagebox.showinfo('Daily backups', 'There are no saved daily backups.', parent=window)
            return
        dates = '\n'.join(f'{index}. {path.name[6:16]} (UTC)' for index, path in enumerate(snapshots, 1))
        choice = simpledialog.askinteger('Restore monitor settings', f'Choose a daily backup by number.\n\n{dates}',
                                         minvalue=1, maxvalue=len(snapshots), parent=window)
        if choice is not None:
            self.review_configuration(snapshots[choice - 1], scheduled=True)

    def review_configuration(self, source, *, scheduled=False):
        if self.stopping:
            return
        window = self.configuration_window
        try:
            review = self.configuration.review(source, scheduled=scheduled)
        except UnsavedConfiguration:
            messagebox.showerror('Settings rejected', 'Save settings in ServerByte Setup first.', parent=window)
            return
        except CONFIG_ERRORS:
            messagebox.showerror('Settings rejected', 'Choose a valid ServerByte configuration file.', parent=window)
            return
        original, proposed, services, peers = review
        current_days = json.loads(original).get('retentionDays', 30)
        new_days = json.loads(proposed).get('retentionDays', 30)
        retention = f'History retention: {current_days} → {new_days} days. '
        if new_days < current_days:
            retention += 'Older history may be permanently deleted. The settings backup does not include history. '
        if not messagebox.askyesno(
                'Apply monitor settings?',
                f'Replace the saved monitor settings with {services} service checks and {peers} peers? '
                'New and changed checks will be observe-only and omit local-only options. New or changed '
                'Immich, Jellyfin, Nextcloud, Syncthing and Caddy checks will use TCP. '
                f'{retention}ServerByte saves a private copy of the current settings first. '
                'Reopen ServerByte to apply the changes.', parent=window, default='no'):
            return
        if self.stopping:
            return
        try:
            self.configuration.apply(review)
        except CONFIG_ERRORS:
            messagebox.showerror('Settings could not be applied',
                                 'Check private storage and review the file again if saved settings changed.',
                                 parent=window)
        else:
            messagebox.showinfo('Settings saved', 'Exit and reopen ServerByte to apply the changes.', parent=window)

    def toggle_configuration_schedule(self):
        if self.stopping:
            return
        window = self.configuration_window
        try:
            enable = not self.configuration.enabled()
            prompt = ('Save up to seven complete configuration copies in ServerByte’s private data folder '
                      'while this desktop app runs?' if enable else
                      'Stop creating daily configuration backups? Existing copies will stay in private storage.')
            if self.stopping or not messagebox.askyesno('Change daily backups?', prompt, parent=window):
                return
            if self.stopping:
                return
            self.configuration.set_enabled(enable)
        except UnsavedConfiguration:
            messagebox.showerror('Backup schedule unavailable', 'Save settings in ServerByte Setup first.', parent=window)
        except CONFIG_ERRORS:
            messagebox.showerror('Backup schedule unavailable', 'Check the private data folder.', parent=window)
        else:
            self.configuration_status = ('Daily configuration backups are enabled.' if enable else
                                         'Daily configuration backups are disabled.')
            self.refresh_configuration_options()

    def update_options(self):
        if self.stopping:
            return
        if self.updates_window is not None and self.updates_window.winfo_exists():
            self.updates_window.lift()
            return
        window = self.updates_window = tk.Toplevel(self.root)
        window.title('ServerByte update centre')
        window.configure(padx=18, pady=16)
        window.minsize(530, 610)
        ttk.Label(window, text='Update centre', font=('Segoe UI', 16, 'bold')).pack(anchor='w')
        self.update_versions = ttk.Label(window)
        self.update_versions.pack(anchor='w', pady=(4, 12))

        settings = ttk.Frame(window)
        settings.pack(fill='x')
        ttk.Label(settings, text='Release channel').pack(side='left', padx=(0, 8))
        channel = tk.StringVar(window, self.updater.channel())
        self.update_channel = ttk.Combobox(settings, textvariable=channel, values=('stable', 'beta'),
                                          state='readonly', width=12)
        self.update_channel.pack(side='left')
        self.update_channel.bind('<<ComboboxSelected>>', lambda _event: set_channel())

        def set_channel():
            try:
                self.updater.set_channel(channel.get())
            except (OSError, ValueError):
                channel.set(self.updater.channel())
                messagebox.showerror(window.title(), 'Could not save the release channel.', parent=window)
            self.update_progress = ''
            self.refresh_updates()

        automatic = tk.BooleanVar(window, self.updater.automatic())

        def set_automatic():
            try:
                self.updater.set_automatic(automatic.get())
            except (OSError, ValueError):
                automatic.set(self.updater.automatic())
                messagebox.showerror(window.title(), 'Could not save the staging preference.', parent=window)
            self.refresh_updates()

        self.automatic_check = ttk.Checkbutton(window, text='Automatically download and verify signed installers',
                                               variable=automatic, command=set_automatic)
        self.automatic_check.pack(anchor='w', pady=(8, 2))
        ttk.Label(window, text='With this enabled, ServerByte can stage signed installers on demand and once a day while it runs.',
                  wraplength=500).pack(anchor='w')
        self.stage_button = ttk.Button(window, text='Check for updates', command=self.stage_update)
        self.stage_button.pack(anchor='w', pady=(8, 4))
        self.update_status = ttk.Label(window, wraplength=500)
        self.update_status.pack(anchor='w', pady=(4, 0))
        self.progress_bar = ttk.Progressbar(window, mode='indeterminate')
        self.progress_bar.pack(fill='x', pady=(4, 10))

        ttk.Label(window, text='Release notes').pack(anchor='w')
        notes = ttk.Frame(window)
        notes.pack(fill='both', expand=True, pady=(2, 8))
        scrollbar = ttk.Scrollbar(notes)
        scrollbar.pack(side='right', fill='y')
        self.release_notes = tk.Text(notes, width=65, height=8, wrap='word', state='disabled',
                                     yscrollcommand=scrollbar.set, font=('Segoe UI', 10))
        self.release_notes.pack(side='left', fill='both', expand=True)
        scrollbar.configure(command=self.release_notes.yview)
        self.update_actions = ttk.Frame(window)
        self.update_actions.pack(fill='x', pady=(4, 6))
        ttk.Separator(window).pack(fill='x', pady=4)

        ttk.Label(window, wraplength=500, justify='left',
                  text='For unsigned test builds, select the extracted installer and paste the SHA-256 from the Actions run summary. '
                       'Open the installer yourself after backup. Windows will '
                       'ask for elevation. Keep the backup private.').pack(anchor='w', pady=(4, 6))
        manual = ttk.Frame(window)
        manual.pack(fill='x')
        self.manual_button = ttk.Button(manual, text='Verify test build and back up',
                                        command=self.manual_upgrade)
        self.manual_button.pack(side='left', padx=(0, 8))
        ttk.Button(manual, text='Open GitHub Actions', command=self.open_builds).pack(side='left')
        ttk.Separator(window).pack(fill='x', pady=(10, 4))
        self.restore_check_button = ttk.Button(window, text='Test backup restore', command=self.test_backup_restore)
        self.restore_check_button.pack(anchor='w')
        self.restore_check_label = ttk.Label(window, wraplength=500, justify='left')
        self.restore_check_label.pack(anchor='w', pady=(4, 0))
        ttk.Label(window, wraplength=500, justify='left',
                  text='Checks saved file checksums and SQLite integrity on private temporary copies.').pack(anchor='w')
        self.refresh_updates()

    def open_builds(self):
        url = 'https://github.com/Zenolify/ServerByte/actions/workflows/windows-installer.yml'
        try:
            os.startfile(url)
        except OSError:
            messagebox.showerror('Open GitHub Actions', url, parent=self.updates_window)

    def refresh_updates(self):
        window = self.updates_window
        if window is None or not window.winfo_exists():
            return
        status = self.updater.status()
        current, latest = status['current'] or 'Unknown', status['latest'] or 'Unchecked'
        self.update_versions.configure(text=f'Installed version  {current}    •    Latest release  {latest}')
        status_text = ('Stopping and waiting for the monitor to finish…' if self.stopping else
                       self.update_progress or UPDATE_STATUS.get(status['state'], UPDATE_STATUS['unchecked']))
        self.update_status.configure(text=status_text)
        busy = self.updating or self.stopping
        self.update_channel.configure(state='disabled' if busy else 'readonly')
        self.automatic_check.configure(state='disabled' if busy else 'normal')
        self.stage_button.configure(state='disabled' if busy else 'normal',
                                    text='Check and stage signed installers' if self.updater.automatic()
                                    else 'Check for updates')
        can_exit = not busy and self.http is not None
        self.manual_button.configure(state='normal' if can_exit else 'disabled')
        self.refresh_restore_check(can_exit)
        notes = status['notes'] or 'Release notes are unavailable.'
        if self.release_notes.get('1.0', 'end-1c') != notes:
            self.release_notes.configure(state='normal')
            self.release_notes.delete('1.0', 'end')
            self.release_notes.insert('1.0', notes)
            self.release_notes.configure(state='disabled')
        for button in self.update_actions.winfo_children():
            button.destroy()
        try:
            update, rollback = self.updater.choices()
        except (OSError, ValueError):
            return
        for action, version in (('Install', update), ('Roll back to', rollback)):
            if version is not None and version >= (0, 3, 1):
                ttk.Button(self.update_actions, text=f'{action} {version_label(version)}',
                           state='normal' if can_exit else 'disabled',
                           command=lambda action=action, version=version: self.launch_update(action, version)
                           ).pack(side='left', padx=(0, 8))

    def refresh_restore_check(self, ready):
        try:
            status = self.updater.restore_check_status()
        except UPDATE_ERRORS:
            status = {'available': False, 'verified_at': None, 'current': False}
        self.restore_check_button.configure(state='normal' if ready and status['available'] else 'disabled')
        lines = []
        if self.restore_check_message:
            lines.append(self.restore_check_message)
        if status['verified_at']:
            verified = status['verified_at'].astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')
            lines.append(f'Last successful restore check: {verified}.')
            if not status['current']:
                lines.append('That check is stale. The current snapshot has not been verified.')
        elif not self.restore_check_message:
            lines.append('No successful restore check recorded.')
        if not status['available']:
            lines.append('No usable upgrade snapshot is available.')
        self.restore_check_label.configure(text=' '.join(lines))

    def test_backup_restore(self):
        if self.updating or self.stopping or self.http is None:
            return
        self.updating = True
        self.restore_check_message = 'Testing private temporary copies of the upgrade backup...'
        self.refresh_updates()
        result = queue.SimpleQueue()

        def worker():
            try:
                self.updater.verify_restore()
            except UPDATE_ERRORS:
                result.put('Restore check failed. The upgrade backup could not be verified.')
            else:
                result.put('Temporary restore passed file checksum and SQLite integrity checks for files present.')

        def finish():
            try:
                self.restore_check_message = result.get_nowait()
            except queue.Empty:
                self.root.after(150, finish)
                return
            self.updating = False
            self.refresh_updates()

        threading.Thread(target=worker).start()
        self.root.after(150, finish)

    def automatic_tick(self):
        if self.http and self.updater.automatic() and self.updater.due():
            self.stage_update(automatic=True)
        self.root.after(60 * 60 * 1000 if self.http else 1500, self.automatic_tick)

    def stage_update(self, automatic=False):
        if self.updating or self.stopping:
            return
        self.updating = True
        self.update_progress = UPDATE_STATUS['checking']
        self.refresh_updates()
        result = queue.SimpleQueue()

        def progress(status):
            result.put(('progress', status))

        def worker():
            try:
                version = self.updater.check(progress=progress, manual=not automatic)
            except UPDATE_ERRORS:
                result.put(('failed', None))
            else:
                result.put(('finished', version))

        def finish():
            try:
                while True:
                    state, payload = result.get_nowait()
                    if state != 'progress':
                        break
                    self.update_progress = payload
            except queue.Empty:
                if self.updates_window is not None and self.updates_window.winfo_exists():
                    self.update_status.configure(text=self.update_progress)
                    self.progress_bar.step(8)
                self.root.after(150, finish)
                return
            self.updating = False
            self.update_progress = UPDATE_STATUS['error'] if state == 'failed' else ''
            self.refresh_updates()
            if self.updates_window is not None and self.updates_window.winfo_exists():
                self.progress_bar.configure(value=0)
            if not self.stopping and automatic and state == 'finished' and payload and self.tray:
                self.tray.balloon('A verified ServerByte installer is ready to review.')

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(150, finish)

    def launch_update(self, action, version):
        if self.stopping or not self.http or self.updating:
            return
        approved = messagebox.askyesno(
            'Run verified ServerByte installer?',
            f'{action} ServerByte {version_label(version)}? ServerByte will stop the monitor and back up your private '
            'configuration and data before opening the verified Windows installer. If the post-install health check '
            'fails, you can separately approve opening the verified previous installer.',
            parent=self.updates_window)
        if approved and not self.stopping and self.http and not self.updating:
            self.stop(('signed', version))

    def manual_upgrade(self):
        if self.stopping or not self.http or self.updating:
            return
        window = self.updates_window
        chosen = filedialog.askopenfilename(parent=window, title='Select the extracted test installer',
                                             filetypes=[('ServerByte installer', 'ServerByte-*-Windows.exe')])
        if not chosen:
            return
        expected = simpledialog.askstring('Verify test build',
            'Paste the installer SHA-256 from the trusted GitHub Actions run summary.', parent=window)
        if expected is None:
            return
        try:
            target = check_test_build(Path(chosen), expected.strip(), self.updater.status()['current'])
        except (ValueError, OSError):
            messagebox.showerror('Build check failed',
                'Check the original filename, SHA-256 and version. Select a different build from 0.3.1 onwards.',
                parent=window)
            return
        approved = messagebox.askyesno(
            'Back up and exit for manual upgrade?',
            f'The checksum matches. Publisher identity is unverified. Back up and stop for {target}? '
            'Wait for the backup confirmation, then open the same file yourself if you trust its source. '
            'Windows will ask for elevation. Keep the backup private because it may contain credentials.',
            parent=window)
        if approved and not self.stopping and self.http and not self.updating:
            self.stop(('manual', target))

    def check_updates(self):
        if self.updater is not None:
            self.show()
            self.update_options()
            return
        if self.checking_updates or self.stopping:
            return
        self.checking_updates = True
        self.update_button.configure(state='disabled', text='Checking…')
        self.root.after(100, self.finish_update_check)

        def worker():
            try:
                self.update_results.put((True, release_check.check()))
            except (OSError, ValueError, RecursionError, HTTPException):
                self.update_results.put((False, None))

        threading.Thread(target=worker, daemon=True).start()

    def finish_update_check(self):
        try:
            success, latest = self.update_results.get_nowait()
        except queue.Empty:
            self.root.after(150, self.finish_update_check)
            return
        self.checking_updates = False
        self.update_button.configure(state='normal', text='Check for updates')
        if self.stopping:
            return
        self.show()
        title = 'Check for updates'
        if not success:
            messagebox.showinfo(title, 'Could not verify the latest stable GitHub release.', parent=self.root)
        elif not latest:
            messagebox.showinfo(title, 'No newer stable release was found.', parent=self.root)
        elif messagebox.askyesno(title, f'ServerByte {latest} is available. Open the release page?',
                                  parent=self.root):
            try:
                os.startfile(release_check.RELEASE_PAGE)
            except OSError:
                messagebox.showerror(title, release_check.RELEASE_PAGE, parent=self.root)

    def set_health(self, level):
        if self.health == level:
            return
        message = tray_health.notification(self.health, level)
        self.health = level
        if self.tray:
            if not self.tray.set_health(level):
                self.lost_tray()
            elif message:
                self.tray.balloon(message, warning=level in tray_health.WARNINGS)

    def update_values(self):
        if self.http and not self.stopping:
            level = tray_health.status(self.pet)
            if level != self.health:
                self.set_health(level)
            source = 'Boot monitor + desktop' if getattr(self.pet, 'using_boot_host', False) else 'Desktop monitor'
            self.status.configure(text=f'{tray_health.MESSAGES[level]}  •  {source}')
            showing = self.root.state() == 'normal'
            values = readings(self.pet) if showing else None
            if showing:
                for widget, value in zip(self.values, values):
                    widget.configure(text=value)
            self.refresh_mini(values)
        self.root.after(3000, self.update_values)

    def tick(self):
        if self.tray:
            action, self.tray.action = self.tray.action, None
            if action == 'menu':
                action = self.tray.menu()
            if action in ('monitor', 'settings'):
                self.open(action)
            elif action == 'updates':
                self.check_updates()
            elif action == 'exit':
                self.exit()
            elif action == 'show':
                self.show()
            elif action == 'recreate' and not self.tray.available():
                self.lost_tray()
        try:
            event = self.events.get_nowait()
        except queue.Empty:
            pass
        else:
            if isinstance(event, str):
                if event == 'shutdown error':
                    self.pending_handoff = None
                    self.stopping = False
                    if self.updater is not None:
                        self.refresh_updates()
                    messagebox.showerror('Could not stop ServerByte', 'ServerByte could not stop safely.', parent=self.root)
                    self.root.after(250, self.tick)
                    return
                self.http = None
                if self.stopping:
                    if event == 'stopped':
                        self.handoff = self.pending_handoff
                    elif self.pending_handoff:
                        self.failed = True
                        messagebox.showerror('Could not stop ServerByte',
                                             'Shutdown did not finish safely. The upgrade could not proceed.',
                                             parent=self.root)
                if not self.stopping:
                    self.failed = True
                    self.show()
                    messagebox.showerror('ServerByte unavailable',
                        'Check whether ServerByte is already running on port 8000 or as a scheduled task. '
                        'If it is, leave it running or stop it before switching to desktop mode. '
                        'Run Setup-ServerByte.cmd to create or check home.json.')
                self.root.destroy()
                return
            self.http, self.pet = event
            self.configuration = DesktopConfiguration(self.http.admin_tools, self.pet.data_dir)
            self.status.configure(text='Running   •   ' + URL)
            if self.start_hidden:
                if self.tray:
                    self.hide()
                else:
                    self.show()
            for link in self.links:
                link.configure(state='normal')
            if getattr(self, 'updater', None) is not None:
                self.refresh_updates()
        if self.open_dashboard and self.http and not self.stopping:
            if self.updater is None or not self.updater.checking_startup:
                self.open_dashboard = False
                self.open()
        self.root.after(250, self.tick)


def main(*, start_hidden=None, warmup=0, boot_host=None, updater=None, mini=False, open_dashboard=False):
    if start_hidden is None:
        parser = argparse.ArgumentParser()
        parser.add_argument('--tray', action='store_true')
        parser.add_argument('--mini', action='store_true')
        parser.add_argument('--open-dashboard', action='store_true')
        parser.add_argument('--require-config', action='store_true', help='Always enforced in desktop mode')
        parser.add_argument('--docker-warmup', type=int, default=0)
        options = parser.parse_args()
        start_hidden, warmup, mini = options.tray, options.docker_warmup, options.mini
        open_dashboard = options.open_dashboard
    root = tk.Tk()
    if start_hidden:
        root.withdraw()
    dashboard = Dashboard(root, start_hidden=start_hidden, warmup=warmup,
                          boot_host=boot_host, updater=updater, mini=mini, open_dashboard=open_dashboard)
    try:
        root.mainloop()
    finally:
        if dashboard.tray:
            dashboard.tray.close()
    if dashboard.failed:
        raise SystemExit(1)
    if dashboard.handoff is not None:
        dashboard.monitor_thread.join()
    return dashboard.handoff


if __name__ == '__main__':
    main()
