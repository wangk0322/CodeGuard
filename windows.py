"""Windows shell features. All callbacks run on Tk's message thread."""
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path
import subprocess
import sys
import winreg

user = c.WinDLL('user32', use_last_error=True)
shell = c.WinDLL('shell32', use_last_error=True)
shell.SetCurrentProcessExplicitAppUserModelID.argtypes = [w.LPCWSTR]
shell.SetCurrentProcessExplicitAppUserModelID.restype = c.c_long
common = c.WinDLL('comctl32', use_last_error=True)
kernel = c.WinDLL('kernel32', use_last_error=True)
LRESULT = c.c_ssize_t
UINT_PTR = c.c_size_t
CALLBACK = c.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM, UINT_PTR, UINT_PTR)
MSG = 0x8000 + 182
# Redirected local profiles must not wake or take over another data directory.
def profile_suffix():
    folder = c.create_unicode_buffer(260)
    if shell.SHGetFolderPathW(None, 0x1c, None, 0, folder):
        return ''
    data = Path(os.getenv('LOCALAPPDATA', folder.value)).resolve()
    if data == Path(folder.value).resolve():
        return ''
    import hashlib
    return '.' + hashlib.sha256(str(data).casefold().encode()).hexdigest()[:16]


PROFILE = profile_suffix()
WAKE = user.RegisterWindowMessageW('CodeGuard.Personal.Show.1' + PROFILE)
EXPLORER = user.RegisterWindowMessageW('TaskbarCreated')
kernel.CreateMutexW.restype = w.HANDLE
kernel.CreateJobObjectW.restype = w.HANDLE
kernel.OpenProcess.restype = w.HANDLE
kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
kernel.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
kernel.CloseHandle.argtypes = [w.HANDLE]
user.LoadIconW.restype = w.HICON
user.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user.SendMessageW.restype = LRESULT
user.GetParent.argtypes = [w.HWND]
user.GetParent.restype = w.HWND
common.DefSubclassProc.restype = LRESULT
common.DefSubclassProc.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
common.SetWindowSubclass.argtypes = [w.HWND, CALLBACK, UINT_PTR, UINT_PTR]
common.RemoveWindowSubclass.argtypes = [w.HWND, CALLBACK, UINT_PTR]


class JobLimits(c.Structure):
    _fields_ = [('process_time', c.c_int64), ('job_time', c.c_int64),
                ('flags', w.DWORD), ('min_ws', UINT_PTR), ('max_ws', UINT_PTR),
                ('active', w.DWORD), ('affinity', UINT_PTR), ('priority', w.DWORD),
                ('scheduling', w.DWORD), ('io', c.c_uint64 * 6), ('memory', UINT_PTR * 4)]


class ProcessJob:
    """A private Windows job also reaps descendants if the CLI wrapper exits first."""
    def __init__(self, pid):
        self.handle = kernel.CreateJobObjectW(None, None)
        if not self.handle:
            return
        limits = JobLimits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        process = kernel.OpenProcess(0x101, False, pid)  # SET_QUOTA | TERMINATE
        try:
            if not (process and kernel.SetInformationJobObject(
                    self.handle, 9, c.byref(limits), c.sizeof(limits))
                    and kernel.AssignProcessToJobObject(self.handle, process)):
                self.close()  # Restricted hosts still have PID-scoped taskkill.
        finally:
            if process:
                kernel.CloseHandle(process)

    def close(self):
        if self.handle:
            kernel.CloseHandle(self.handle)
            self.handle = None


