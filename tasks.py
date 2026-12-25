"""Per-operation cancellation, shared with the two fetch workers via copy_context."""
from contextlib import contextmanager
from contextvars import ContextVar
import os
import subprocess
import threading

_current = ContextVar('codeguard_task', default=None)


class Cancelled(Exception):
    pass


def check_cancelled():
    task = _current.get()
    if task and task.stopped.is_set():
        raise Cancelled()


def kill_tree(proc):
    if proc.poll() is not None:
        return
    if os.name == 'nt':
        try:
            subprocess.run(['taskkill.exe', '/PID', str(proc.pid), '/T', '/F'],
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=8)
        except (OSError, subprocess.TimeoutExpired):
            pass
    if proc.poll() is None:
        proc.kill()


class Task:
    def __init__(self):
        self.stopped = threading.Event()
        self._lock = threading.Lock()
        self._procs = {}

    def execute(self, work):
        token = _current.set(self)
        try:
            check_cancelled()
            return work()
        finally:
            _current.reset(token)

    def cancel(self):
        if not self.stopped.is_set():
            self.stopped.set()
            threading.Thread(target=self._terminate, daemon=True).start()

    def _terminate(self):
        with self._lock:
            for proc, job in self._procs.items():
                kill_tree(proc)
                if job:
                    job.close()


@contextmanager
def running(proc, isolate=False):
    task = _current.get()
    job = None
    try:
        if isolate and os.name == 'nt':
            from windows import ProcessJob
            job = ProcessJob(proc.pid)
        if task:
            with task._lock:
                task._procs[proc] = job
                if task.stopped.is_set():
                    kill_tree(proc)
                    if job:
                        job.close()
        yield job
    finally:
        if task:
            with task._lock:
                task._procs.pop(proc, None)
        if proc.poll() is None:
            kill_tree(proc)
        if job:
            job.close()

