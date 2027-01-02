"""Local setup troubleshooting and manual recovery guidance."""

TOPICS = {
    'configuration': 'Setup rejects my settings',
    'dashboard': 'The desktop app or dashboard will not open',
    'restore': 'I need to restore a previous configuration',
    'services': 'A service or Docker appears unavailable',
}


class TroubleshootingWizard:
    def __init__(self, parent, *, configuration, launcher, port, installed, topic=None):
        import tkinter as tk
        from tkinter import ttk

        self.ttk = ttk
        self.configuration = configuration
        self.launcher = launcher
        self.port = port
        self.installed = installed
        self.window = tk.Toplevel(parent)
        self.window.title('ServerByte troubleshooting')
        self.window.transient(parent)
        self.window.bind('<Escape>', lambda event: self.window.destroy())
        self.body = ttk.Frame(self.window, padding=(22, 16))
        self.body.pack(fill='both', expand=True)
        self.wrap = self.window.winfo_fpixels('360p')
        if topic:
            self.guide(topic)
        else:
            self.choose()
        self.window.grab_set()

    def page(self, title):
        for widget in self.body.winfo_children():
            widget.destroy()
        self.ttk.Label(self.body, text=title, font=('Segoe UI', 16, 'bold'),
                       wraplength=self.wrap).pack(anchor='w', pady=(0, 10))

    def note(self, message):
        self.ttk.Label(self.body, text=message, wraplength=self.wrap,
                       justify='left').pack(anchor='w', pady=(0, 8))

    def choose(self):
        self.page('Troubleshooting and recovery')
        self.note('Choose what you are trying to fix.')
        for topic, label in TOPICS.items():
            button = self.ttk.Button(self.body, text=label, command=lambda key=topic: self.guide(key))
            button.pack(fill='x', pady=(0, 5))
            if topic == 'configuration':
                button.focus_set()
        self.ttk.Button(self.body, text='Close', command=self.window.destroy).pack(anchor='w', pady=(8, 0))

    def guide(self, topic):
        self.page(TOPICS[topic])
        check = None
        if topic == 'configuration':
            check = self.configuration
            steps = (
                'Open your private configuration in a local editor and follow the validation message below. '
                'If the problem involves custom paths or credentials, check the environment for the Windows account running ServerByte.',
                'Save your edits, then recheck. If you changed environment variables or edited an already loaded '
                'configuration, close and reopen Setup. On the setup health screen, choose Retry.',
            )
        elif topic == 'dashboard':
            check = self.dashboard_health
            launch = ('Use ServerByte from the Windows Start menu.' if self.installed else
                      'If desktop launch still fails, use Console after saving or open Console-ServerByte.cmd from the extracted folder.')
            steps = (
                'Look for the ServerByte snowman in the notification area, including hidden icons. '
                'If it is running, open its monitor at http://127.0.0.1:8000 on this PC.',
                'If you need to apply new settings, close the verified ServerByte instance before launching again. '
                'If port 8000 stays unavailable, ask your administrator to identify what is using or reserving it.',
                launch,
            )
        elif topic == 'restore':
            check = self.configuration
            steps = (
                'Close the monitor and any other setup windows before restoring. In a private local folder, make a copy '
                'of your current JSON and keep it so you can undo the restore.',
                'Locate a known-good copy of your configuration. Setup saves .serverbyte-*.bak files next to it when '
                'updating existing settings. Copy the correct backup to the active JSON filename manually. '
                'Use the custom filename if SERVERBYTE_CONFIG is set.',
                'Recheck the restored JSON below, then reopen Setup. Review service and recovery settings before '
                'restarting the monitor. Keep the old and new copies private.',
            )
        else:
            steps = (
                'On the server, confirm the service is running and check its configured protocol and port. '
                'After signing in, give Docker Desktop and its containers time to start.',
                'If a check depends on Docker, confirm the account running ServerByte can access the local engine. '
                'If the dashboard opens, use its Diagnostics view to review recent checks and incidents.',
                'Keep recovery on Observe while investigating. Review the requirements in docs/monitoring.md '
                'before changing a recovery policy.',
            )
        for number, instruction in enumerate(steps, 1):
            self.note(f'{number}. {instruction}')
        if check:
            status = self.ttk.Label(self.body, wraplength=self.wrap, justify='left')
            status.pack(anchor='w', pady=(0, 8))

            def refresh():
                status.configure(text=check())

            if topic == 'dashboard':
                status.configure(text='Choose Recheck to test the launch files and loopback port.')
            else:
                refresh()
        buttons = self.ttk.Frame(self.body)
        buttons.pack(fill='x', pady=(5, 0))
        back = self.ttk.Button(buttons, text='Back', command=self.choose)
        back.pack(side='left', padx=(0, 8))
        if check:
            recheck = self.ttk.Button(buttons, text='Recheck', command=refresh)
            recheck.pack(side='left', padx=(0, 8))
            recheck.focus_set()
        else:
            back.focus_set()
        self.ttk.Button(buttons, text='Close', command=self.window.destroy).pack(side='left')

    def dashboard_health(self):
        return '\n'.join((self.configuration(), self.launcher(), self.port()))