def acquire():
    mutex = kernel.CreateMutexW(None, False, 'Local\\CodeGuardPersonalMonitor' + PROFILE)
    error = c.get_last_error()
    if not mutex:
        if error == 5:
            user.MessageBoxW(None, '无法获取单实例锁。若旧版 CodeGuard 仍在运行，请先点「退出」，'
                                  '再打开新版。若仍有问题，请确认两次启动使用同一用户和权限。', 'CodeGuard', 48)
            return None
        raise c.WinError(error)
    if error == 183:
        if not PROFILE and user.FindWindowW(None, 'CodeGuard  ·  代码变更监控'):
            user.MessageBoxW(None, '旧版 CodeGuard 正在运行。请在旧版窗口点击「退出」，再打开新版。', 'CodeGuard', 64)
        else:
            user.PostMessageW(0xffff, WAKE, 0, 0)
        kernel.CloseHandle(mutex)
        return None
    return mutex


def startup(enabled):
    path = r'Software\Microsoft\Windows\CurrentVersion\Run'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            if getattr(sys, 'frozen', False):
                args = [sys.executable, '--tray']
            else:
                exe = Path(sys.executable).with_name('pythonw.exe')
                args = [str(exe), '-B', str(Path(__file__).with_name('CodeGuard.pyw')), '--tray']
            cmd = subprocess.list2cmdline(args)
            winreg.SetValueEx(key, 'CodeGuardPersonal', 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, 'CodeGuardPersonal')
            except FileNotFoundError:
                pass


class Icon(c.Structure):
    _fields_ = [('cbSize', w.DWORD), ('hWnd', w.HWND), ('uID', w.UINT),
                ('uFlags', w.UINT), ('uCallbackMessage', w.UINT), ('hIcon', w.HICON),
                ('szTip', c.c_wchar * 128), ('dwState', w.DWORD), ('dwStateMask', w.DWORD),
                ('szInfo', c.c_wchar * 256), ('uTimeout', w.UINT),
                ('szInfoTitle', c.c_wchar * 64), ('dwInfoFlags', w.DWORD),
                ('guidItem', c.c_byte * 16), ('hBalloonIcon', w.HICON)]


def clip(value, size):
    return value.encode('utf-16-le')[:2 * size].decode('utf-16-le', 'ignore')


class Tray:
    def __init__(self, root, restore):
        root.update_idletasks()
        hwnd = user.GetParent(root.winfo_id())
        # WM_GETICON returns the small icon owned by Tk for both pythonw and EXE.
        icon = user.SendMessageW(hwnd, 0x7F, 0, 0)
        self.icon = Icon(c.sizeof(Icon), hwnd, 1, 7, MSG, icon or user.LoadIconW(None, 32516),
                         'CodeGuard · 单击打开代码监控')
        self.root, self.restore = root, restore
        self.pending_restore = False
        self.timer = None
        self.callback = CALLBACK(self.handle)
        self.attached = bool(common.SetWindowSubclass(hwnd, self.callback, 1, 0))
        self.available = self.attached and self.add()
        if self.attached:
            self.timer = root.after(80, self.dispatch)

    def add(self):
        self.icon.uFlags = 7
        return bool(shell.Shell_NotifyIconW(0, c.byref(self.icon)))

    def handle(self, hwnd, message, wp, lp, uid, ref):
        # Never re-enter Tcl from a native window procedure, even via after_idle.
        if message == WAKE or (message == MSG and lp in (0x202, 0x205, 0x405)):
            self.pending_restore = True
            return 0
        if message == EXPLORER:
            self.available = self.add()
            if not self.available:
                self.pending_restore = True
        return common.DefSubclassProc(hwnd, message, wp, lp)

    def dispatch(self):
        self.timer = self.root.after(80, self.dispatch)
        if self.pending_restore:
            self.pending_restore = False
            self.restore()

    def notify(self, title, message, warning=True):
        self.icon.uFlags = 16
        self.icon.szInfoTitle = clip(title, 63)
        self.icon.szInfo = clip(message, 245)
        self.icon.dwInfoFlags = 2 if warning else 1
        if not self.available or not shell.Shell_NotifyIconW(1, c.byref(self.icon)):
            self.root.bell()
            self.restore()

    def close(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.available:
            shell.Shell_NotifyIconW(2, c.byref(self.icon))
        if self.attached:
            common.RemoveWindowSubclass(self.icon.hWnd, self.callback, 1)

