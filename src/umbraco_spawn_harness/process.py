"""Cross-platform process, port and filesystem helpers, without `lsof`, `pkill` or `rm -rf`."""
import errno
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
from contextlib import contextmanager

from .console import WINDOWS, SpawnError


def run(cmd, **kw):
    """`subprocess.run` with UTF-8 text I/O whenever output is captured or input is given.

    :param cmd: the argument list (Paths and numbers are converted to strings).
    :param kw: passed through to `subprocess.run`.
    :returns: the `subprocess.CompletedProcess`.
    """
    if kw.get("text") or kw.get("capture_output") or "input" in kw:
        kw.setdefault("text", True)
        kw.setdefault("encoding", "utf-8")
        kw.setdefault("errors", "replace")
    return subprocess.run([str(c) for c in cmd], **kw)


def port_in_use(port):
    """True when something accepts TCP connections on localhost:<port> (IPv4 or IPv6).

    :param port: the TCP port.
    :returns: whether the port is taken.
    """
    for family, addr in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            with socket.socket(family, socket.SOCK_STREAM) as s:
                s.settimeout(0.5)
                if s.connect_ex((addr, int(port))) == 0:
                    return True
        except OSError:
            continue  # e.g. IPv6 disabled
    return False


def port_bindable(port):
    """True when this process could bind localhost:<port> (IPv4, and IPv6 where available).

    Catches what a connect probe misses: a port bound but not yet listening, or one inside a range the OS
    reserves (Windows excludes ranges for Hyper-V/WSL, and binding there fails with "access denied").

    :param port: the TCP port.
    :returns: whether the port can be bound right now.
    """
    for family, addr in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            s = socket.socket(family, socket.SOCK_STREAM)
        except OSError:
            continue  # e.g. IPv6 disabled
        with s:
            try:
                s.bind((addr, int(port)))
            except OSError as e:
                if family == socket.AF_INET6 and e.errno == errno.EADDRNOTAVAIL:
                    continue  # ::1 not configured on this host
                return False
    return True


@contextmanager
def file_lock(path, timeout=60.0):
    """Hold an exclusive OS lock on a file for the duration of a `with` block, across processes.

    The OS drops the lock when its holder exits, so a crashed process never leaves it stuck.

    :param path: the lock file (created if missing; its content is irrelevant).
    :param timeout: seconds to wait for another holder before giving up.
    :raises SpawnError: when the lock is still held after `timeout` seconds.
    """
    os.makedirs(os.path.dirname(os.fspath(path)) or ".", exist_ok=True)
    with open(path, "a+b") as f:
        deadline = time.monotonic() + timeout
        while True:
            try:
                _lock(f)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise SpawnError(f"Timed out waiting for the lock on {path}.") from None
                time.sleep(0.05)
        try:
            yield
        finally:
            _unlock(f)


def _lock(f):
    """Take a non-blocking exclusive lock on the first byte of an open file; OSError when already held."""
    if WINDOWS:
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(f):
    if WINDOWS:
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def pid_alive(pid):
    """True when a process with this id is still running.

    On Windows `os.kill(pid, 0)` would terminate the process, so this asks the OS for its exit code instead.

    :param pid: the process id.
    :returns: whether the process is running.
    """
    if WINDOWS:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        # A child of this process that has exited stays a zombie (and "alive" to kill -0) until it's reaped.
        if os.waitpid(int(pid), os.WNOHANG)[0] == int(pid):
            return False
    except ChildProcessError:
        pass  # not our child: the usual case (started by another command)
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def kill_tree(pid, timeout=10):
    """Stop a process and everything it started, waiting up to `timeout` seconds.

    Windows: `taskkill /T /F`. macOS/Linux: SIGTERM to its process group (sites start in their own session),
    then SIGKILL if it hasn't gone.

    :param pid: the root process id.
    :param timeout: seconds to wait for a graceful exit before forcing it.
    """
    pid = int(pid)
    if not pid_alive(pid):
        return
    if WINDOWS:
        run(["taskkill", "/PID", pid, "/T", "/F"], capture_output=True)
    else:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pid, sig)
            except (ProcessLookupError, PermissionError):
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    return
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline and pid_alive(pid):
                time.sleep(0.2)
            if not pid_alive(pid):
                return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and pid_alive(pid):
        time.sleep(0.2)


def port_owner_pids(port):
    """Process ids listening on a TCP port: a fallback for strays a pid file doesn't know about.

    Windows parses `netstat -ano`; macOS/Linux use `lsof` when it's installed (it's optional).

    :param port: the TCP port.
    :returns: a set of process ids (empty when none, or when it can't tell).
    """
    pids = set()
    if WINDOWS:
        out = run(["netstat", "-ano", "-p", "TCP"], capture_output=True).stdout
        out += run(["netstat", "-ano", "-p", "TCPv6"], capture_output=True).stdout
        for line in out.splitlines():
            cols = line.split()
            if len(cols) >= 5 and cols[3].upper() == "LISTENING" and cols[1].rsplit(":", 1)[-1] == str(port):
                pids.add(int(cols[4]))
    elif shutil.which("lsof"):
        out = run(["lsof", "-nP", f"-tiTCP:{port}", "-sTCP:LISTEN"], capture_output=True).stdout
        pids.update(int(p) for p in out.split() if p.isdigit())
    pids.discard(0)
    return pids


def spawn_detached(cmd, cwd, log, env):
    """Start a long-running process that outlives this script and the terminal that ran it.

    :param cmd: the argument list.
    :param cwd: working directory.
    :param log: path of a log file to append stdout and stderr to.
    :param env: the full environment for the process.
    :returns: the process id.
    """
    kw = {"cwd": str(cwd), "env": env, "stdin": subprocess.DEVNULL, "stderr": subprocess.STDOUT}
    with open(log, "ab") as out:
        if not WINDOWS:
            return subprocess.Popen([str(c) for c in cmd], stdout=out, start_new_session=True, **kw).pid
        # Own process group + hidden console, so Ctrl+C or closing the calling terminal doesn't stop the site.
        # Breaking away from the caller's job object keeps it alive when an agent's shell job is torn down;
        # some jobs forbid breakaway, so fall back to staying in the job.
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        try:
            return subprocess.Popen([str(c) for c in cmd], stdout=out,
                                    creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **kw).pid
        except OSError:
            return subprocess.Popen([str(c) for c in cmd], stdout=out, creationflags=flags, **kw).pid


def remove_tree(path, attempts=10):
    """Delete a directory tree, clearing read-only flags and retrying while Windows releases file locks.

    :param path: the directory to delete.
    :param attempts: how many times to try (0.5 s apart).
    :raises OSError: when it still can't be deleted after the last attempt.
    """
    def clear_readonly(func, p, *_):
        os.chmod(p, stat.S_IWRITE)
        func(p)

    for i in range(attempts):
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(path, onexc=clear_readonly)
            else:
                shutil.rmtree(path, onerror=clear_readonly)
            return
        except FileNotFoundError:
            return
        except OSError:
            if i == attempts - 1:
                raise
            time.sleep(0.5)
