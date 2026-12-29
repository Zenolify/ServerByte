"""Interactive Windows dashboard. Only controls the server started here."""
from pathlib import Path
import argparse
from http.client import HTTPException
import os
import queue
import subprocess
import threading
import tkinter as tk
from tkinter import messagebox

import server
import release_check
import tray_health
from windows_tray import Tray
from windows_widget import MiniWidget
from windows_updates import label as version_label

IMAGE = Path(__file__).resolve().parent / 'public' / 'serverbyte.png'
URL = 'http://127.0.0.1:8000/'
BG, CARD, TEXT, MUTED, ACCENT = '#101c30', '#1d304a', '#f2f7ff', '#b6cae1', '#78ebcd'


def readings(pet):
    vitals = pet.current_vitals()
    def percent(key):
        value = vitals.get(key)
        return f'{value:.0f}%' if vitals.get('hostFresh') and value is not None else '—'
    total = len(pet.station.specs)
    checks = f'{pet.station.healthy_count()} / {total}' if total else 'None'
    return percent('cpuPercent'), percent('memoryPercent'), percent('diskPercent'), checks


def monitor(events, warmup=0, boot_host=None):
    try:
        options = {'boot_host': boot_host} if boot_host is not None else {}
        server.main(['--require-config', '--docker-warmup', str(warmup)],
                    ready=lambda http, pet: events.put((http, pet)), **options)
    except (SystemExit, Exception):
        # Never show tracebacks, environment values or configuration details.
        events.put('failed')
    else:
        events.put('stopped')


