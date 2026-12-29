"""Small Windows tool window showing readings from the existing desktop monitor."""
import tkinter as tk


class MiniWidget:
    def __init__(self, root, open_monitor, *, background, foreground, muted):
        self.window = tk.Toplevel(root)
        self.window.title('ServerByte')
        self.window.configure(bg=background, padx=14, pady=8)
        self.window.resizable(False, False)
        self.window.attributes('-topmost', True)
        if self.window.tk.call('tk', 'windowingsystem') == 'win32':
            self.window.attributes('-toolwindow', True)
        self.window.bind('<Escape>', lambda _event: self.window.destroy())
        self.status = tk.Label(self.window, bg=background, fg=muted, anchor='w', font=('Segoe UI', 9))
        self.status.pack(fill='x')
        values = tk.Frame(self.window, bg=background)
        values.pack(fill='x', pady=6)
        self.values = []
        for name in ('CPU', 'Memory', 'Disk', 'Checks'):
            column = tk.Frame(values, bg=background)
            column.pack(side='left', padx=(0, 8))
            tk.Label(column, text=name, bg=background, fg=muted, font=('Segoe UI', 9)).pack(anchor='w')
            label = tk.Label(column, text='—', width=6, bg=background, fg=foreground,
                             anchor='w', font=('Segoe UI', 13, 'bold'))
            label.pack()
            self.values.append(label)
        self.open_button = tk.Button(self.window, text='Open monitor', command=open_monitor)
        self.open_button.pack(anchor='w')

    def update(self, status, values, active):
        self.status.configure(text=status)
        self.open_button.configure(state='normal' if active else 'disabled')
        for field, value in zip(self.values, values):
            field.configure(text=value)
