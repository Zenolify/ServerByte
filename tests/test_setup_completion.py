import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from setup_wizard import Wizard


@unittest.skipUnless(sys.platform == 'win32', 'Windows native Tk fixture')
class SetupCompletionTests(unittest.TestCase):
    def test_completion_shows_the_actual_launcher_and_copies_dashboard_address(self):
        import tkinter as tk
        from tkinter import ttk

        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with patch.dict(os.environ, clear=True):
                for executable in (None, root / 'installed' / 'ServerByte.exe'):
                    with self.subTest(executable=executable):
                        window = tk.Tk()
                        window.withdraw()
                        try:
                            wizard = Wizard(window, root, executable=executable)
                            wizard.review()
                            with patch.object(wizard.plan, 'launch_desktop') as launch:
                                wizard.save()
                                launch.assert_not_called()
                            widgets = list(descendants(wizard.body))
                            labels = [widget.cget('text') for widget in widgets if isinstance(widget, ttk.Label)]
                            self.assertIn('Setup complete', labels)
                            self.assertIn(str(executable or root / 'Start-ServerByte.cmd'), labels)
                            self.assertTrue(any('snowman' in label for label in labels))
                            address = next(widget for widget in widgets if isinstance(widget, ttk.Entry))
                            self.assertEqual(address.get(), 'http://127.0.0.1:8000')
                            copy = next(widget for widget in widgets if isinstance(widget, ttk.Button)
                                        and widget.cget('text') == 'Copy address')
                            with patch.object(window, 'clipboard_clear') as clear, \
                                    patch.object(window, 'clipboard_append') as append:
                                copy.invoke()
                            clear.assert_called_once_with()
                            append.assert_called_once_with(address.get())
                            self.assertEqual(copy.cget('text'), 'Address copied')
                        finally:
                            window.destroy()
