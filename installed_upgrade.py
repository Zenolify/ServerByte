"""Local upgrade handoff and first-start health gate. No resident helper."""
from pathlib import Path
import subprocess
from tkinter import messagebox

import accounts
from local_files import regular_stat
import release_check
import upgrade_backup as backup
from windows_updates import Updates, label

TITLE = 'ServerByte Update Centre'


class InstalledUpdates(Updates):
    def __init__(self, root, executable, config, data):
        super().__init__(root, executable)
        self.state_dir = root
        self.config = config
        self.data = data
        self.checking_startup = False

    def dashboard_status(self):
        status = self.status()
        return {key: status[key] for key in ('current', 'latest', 'channel', 'state')}

    def restore_check_status(self):
        return backup.verification_status(self.state_dir)

    def verify_restore(self):
        backup.verify_restore(self.state_dir)

    def handoff(self, action):
        """Called after the desktop, request handlers and database have stopped."""
        kind, selected = action
        current = release_check.installed_version()
        target = release_check.version(selected) if kind == 'manual' else selected
        if kind not in ('manual', 'signed') or current == target or target < (0, 3, 1):
            raise ValueError('Invalid upgrade selection')

        def save():
            backup.prepare(self.state_dir, self.config, self.data, label(current), label(target))

        if kind == 'manual':
            save()
            messagebox.showinfo(TITLE,
                f'Backup saved. Wait for ServerByte to exit. Verify the trusted build and SHA-256 '
                f'for {label(target)}, then open its installer yourself. Keep the old installer. '
                'Start ServerByte as the same Windows user afterwards.')
            return
        self.launch(target, before_launch=save)

    def begin(self):
        """A crash during first startup must never silently accept the new build."""
        root = self.state_dir
        job = backup.pending(root)
        if not job:
            return True
        current = label(release_check.installed_version())
        source, target = job['source'], job['target']
        release_check.version(source)
        release_check.version(target)
        if current not in (source, target):
            raise ValueError('Unexpected installed version')
        phase = backup.phase(root)
        if current == source:
            if phase != 'prepared':
                backup.restore(root, self.config, self.data)
            elif not messagebox.askyesno(TITLE,
                    'The previous version is still installed. Cancel the pending upgrade and '
                    'continue monitoring? If setup is still running, choose No and let it finish.'):
                return False
            backup.complete(root)
            return True
        self.checking_startup = True
        if phase != 'prepared':
            self.recover()
            return False
        backup.begin_check(root, self.config, self.data)
        return True

    def startup_check(self, station):
        # Server already owns the loopback listener and exclusive database.
        # No requests, probes or recovery tasks have run yet.
        if not self.checking_startup:
            return
        if station.db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise ValueError('History health check failed')
        accounts.Accounts.read(self.data)
        for asset in ('index.html', 'app.js', 'serverbyte.png'):
            if not regular_stat(Path(__file__).with_name('public') / asset).st_size:
                raise ValueError('Missing dashboard resource')

    def accept_startup(self):
        if self.checking_startup:
            backup.complete(self.state_dir)
            self.checking_startup = False

    def recover(self):
        job = backup.pending(self.state_dir)
        if not job or not self.checking_startup:
            return
        backup.restore(self.state_dir, self.config, self.data)
        previous = release_check.version(job['source'])
        if previous in self.versions():
            if messagebox.askyesno(TITLE,
                    f'Startup failed or was interrupted. Data restored. Verify and open the '
                    f'cached signed {label(previous)} installer? Windows will request approval.'):
                try:
                    self.launch(previous, recovery=True)
                    return
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass
        messagebox.showwarning(TITLE,
            f'Monitor stopped. Data restored. Manually verify and reinstall {label(previous)} '
            'before restarting ServerByte. No installer was started.')
