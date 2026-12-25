import sys
sys.dont_write_bytecode = True

import ctypes
import traceback

if __name__ == '__main__':
    try:
        ctypes.windll.user32.SetProcessDPIAware()
        import windows
        mutex = windows.acquire()
        if mutex:
            import tkinter as tk
            from tkinter import messagebox
            from desktop import App
            if getattr(sys, 'frozen', False):
                # Do not pass the bundled Tcl/Python DLL directory to Git or the AI CLIs.
                ctypes.windll.kernel32.SetDllDirectoryW(None)
            root = tk.Tk()
            if getattr(sys, 'frozen', False):
                from pathlib import Path
                icon = Path(__file__).with_name('CodeGuard.ico')
                if icon.is_file():
                    root.iconbitmap(default=str(icon))
            root.report_callback_exception = lambda kind, err, trace: messagebox.showerror(
                'CodeGuard', ''.join(traceback.format_exception(kind, err, trace))[-1000:])
            app = App(root)
            root.mainloop()
    except Exception:
        ctypes.windll.user32.MessageBoxW(None, traceback.format_exc()[-1200:], 'CodeGuard', 16)