class Dashboard:
    def __init__(self, root, *, start_hidden=False, warmup=0, boot_host=None, updater=None, mini=False):
        self.root = root
        self.start_hidden = start_hidden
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
        self.updating = False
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
        if self.updater is not None:
            button(tools, 'Installer updates', self.update_options).pack(side='left', padx=6)
        footer = row()
        self.hide_button = button(footer, 'Minimise to tray', self.hide)
        self.hide_button.pack(side='left')
        self.update_button = button(footer, 'Check for updates', self.check_updates)
        self.update_button.pack(side='left', padx=6)
        self.exit_button = button(footer, 'Exit ServerByte', self.exit)
        self.exit_button.pack(side='right')
        self.hint = label(row(), 'Click the tray icon to restore. Right-click for shortcuts. Closing keeps monitoring active.')
        self.hint.pack(anchor='w')
        if not self.tray:
            self.fallback()
        root.protocol('WM_DELETE_WINDOW', self.hide)
        root.bind('<Unmap>', self.minimised)
        threading.Thread(target=monitor, args=(self.events, warmup, boot_host), daemon=True).start()
        if mini:
            self.show_mini()
        if self.updater is not None:
            self.root.after(1500, self.automatic_tick)
        self.tick()
        self.update_values()

    def open(self, page):
        if self.http and not self.stopping:
            try:
                os.startfile(URL + '#' + page)
            except OSError:
                messagebox.showerror('Open in your browser', URL + '#' + page)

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

    def stop(self):
        self.stopping = True
        self.status.configure(text='Stopping…')
        self.set_health('stopping')
        threading.Thread(target=self.http.shutdown, daemon=True).start()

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

    def update_options(self):
        if self.updates_window is not None and self.updates_window.winfo_exists():
            self.updates_window.lift()
            return
        window = self.updates_window = tk.Toplevel(self.root)
        window.title('ServerByte installer updates')
        window.configure(padx=16, pady=14)
        window.resizable(False, False)
        automatic = tk.BooleanVar(window, self.updater.automatic())

        def preference():
            try:
                self.updater.set_automatic(automatic.get())
            except (OSError, ValueError):
                messagebox.showerror(window.title(), 'Could not save the update preference.', parent=window)
                automatic.set(self.updater.automatic())
                return
            if automatic.get():
                self.stage_update()
            self.refresh_updates()

        tk.Checkbutton(window, text='Check and download signed installers automatically',
                       variable=automatic, command=preference).pack(anchor='w')
        tk.Label(window, wraplength=350, justify='left',
                 text='Updates are staged once a day while ServerByte is open. Both installing and rolling back require your approval.').pack(anchor='w', pady=6)
        self.stage_button = tk.Button(window, text='Check and download now', command=self.stage_update)
        self.stage_button.pack(anchor='w')
        self.update_actions = tk.Frame(window)
        self.update_actions.pack(fill='x', pady=(6, 0))
        self.refresh_updates()

    def refresh_updates(self):
        window = self.updates_window
        if window is None or not window.winfo_exists():
            return
        available = self.updater.automatic() and not self.updating
        self.stage_button.configure(state='normal' if available else 'disabled',
                                    text='Checking and verifying…' if self.updating else 'Check and download now')
        for button in self.update_actions.winfo_children():
            button.destroy()
        try:
            update, rollback = self.updater.choices()
        except (OSError, ValueError):
            return
        for action, version in (('Install', update), ('Roll back to', rollback)):
            if version is not None:
                tk.Button(self.update_actions, text=f'{action} {version_label(version)}',
                          state='disabled' if self.updating else 'normal',
                          command=lambda action=action, version=version: self.launch_update(action, version)).pack(anchor='w')

    def automatic_tick(self):
        if self.http and self.updater.due():
            self.stage_update(automatic=True)
        self.root.after(60 * 60 * 1000 if self.http else 1500, self.automatic_tick)

    def stage_update(self, automatic=False):
        if self.updating or self.stopping or not self.updater.automatic():
            return
        self.updating = True
        self.refresh_updates()
        result = queue.SimpleQueue()

        def worker():
            try:
                result.put((True, self.updater.check()))
            except (OSError, ValueError, RecursionError, HTTPException, subprocess.SubprocessError):
                result.put((False, None))

        def finish():
            try:
                success, version = result.get_nowait()
            except queue.Empty:
                self.root.after(250, finish)
                return
            self.updating = False
            self.refresh_updates()
            if self.stopping:
                return
            if automatic:
                if success and version and self.tray:
                    self.tray.balloon('A verified ServerByte installer is ready to review.')
            elif self.updates_window and self.updates_window.winfo_exists():
                text = ('A verified installer is ready.' if version else 'No newer stable release was found.') if success else (
                    'A signed update and rollback installer could not be verified. Check GitHub access and the publisher signature.')
                messagebox.showinfo('ServerByte installer updates', text, parent=self.updates_window)

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(250, finish)

    def launch_update(self, action, version):
        if self.stopping or not self.http or self.updating:
            return
        window = self.updates_window
        approved = messagebox.askyesno(
            'Run ServerByte installer?',
            f'{action} ServerByte {version_label(version)}? This opens the Windows installer and closes this desktop monitor.',
            parent=window)
        if not approved:
            return
        self.updating = True
        self.refresh_updates()
        result = queue.SimpleQueue()

        def worker():
            try:
                self.updater.launch(version)
            except (OSError, ValueError, subprocess.SubprocessError):
                result.put(False)
            else:
                result.put(True)

        def finish():
            try:
                launched = result.get_nowait()
            except queue.Empty:
                self.root.after(250, finish)
                return
            self.updating = False
            self.refresh_updates()
            if launched:
                self.stop()
            else:
                messagebox.showinfo('Installer did not start', 'Windows did not launch the verified installer.',
                                    parent=window if window.winfo_exists() else self.root)

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(250, finish)

    def check_updates(self):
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
                self.http = None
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
            self.status.configure(text='Running   •   ' + URL)
            if self.start_hidden:
                if self.tray:
                    self.hide()
                else:
                    self.show()
            for link in self.links:
                link.configure(state='normal')
        self.root.after(250, self.tick)


def main(*, start_hidden=None, warmup=0, boot_host=None, updater=None, mini=False):
    if start_hidden is None:
        parser = argparse.ArgumentParser()
        parser.add_argument('--tray', action='store_true')
        parser.add_argument('--mini', action='store_true')
        parser.add_argument('--require-config', action='store_true', help='Always enforced in desktop mode')
        parser.add_argument('--docker-warmup', type=int, default=0)
        options = parser.parse_args()
        start_hidden, warmup, mini = options.tray, options.docker_warmup, options.mini
    root = tk.Tk()
    if start_hidden:
        root.withdraw()
    dashboard = Dashboard(root, start_hidden=start_hidden, warmup=warmup,
                          boot_host=boot_host, updater=updater, mini=mini)
    try:
        root.mainloop()
    finally:
        if dashboard.tray:
            dashboard.tray.close()
    if dashboard.failed:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
