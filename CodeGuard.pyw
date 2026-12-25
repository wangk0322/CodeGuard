import sys
sys.dont_write_bytecode = True

import ctypes
from pathlib import Path
import traceback

if __name__ == '__main__':
    try:
        ctypes.windll.user32.SetProcessDPIAware()
        import windows
        mutex = windows.acquire()
        if mutex:
            # Give source launches their own taskbar group instead of pythonw.exe's.
            windows.shell.SetCurrentProcessExplicitAppUserModelID('CodeGuard.Personal.Monitor')
            import tkinter as tk
            from tkinter import messagebox
            if getattr(sys, 'frozen', False):
                # Do not pass the bundled Tcl/Python DLL directory to Git or the AI CLIs.
                ctypes.windll.kernel32.SetDllDirectoryW(None)
            from storage import DATA, prepare_data
            try:
                prepare_data()
            except (OSError, ValueError) as exc:
                ctypes.windll.user32.MessageBoxW(
                    None, f'无法准备数据目录\n{DATA}\n\n{exc}\n\n'
                    '请确认程序目录可写、磁盘空间充足，并退出旧版后重试。旧版数据已保留。',
                    'CodeGuard · 数据目录不可用', 16)
                sys.exit(1)
            from desktop import App
            root = tk.Tk()
            icon = Path(__file__).with_name('CodeGuard.ico')
            if icon.is_file():
                # Default for child windows, explicit for the taskbar and tray's WM_GETICON.
                root.iconbitmap(default=str(icon))
                root.iconbitmap(str(icon))
            root.report_callback_exception = lambda kind, err, trace: messagebox.showerror(
                'CodeGuard', ''.join(traceback.format_exception(kind, err, trace))[-1000:])
            app = App(root)
            root.mainloop()
    except Exception:
        ctypes.windll.user32.MessageBoxW(None, traceback.format_exc()[-1200:], 'CodeGuard', 16)

