"""Interactive Windows dashboard. Only controls the server started here."""
from pathlib import Path
import argparse
import os
import queue
import threading
import tkinter as tk
from tkinter import messagebox

import server
import release_check
import tray_health
from windows_tray import Tray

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


def monitor(events, warmup=0):
    try:
        server.main(['--require-config', '--docker-warmup', str(warmup)], ready=lambda http, pet: events.put((http, pet)))
    except (SystemExit, Exception):
        # Never show tracebacks, environment values or configuration details.
        events.put('failed')
    else:
        events.put('stopped')


class Dashboard:
    def __init__(self, root, *, start_hidden=False, warmup=0):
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
        label(row(), 'Settings opens alert limits, power estimates and companion preferences.').pack(anchor='w')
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
        threading.Thread(target=monitor, args=(self.events, warmup), daemon=True).start()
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
            self.stopping = True
            self.status.configure(text='Stopping…')
            self.set_health('stopping')
            threading.Thread(target=self.http.shutdown, daemon=True).start()

    def check_updates(self):
        if self.checking_updates or self.stopping:
            return
        self.checking_updates = True
        self.update_button.configure(state='disabled', text='Checking…')
        self.root.after(100, self.finish_update_check)

        def worker():
            try:
                self.update_results.put((True, release_check.check()))
            except (OSError, ValueError, RecursionError):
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
                self.status.configure(text=tray_health.MESSAGES[level] + '  •  ' + URL)
            if self.root.state() == 'normal':
                for widget, value in zip(self.values, readings(self.pet)):
                    widget.configure(text=value)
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


def main(*, start_hidden=None, warmup=0):
    if start_hidden is None:
        parser = argparse.ArgumentParser()
        parser.add_argument('--tray', action='store_true')
        parser.add_argument('--require-config', action='store_true', help='Always enforced in desktop mode')
        parser.add_argument('--docker-warmup', type=int, default=0)
        options = parser.parse_args()
        start_hidden, warmup = options.tray, options.docker_warmup
    root = tk.Tk()
    if start_hidden:
        root.withdraw()
    dashboard = Dashboard(root, start_hidden=start_hidden, warmup=warmup)
    try:
        root.mainloop()
    finally:
        if dashboard.tray:
            dashboard.tray.close()
    if dashboard.failed:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
