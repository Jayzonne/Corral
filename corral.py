"""Corral: one switch per project, for Windows.

Each project gets its own Windows Job Object. Every program started from Corral,
and everything those programs start in turn, belongs to that job. That is what
makes it possible to measure a whole project and shut it down in one go.

The server only listens on 127.0.0.1.
"""
import collections
import ctypes
import glob
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import uuid
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import psutil

VERSION = "0.4.1"
WIN = sys.platform == "win32"
PORT = int(os.environ.get("CORRAL_PORT", "47812"))
HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CORRAL_DATA")
            or Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Corral")
TOKEN = secrets.token_urlsafe(24)
SAMPLE_S = 2
HISTORY = 150            # 150 x 2 s = 5 minutes
FROZEN_AFTER = int(os.environ.get("CORRAL_FROZEN_AFTER", "9"))   # failed checks in a row, about a minute
CLOSE_GRACE_S = 30       # time programs get to finish once their windows are gone
NCPU = psutil.cpu_count() or 1
CREATE_SUSPENDED = 0x4
CREATE_NEW_CONSOLE = 0x10
CREATE_NO_WINDOW = 0x08000000
# Too generic to claim "this program is already running outside the project".
GENERIC = {"cmd.exe", "powershell.exe", "pwsh.exe", "wt.exe", "node.exe", "python.exe",
           "pythonw.exe", "py.exe", "conhost.exe", "bash.exe", "explorer.exe", "git.exe"}


THEMES = ("system", "light", "dark")
DEFAULTS = {"language": "auto", "theme": "system", "agents": True, "close_all": True}
MANIFEST = "corral.json"


class UserError(Exception):
    """An error the interface translates: a code from web/i18n plus its parameters."""

    def __init__(self, code, **params):
        super().__init__(code)
        self.code, self.params = code, params

    def view(self):
        return {"code": self.code, "params": self.params}


def note(code, **params):
    return {"code": code, "params": params}


def log(msg):
    try:
        with open(DATA / "corral.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def write_json(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except ValueError:
        # Never overwrite an unreadable file: set it aside.
        os.replace(path, path.with_suffix(f".unreadable-{int(time.time())}"))
        log(f"{path.name} unreadable, set aside")
        return default


# ---------------------------------------------------------------- Windows ---
if WIN:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    H, D, B = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
    k32.CreateJobObjectW.restype = H
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.CreateMutexW.restype = k32.OpenMutexW.restype = H
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, B, wintypes.LPCWSTR]
    k32.OpenMutexW.argtypes = [D, B, wintypes.LPCWSTR]
    k32.OpenJobObjectW.restype = H
    k32.OpenJobObjectW.argtypes = [D, B, wintypes.LPCWSTR]
    k32.AssignProcessToJobObject.argtypes = [H, H]
    k32.TerminateJobObject.argtypes = [H, wintypes.UINT]
    k32.SetInformationJobObject.argtypes = [H, ctypes.c_int, ctypes.c_void_p, D]
    k32.QueryInformationJobObject.argtypes = [H, ctypes.c_int, ctypes.c_void_p, D, ctypes.c_void_p]
    k32.OpenProcess.restype = H
    k32.OpenProcess.argtypes = [D, B, D]
    k32.CloseHandle.argtypes = [H]
    ntdll.NtResumeProcess.argtypes = [H]
    k32.CreateToolhelp32Snapshot.restype = H
    k32.CreateToolhelp32Snapshot.argtypes = [D, D]
    k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [H, ctypes.c_void_p]
    WNDENUM = ctypes.WINFUNCTYPE(B, wintypes.HWND, wintypes.LPARAM)
    u32.EnumWindows.argtypes = [WNDENUM, wintypes.LPARAM]
    u32.GetWindow.restype = wintypes.HWND
    u32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    u32.IsWindowVisible.argtypes = [wintypes.HWND]
    u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(D)]
    u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


class CpuRate(ctypes.Structure):
    _fields_ = [("flags", ctypes.c_uint32), ("rate", ctypes.c_uint32)]


class Job:
    """A group of Windows processes.

    Corral and its guard both hold it open. If one goes, the other closes the
    programs properly, so that they get to save. If both go, Windows itself ends
    the group (see kill_on_close): nothing can be left running.
    """

    limited = False

    def __init__(self, name=None, existing=False):
        self.name = name
        self.handle = k32.OpenJobObjectW(0x1F001F, False, name) if existing else k32.CreateJobObjectW(None, name)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())

    def assign(self, process_handle):
        if not k32.AssignProcessToJobObject(self.handle, process_handle):
            raise ctypes.WinError(ctypes.get_last_error())

    def assign_pid(self, pid):
        # PROCESS_SET_QUOTA | PROCESS_TERMINATE
        h = k32.OpenProcess(0x0101, False, pid)
        if not h:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            self.assign(h)
        finally:
            k32.CloseHandle(h)

    def pids(self):
        size = 256
        while self.handle:
            class PidList(ctypes.Structure):
                _fields_ = [("assigned", ctypes.c_uint32), ("count", ctypes.c_uint32),
                            ("ids", ctypes.c_size_t * size)]
            buf = PidList()
            ok = k32.QueryInformationJobObject(self.handle, 3, ctypes.byref(buf),
                                               ctypes.sizeof(buf), None)
            if ok and buf.assigned <= size:
                return {int(buf.ids[i]) for i in range(buf.count)}
            err = ctypes.get_last_error()
            if not ok and err != 234:  # ERROR_MORE_DATA
                raise ctypes.WinError(err)
            size *= 4
        return set()

    def set_cpu_limit(self, percent):
        if not percent and not self.limited:
            return
        info = CpuRate(0x1 | 0x4, int((percent or 100) * 100))   # enabled + hard cap
        if not k32.SetInformationJobObject(self.handle, 15, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        self.limited = bool(percent)

    def kill_on_close(self, on=True):
        """Have Windows end the group as soon as no process holds it open any more."""
        buf = (ctypes.c_ubyte * 144)()
        ctypes.c_uint32.from_buffer(buf, 16).value = 0x2000 if on else 0
        if not k32.SetInformationJobObject(self.handle, 9, buf, 144):
            raise ctypes.WinError(ctypes.get_last_error())

    def terminate(self):
        k32.TerminateJobObject(self.handle, 1)

    def close(self):
        if self.handle:
            k32.CloseHandle(self.handle)
            self.handle = None


def windows_of(pids):
    """Visible windows of these processes, terminals excluded: [(hwnd, pid, title, is_main)]"""
    found = []

    def cb(hwnd, _):
        if u32.IsWindowVisible(hwnd):
            pid = D()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in pids:
                cls = ctypes.create_unicode_buffer(128)
                u32.GetClassNameW(hwnd, cls, 128)
                if cls.value not in ("ConsoleWindowClass", "PseudoConsoleWindow"):
                    title = ctypes.create_unicode_buffer(256)
                    u32.GetWindowTextW(hwnd, title, 256)
                    found.append((hwnd, pid.value, title.value, not u32.GetWindow(hwnd, 4)))
        return True

    u32.EnumWindows(WNDENUM(cb), 0)
    return found


class ProcessEntry(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
                ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                ("ppid", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
                ("name", wintypes.WCHAR * 260)]


def process_table():
    """{pid: (ppid, name)} for every process, in a single call."""
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    if snap in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        e, out = ProcessEntry(), {}
        e.size = ctypes.sizeof(e)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out[e.pid] = (e.ppid, e.name)
            ok = k32.Process32NextW(snap, ctypes.byref(e))
        return out
    finally:
        k32.CloseHandle(snap)


def ctime(pid):
    try:
        return psutil.Process(pid).create_time()
    except psutil.Error:
        return None


# -------------------------------------------------------------------- GPU ---
GPU_PS = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
while($true){
 try{
  $e=@(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine | Where-Object {$_.UtilizationPercentage -gt 0} | ForEach-Object {,@($_.Name,[double]$_.UtilizationPercentage)})
  $m=@(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUProcessMemory | ForEach-Object {,@($_.Name,[double]$_.DedicatedUsage)})
  [Console]::Out.WriteLine((ConvertTo-Json -Compress -Depth 4 @{e=$e;m=$m}))
 }catch{ [Console]::Out.WriteLine('{"error":true}') }
 [Console]::Out.Flush()
 Start-Sleep -Seconds 3
}
"""


class Gpu:
    """Per-process GPU figures from the Windows counters (any vendor)."""

    def __init__(self):
        self.engines, self.memory, self.at = {}, {}, 0
        self.total = self._total()
        self.proc = self.job = None
        self.failures = 0

    @staticmethod
    def _total():
        exe = shutil.which("nvidia-smi")
        if not exe:
            return None
        try:
            out = subprocess.run([exe, "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=10,
                                 creationflags=CREATE_NO_WINDOW if WIN else 0).stdout
            return sum(int(x) for x in out.split()) * 1024 * 1024 or None
        except (OSError, ValueError, subprocess.SubprocessError):
            return None

    def want(self, active):
        """Only probe while a project runs: probing has a cost of its own."""
        if active and (self.proc is None or self.proc.poll() is not None) and self.failures < 3:
            exe = shutil.which("powershell")
            if not exe:
                self.failures = 3
                return
            try:
                self.proc = subprocess.Popen(
                    [exe, "-NoProfile", "-NonInteractive", "-Command", GPU_PS],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    text=True, encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW)
                self.job = Job()
                self.job.kill_on_close()
                self.job.assign(int(self.proc._handle))
            except OSError as e:
                log(f"GPU probe: {e}")
                self.failures += 1
                return
            threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        elif not active and self.proc:
            self.proc.kill()
            self.proc, self.at = None, 0
            if self.job:
                self.job.close()

    def _read(self, proc):
        good = False
        for line in proc.stdout:
            try:
                self.parse(json.loads(line))
                good = True
                self.failures = 0
            except (ValueError, KeyError, TypeError):
                pass
        if not good:
            self.failures += 1

    def parse(self, data):
        if data.get("error"):
            raise ValueError
        engines, memory = collections.defaultdict(dict), collections.Counter()
        for name, value in data["e"] or []:
            m = re.match(r"pid_(\d+)_(.+)", name)
            if m:
                engines[int(m[1])][m[2]] = value
        for name, value in data["m"] or []:
            m = re.match(r"pid_(\d+)_", name)
            if m:
                memory[int(m[1])] += value
        self.engines, self.memory, self.at = dict(engines), dict(memory), time.time()

    def usage(self, pids):
        """(GPU %, VRAM bytes), or (None, None) when no reading is available."""
        if time.time() - self.at > 20:
            return None, None
        per_engine = collections.Counter()
        for pid in pids:
            for engine, value in self.engines.get(pid, {}).items():
                per_engine[engine] += value
        # Same rule as Task Manager: the busiest engine.
        return min(100.0, max(per_engine.values(), default=0.0)), sum(self.memory.get(p, 0) for p in pids)


# -------------------------------------------------------------- Snapshots ---
class Snapshots:
    """File snapshots kept in a separate git repository.

    It lives in Corral's own folder: the project's .git is never touched.
    """
    EXCLUDE = ["node_modules/", "__pycache__/", ".venv/", "venv/"]
    EXCLUDE_UNREAL = ["/Intermediate/", "/DerivedDataCache/", "/Saved/", "/Binaries/",
                      "/Plugins/**/Intermediate/", "/.vs/"]

    def __init__(self, pid, folder):
        self.folder = Path(folder)
        self.dir = DATA / "snapshots" / f"{pid}.git"

    def git(self, *args, check=True, env=None, tree=None):
        exe = shutil.which("git")
        if not exe:
            raise UserError("git_missing")
        e = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        e.update(env or {})
        r = subprocess.run(
            [exe, "-c", "core.longpaths=true", "-c", "core.autocrlf=false", "-c", "core.quotepath=false",
             "-c", "core.safecrlf=false", "-c", "gc.auto=0", "-c", "core.compression=1",
             "-c", "core.bigFileThreshold=64m", "-c", "commit.gpgsign=false",
             "-c", "user.name=Corral", "-c", "user.email=corral@localhost",
             f"--git-dir={self.dir}", f"--work-tree={tree or self.folder}", *args],
            cwd=tree or self.folder, env=e, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW if WIN else 0)
        if check and r.returncode:
            raise UserError("git_failed", detail=r.stderr.strip()[-400:] or f"code {r.returncode}")
        return r.stdout

    def create(self, text, apps):
        f = self.folder.resolve()
        if f == Path(f.anchor) or f == Path.home().resolve():
            raise UserError("folder_too_broad")
        if not self.dir.exists():
            self.dir.parent.mkdir(parents=True, exist_ok=True)
            self.git("init", "-q")
        info = self.dir / "info"
        info.mkdir(exist_ok=True)
        unreal = any(self.folder.glob("*.uproject"))
        (info / "exclude").write_text("\n".join(self.EXCLUDE + (self.EXCLUDE_UNREAL if unreal else [])) + "\n",
                                      encoding="utf-8")
        # Byte-for-byte copies: no LFS, no line-ending conversion.
        (info / "attributes").write_text("* -filter -text -ident -working-tree-encoding\n", encoding="utf-8")
        lock = self.dir / "index.lock"   # left over from an interrupted snapshot
        if lock.exists():
            lock.unlink()
        self.git("add", "-A")
        nested = [l.split("\t", 1)[1] for l in self.git("ls-files", "-s").splitlines() if l.startswith("160000")]
        ignored = [l for l in self.git("ls-files", "-o", "-i", "--exclude-standard", "--directory").splitlines() if l]
        meta = {"note": text[:200], "apps": apps, "nested": nested[:20], "ignored": ignored[:20],
                "ignored_count": len(ignored)}
        self.git("commit", "-q", "--allow-empty", "--no-verify", "-m", json.dumps(meta, ensure_ascii=False))

    def list(self):
        if not (self.dir / "HEAD").exists():
            return {"items": [], "size": 0}
        out, items = self.git("log", "-n", "200", "--format=%H%x1f%ct%x1f%B%x1e", check=False), []
        for rec in out.split("\x1e"):
            parts = rec.strip().split("\x1f")
            if len(parts) == 3:
                try:
                    meta = json.loads(parts[2])
                except ValueError:
                    meta = {}
                items.append({"sha": parts[0], "at": int(parts[1]), **meta})
        size = sum(p.stat().st_size for p in self.dir.rglob("*") if p.is_file())
        return {"items": items, "size": size}

    def restore(self, sha):
        """Always into a new folder: the current version is never overwritten."""
        if not re.fullmatch(r"[0-9a-f]{40,64}", sha):
            raise UserError("snapshot_unknown")
        self.git("cat-file", "-e", sha + "^{commit}")
        at = time.strftime("%Y-%m-%d %H-%M", time.localtime(int(self.git("show", "-s", "--format=%ct", sha))))
        base = dest = self.folder.with_name(f"{self.folder.name} - snapshot {at}")
        n = 2
        while dest.exists():
            dest, n = Path(f"{base} ({n})"), n + 1
        dest.mkdir()
        index = self.dir / f"index-{uuid.uuid4().hex}"
        try:
            self.git("checkout", "-f", sha, "--", ".", env={"GIT_INDEX_FILE": str(index)}, tree=dest)
        finally:
            index.unlink(missing_ok=True)
        return str(dest)


# --------------------------------------------------------------- Projects ---
def resolve(command, folder):
    """Full path of a program, or None."""
    c = os.path.expandvars(command.strip().strip('"'))
    if os.path.isabs(c):
        return c if os.path.isfile(c) else None
    local = os.path.join(folder, c)
    return local if os.path.isfile(local) else shutil.which(c)


class Project:
    def __init__(self, cfg):
        self.cfg = cfg
        self.job = None
        self.lock = threading.RLock()
        self.procs = {}            # pid -> psutil.Process
        self.owner = {}            # pid -> application id
        self.last = {}             # pid -> (cpu time, I/O bytes, timestamp)
        self.rows = []
        self.history = collections.deque(maxlen=HISTORY)
        self.started = None
        self.closing = None        # {"app", "waiting", "cancel", "force", "restart"}
        self.task = None           # "snapshot" or "restore" while one runs
        self.message = None

    @property
    def id(self):
        return self.cfg["id"]

    def app(self, app_id):
        for a in self.cfg["apps"]:
            if a["id"] == app_id:
                return a
        raise UserError("app_unknown")

    def pids(self):
        job = self.job
        return job.pids() if job else set()

    def ensure_job(self):
        if not self.job:
            self.job = Job(f"Local\\Corral-{self.id}-{uuid.uuid4().hex}")
            self.apply_limits()
            self.history.clear()
            self.started = time.time()

    def apply_limits(self):
        if self.job:
            try:
                self.job.kill_on_close(preference("close_all"))
            except OSError as e:
                log(f"kill on close: {e}")
            try:
                self.job.set_cpu_limit(self.cfg.get("cpu_limit") or 0)
            except OSError as e:
                log(f"CPU limit: {e}")
                self.message = note("cpu_limit_refused")

    def app_pids(self, app_id, pids=None):
        pids = self.pids() if pids is None else pids
        return {p for p in pids if self.owner.get(p) == app_id}

    def start(self, app_id=None, only=None):
        with self.lock:
            if self.closing:
                raise UserError("closing")
            folder = self.cfg["folder"]
            if not os.path.isdir(folder):
                raise UserError("folder_missing", path=folder)
            self.message = None
            apps = [self.app(app_id)] if app_id else [
                a for a in self.cfg["apps"] if (a["id"] in only if only else a.get("auto", True))]
            if not apps:
                raise UserError("no_apps")
            self.ensure_job()
            self.refresh_owners()
            errors = []
            for a in apps:
                if not self.app_pids(a["id"]):
                    try:
                        self.launch(a)
                    except FileNotFoundError:
                        errors.append(f"{a['name']} ({a['command']})")
                    except OSError as e:
                        errors.append(f"{a['name']} ({e})")
            if not self.pids():
                self.release()
        manager.save_state()
        if errors:
            raise UserError("launch_failed", detail=", ".join(errors))

    def launch(self, a):
        exe = resolve(a["command"], self.cfg["folder"])
        if not exe:
            raise FileNotFoundError(a["command"])
        args = os.path.expandvars(a.get("args") or "").strip()
        line = f'"{exe}" {args}'.strip()
        script = exe.lower().endswith((".cmd", ".bat"))
        kind = a.get("kind", "window")
        flags, out = CREATE_SUSPENDED, None
        opts = {}
        if kind == "console":
            line, flags = f'cmd.exe /k "{line}"', flags | CREATE_NEW_CONSOLE
        else:
            if script:
                line = f'cmd.exe /c "{line}"'
            flags |= CREATE_NO_WINDOW
            path = self.log_path(a["id"])
            path.parent.mkdir(parents=True, exist_ok=True)
            out = open(path, "wb")
            opts = {"stdin": subprocess.DEVNULL, "stdout": out, "stderr": subprocess.STDOUT}
        try:
            p = subprocess.Popen(line, cwd=self.cfg["folder"], creationflags=flags, **opts)
        finally:
            if out:
                out.close()
        try:
            # Assigned BEFORE it runs, so no child process can slip out.
            self.job.assign(int(p._handle))
        except OSError:
            p.kill()
            raise
        self.owner[p.pid] = a["id"]
        ntdll.NtResumeProcess(int(p._handle))
        # Holding the handle keeps Windows from reusing the pid too early.
        threading.Thread(target=p.wait, daemon=True).start()

    def log_path(self, app_id):
        return DATA / "logs" / self.id / f"{app_id}.log"

    def adopt(self, app_id, pid):
        """Bring in a program that is already open, along with its children."""
        with self.lock:
            app = self.app(app_id)
            if pid not in {e["pid"] for e in manager.externals(self) if e["app"] == app_id}:
                raise UserError("adopt_gone")
            table, group = process_table(), [pid]
            for p in group:
                group += [c for c, (pp, _) in table.items() if pp == p and c not in group]
            if os.getpid() in group:
                raise UserError("adopt_self")
            self.ensure_job()
            failed = 0
            for p in group:
                try:
                    self.job.assign_pid(p)
                    self.owner[p] = app_id
                except OSError as e:
                    log(f"adopt {p}: {e}")
                    failed += 1
            if not self.pids():
                self.release()
        manager.save_state()
        if failed == len(group):
            raise UserError("adopt_refused", name=app["name"])

    def recover(self, saved):
        """After Corral restarts: pick up the programs that are still open."""
        try:
            if saved.get("job"):   # still open thanks to the guard: nothing can be missing
                self.job = Job(saved["job"], existing=True)
                self.owner = {int(i): a for i, (_, a) in saved.get("pids", {}).items()}
                self.apply_limits()
        except OSError:
            pass
        for pid, (created, app_id) in ({} if self.job else saved.get("pids", {})).items():
            pid = int(pid)
            now = ctime(pid)
            if now is None or abs(now - created) > 0.01:
                continue
            try:
                self.ensure_job()
                self.job.assign_pid(pid)
                self.owner[pid] = app_id
            except OSError as e:
                log(f"recover {pid}: {e}")
                self.message = note("recover_partial")
        if self.job:
            self.started = saved.get("started") or self.started
            if not self.pids():
                self.release()

    def release(self):
        if self.job:
            self.job.close()
        self.job = self.started = None
        self.procs, self.owner, self.last, self.rows = {}, {}, {}, []

    # -- stopping
    def stop(self, app_id=None, force=False, restart=False):
        with self.lock:
            if not self.job:
                return
            if self.closing:
                if force:
                    self.closing["force"] = True
                return
            if app_id:
                self.app(app_id)
            self.message = None
            running = {self.owner.get(p) for p in self.refresh_owners()} - {None}
            self.closing = {"app": app_id, "waiting": [], "cancel": False, "force": force,
                            "restart": running if restart else None}
        threading.Thread(target=self._close, args=(self.closing,), daemon=True).start()

    def cancel(self):
        if self.closing:
            self.closing["cancel"] = True

    def _close(self, c):
        try:
            def targets():
                with self.lock:
                    self.refresh_owners()
                    return self.app_pids(c["app"]) if c["app"] else self.pids()

            first = windows_of(targets())
            windowed = {w[1] for w in first}
            if not c["force"]:
                for hwnd, _, _, main in first:
                    if main:   # ask once: a "Save changes?" box must not be dismissed
                        u32.PostMessageW(hwnd, 0x0010, 0, 0)
            gone_at = None
            while not c["force"]:
                if c["cancel"]:
                    return
                alive = targets()
                left = windows_of(alive)
                c["waiting"] = sorted({w[2] for w in left if w[2]})
                if left:
                    gone_at = None
                    windowed |= {w[1] for w in left}
                else:
                    gone_at = gone_at or time.time()
                    # No window left: let these programs finish writing to disk.
                    if not (windowed & alive) or time.time() - gone_at > CLOSE_GRACE_S:
                        break
                time.sleep(0.4)
            with self.lock:
                if c["app"]:
                    for pid in targets():
                        try:
                            psutil.Process(pid).kill()
                        except psutil.Error:
                            pass
                elif self.job:
                    self.job.terminate()
            for _ in range(50):
                if not targets():
                    break
                time.sleep(0.1)
            else:
                self.message = note("stop_resisted")
        except Exception as e:
            log(traceback.format_exc())
            self.message = note("stop_failed", detail=str(e))
        finally:
            with self.lock:
                self.closing = None
                if self.job and not self.pids():
                    self.release()
            manager.save_state()
        if c["restart"] and not c["cancel"] and not self.job:
            try:
                self.start(only=c["restart"])
            except UserError as e:
                self.message = e.view()

    # -- figures
    def refresh_owners(self, table=None):
        pids = self.pids()
        unknown = [p for p in pids if p not in self.owner]
        if unknown:
            table = table or process_table()
            for pid in unknown:
                p, seen = pid, set()
                while p and p not in seen and p not in self.owner:
                    seen.add(p)
                    p = table.get(p, (None,))[0]
                self.owner[pid] = self.owner.get(p)
        # Parents that already exited stay known for as long as the project runs.
        return pids

    def sample(self, gpu):
        if self.job and not self._sample(gpu):
            manager.save_state()   # outside the project lock

    def _sample(self, gpu):
        """Returns False when the project has just ended."""
        with self.lock:
            if not self.job:
                return False
            table = process_table()
            pids = self.refresh_owners(table)
            if not pids and not self.closing:
                self.release()
                return False
            now, rows, totals = time.time(), [], collections.Counter()
            for pid in pids:
                try:
                    p = self.procs.get(pid) or psutil.Process(pid)
                    self.procs[pid] = p
                    with p.oneshot():
                        t = p.cpu_times()
                        cpu, mem = t.user + t.system, p.memory_info().rss
                        try:
                            io = p.io_counters()
                            io = io.read_bytes + io.write_bytes
                        except (psutil.Error, OSError):
                            io = 0
                except (psutil.Error, OSError):
                    continue
                old = self.last.get(pid)
                self.last[pid] = (cpu, io, now)
                dt = now - old[2] if old else 0
                c = max(0, cpu - old[0]) / dt / NCPU * 100 if dt > 0 else 0
                d = max(0, io - old[1]) / dt if dt > 0 else 0
                g, v = gpu.usage([pid])
                rows.append({"pid": pid, "name": table.get(pid, (0, "?"))[1], "app": self.owner.get(pid), "cpu": min(c, 100),
                             "mem": mem, "io": d, "gpu": g, "vram": v})
                totals.update(cpu=c, mem=mem, io=d)
            for gone in set(self.procs) - pids:
                self.procs.pop(gone, None)
                self.last.pop(gone, None)
            g, v = gpu.usage(pids)
            self.rows = sorted(rows, key=lambda r: -r["mem"])
            self.history.append({"t": now, "cpu": min(100, totals["cpu"]), "mem": totals["mem"],
                                 "io": totals["io"], "gpu": g, "vram": v})
            return True

    # -- snapshots
    def background(self, label, fn):
        with self.lock:
            if self.task:
                raise UserError("task_busy")
            self.task, self.message = label, None

        def run():
            try:
                self.message = fn()
            except UserError as e:
                self.message = e.view()
            except Exception as e:
                log(traceback.format_exc())
                self.message = note("failed", detail=str(e))
            finally:
                self.task = None
        threading.Thread(target=run, daemon=True).start()

    def snapshot(self, text):
        if not os.path.isdir(self.cfg["folder"]):
            raise UserError("folder_missing", path=self.cfg["folder"])
        with self.lock:
            running = {o for p, o in self.owner.items() if p in self.pids()}
        apps = [a["name"] for a in self.cfg["apps"] if a["id"] in running]

        def go():
            Snapshots(self.id, self.cfg["folder"]).create(text, apps)
            return note("snapshot_done")
        self.background("snapshot", go)

    def restore(self, sha):
        self.background("restore", lambda: note(
            "restored", path=Snapshots(self.id, self.cfg["folder"]).restore(sha)))

    # -- views
    def summary(self):
        status = "closing" if self.closing else "running" if self.job else "stopped"
        last = self.history[-1] if self.history and self.job else None
        c = self.closing
        return {"id": self.id, "name": self.cfg["name"], "folder": self.cfg["folder"], "status": status,
                "started": self.started, "now": last, "task": self.task, "message": self.message,
                "waiting": c["waiting"] if c else [], "closing_app": c["app"] if c else None}

    def detail(self):
        with self.lock:
            return {**self.summary(), "cfg": self.cfg, "rows": self.rows,
                    "history": list(self.history) if self.job else [],
                    "externals": manager.externals(self)}


class Manager:
    def __init__(self):
        self.lock = threading.RLock()
        self.projects = {c["id"]: Project(c) for c in read_json(DATA / "projects.json", [])}
        self.gpu = Gpu()
        self.names = ([], 0)
        self.requests, self.asked, self.seen = {}, {}, 0

    def recover(self):
        saved = read_json(DATA / "state.json", {})
        for pid, s in saved.items():
            if pid in self.projects:
                self.projects[pid].recover(s)

    def save_config(self):
        write_json(DATA / "projects.json", [p.cfg for p in self.projects.values()])

    def save_state(self):
        with self.lock:
            state = {}
            for p in list(self.projects.values()):
                if p.job:
                    pids = {str(i): (t, p.owner.get(i)) for i in p.pids() if (t := ctime(i))}
                    state[p.id] = {"started": p.started, "pids": pids, "job": p.job and p.job.name}
            write_json(DATA / "state.json", state)

    def get(self, pid):
        if pid not in self.projects:
            raise UserError("project_unknown")
        return self.projects[pid]

    def clean(self, body):
        """Check a project coming from the form, an agent or a corral.json file."""
        name, folder = str(body.get("name", "")).strip(), str(body.get("folder", "")).strip().strip('"')
        if not name:
            raise UserError("name_required")
        if not os.path.isabs(folder) or not os.path.isdir(folder):
            raise UserError("folder_invalid")
        apps = []
        given = body.get("apps") or []
        if not isinstance(given, list) or len(given) > 40 or not all(isinstance(a, dict) for a in given):
            raise UserError("bad_action")
        for a in given:
            if not str(a.get("command", "")).strip():
                raise UserError("command_required")
            kind = a.get("kind") if a.get("kind") in ("window", "console", "background") else "window"
            apps.append({"id": a["id"] if re.fullmatch(r"[0-9a-f]{8}", str(a.get("id"))) else uuid.uuid4().hex[:8],
                         "name": str(a.get("name") or Path(a["command"]).stem).strip()[:60],
                         "command": str(a["command"]).strip(), "args": str(a.get("args") or "").strip(),
                         "kind": kind, "auto": bool(a.get("auto", True))})

        def number(key, top):
            v = body.get(key)
            if v in (None, "", 0):
                return None
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise UserError("limit_number")
            if not 1 <= v <= top:
                raise UserError("limit_range", max=top)
            return v
        return {"name": name[:80], "folder": folder, "apps": apps,
                "cpu_limit": number("cpu_limit", 100), "mem_alert": number("mem_alert", 4096)}

    def upsert(self, body):
        return self.apply(self.clean(body), body.get("id"))

    def apply(self, cfg, project_id=None):
        with self.lock:
            # What the user saves is what counts: don't ask again about the same file.
            cfg = {**cfg, "manifest": manifest_hash(cfg["folder"])}
            if project_id:
                p = self.get(project_id)
                with p.lock:
                    kept = {a["id"] for a in cfg["apps"]}
                    if any(o not in kept for i, o in p.owner.items() if o and i in p.pids()):
                        raise UserError("app_running")
                    p.cfg = {"id": p.id, **cfg}
                    p.apply_limits()
            else:
                p = Project({"id": uuid.uuid4().hex[:12], **cfg})
                self.projects[p.id] = p
            self.save_config()
        return {"id": p.id}

    def delete(self, pid):
        with self.lock:
            p = self.get(pid)
            if p.job or p.task:
                raise UserError("project_running")
            del self.projects[pid]
            self.save_config()

    # -- requests: what an agent or a corral.json asks for, until the user decides
    def pin(self, body, known=()):
        """Resolve programs now, so that what the user approves is exactly what will run."""
        cfg = self.clean(body)
        ids = {a["name"].lower(): a["id"] for a in known}
        for a in cfg["apps"]:
            path = resolve(a["command"], cfg["folder"])
            if not path:
                raise UserError("program_missing", name=a["name"], command=a["command"])
            a["command"], a["args"] = os.path.abspath(path), os.path.expandvars(a["args"])
            a["id"] = ids.pop(a["name"].lower(), None) or uuid.uuid4().hex[:8]
        return cfg

    def request(self, kind, by, project=None, cfg=None):
        with self.lock:
            def same(q):
                return (q["status"] == "waiting" and q["kind"] == kind and q["project"] == project
                        and (project or q["cfg"]["folder"].lower() == cfg["folder"].lower()))
            for q in [q for q in self.requests.values() if same(q)]:
                q["status"] = "replaced"
            if sum(q["status"] == "waiting" for q in self.requests.values()) >= 10:
                raise UserError("too_many_requests")
            q = {"id": uuid.uuid4().hex[:12], "kind": kind, "by": str(by)[:60], "project": project, "cfg": cfg,
                 "at": time.time(), "status": "waiting", "error": None}
            self.requests[q["id"]] = q
            for old in sorted(self.requests.values(), key=lambda q: q["at"])[:-50]:
                if old["status"] != "waiting":
                    del self.requests[old["id"]]
        if time.time() - self.seen > 8:   # nobody is looking: bring the window up
            open_window()
        return q

    def decide(self, request_id, approve):
        with self.lock:
            q = self.requests.get(request_id)
            if not q or q["status"] != "waiting":
                raise UserError("request_gone")
            if approve:
                if q["cfg"]:
                    q["project"] = self.apply(q["cfg"], q["project"])["id"]
                else:
                    self.get(q["project"]).stop(restart=q["kind"] == "restart")
                q["status"] = "approved"
            else:
                q["status"] = "declined"
                if q["cfg"] and q["project"] in self.projects:
                    p = self.projects[q["project"]]
                    p.cfg = {**p.cfg, "manifest": manifest_hash(p.cfg["folder"])}
                    self.save_config()
        return {"project": q["project"]}

    def waiting(self):
        out = []
        for q in sorted(list(self.requests.values()), key=lambda q: q["at"]):
            if q["status"] == "waiting":
                p = self.projects.get(q["project"])
                out.append({**q, "current": p.cfg if p else None, "name": q["cfg"]["name"] if q["cfg"] else p and p.cfg["name"]})
        return out

    def watch_manifests(self):
        """A corral.json that changed is a request like any other."""
        for p in list(self.projects.values()):
            h = manifest_hash(p.cfg["folder"])
            if not h or h == p.cfg.get("manifest"):
                self.asked.pop(p.id, None)
            elif self.asked.get(p.id) != h:
                self.asked[p.id] = h
                try:
                    self.request("update", MANIFEST, p.id, self.pin(read_manifest(p.cfg["folder"]), p.cfg["apps"]))
                except UserError as e:
                    p.message = note("manifest_bad", detail=e.code + " " + " ".join(map(str, e.params.values())))

    def externals(self, project):
        """Programs of this project already open elsewhere: stopping would miss them."""
        names, at = self.names
        if time.time() - at > 8:
            names = [(p, name.lower()) for p, (_, name) in process_table().items()]
            self.names = (names, time.time())
        owned = set()
        for p in list(self.projects.values()):
            owned |= p.pids()
        out = []
        for a in project.cfg["apps"]:
            exe = os.path.basename((resolve(a["command"], project.cfg["folder"]) or a["command"]).strip('"')).lower()
            if exe in GENERIC or not exe.endswith(".exe"):
                continue
            out += [{"app": a["id"], "name": a["name"], "pid": i} for i, n in names if n == exe and i not in owned]
        return out[:10]

    def state(self):
        vm = psutil.virtual_memory()
        self.seen = time.time()
        return {"quitting": self.quitting, "requests": self.waiting(), "projects": [p.summary() for p in list(self.projects.values())],
                "machine": {"cpu": self.cpu, "mem": vm.total - vm.available, "mem_total": vm.total,
                            "vram_total": self.gpu.total}}

    cpu = 0.0
    quitting = False

    def close_projects(self, give_up):
        """Ask every project to close. True once they all have, False if the user changed their mind."""
        for p in list(self.projects.values()):
            p.stop()
        while any(p.job or p.task for p in self.projects.values()):
            if give_up() or any(p.job and not p.closing for p in self.projects.values()):
                return False
            time.sleep(0.3)
        return True

    def shutdown(self):
        """Close Corral, and with it everything it launched unless the setting says otherwise."""
        with self.lock:
            if self.quitting:
                return
            self.quitting = True
        if preference("close_all") and not self.close_projects(lambda: False):
            self.quitting = False
            if time.time() - self.seen > 8:
                open_window()
            return
        self.save_state()
        time.sleep(0.3)
        os._exit(0)

    def loop(self):
        n = 0
        while True:
            try:
                self.cpu = psutil.cpu_percent()
                ps = list(self.projects.values())
                self.gpu.want(any(p.job for p in ps))
                for p in ps:
                    p.sample(self.gpu)
                n += 1
                if n % 3 == 0:
                    self.watch_manifests()
                if n % 5 == 0 and not guard_running():
                    launch("--start-guard", str(os.getpid()))
                if n % 5 == 0 and any(p.job for p in ps):
                    self.save_state()
            except Exception:
                log(traceback.format_exc())
            time.sleep(SAMPLE_S)


# ------------------------------------------------------------- corral.json ---
def manifest_hash(folder):
    try:
        return hashlib.sha256((Path(folder) / MANIFEST).read_bytes()).hexdigest()
    except OSError:
        return None


def read_manifest(folder):
    f = Path(folder) / MANIFEST
    try:
        if f.stat().st_size > 200_000:
            raise ValueError("too large")
        data = json.loads(f.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except FileNotFoundError:
        raise UserError("manifest_missing")
    except (OSError, ValueError) as e:
        raise UserError("manifest_bad", detail=str(e))
    return {"name": data.get("name") or Path(folder).name, "folder": str(folder), "apps": data.get("apps"),
            "cpu_limit": data.get("cpu_limit"), "mem_alert": data.get("mem_alert")}


def write_manifest(project):
    c = project.cfg
    data = {"name": c["name"], "apps": [{k: a[k] for k in ("name", "command", "args", "kind", "auto")} for a in c["apps"]]}
    data.update({k: c[k] for k in ("cpu_limit", "mem_alert") if c.get(k)})
    try:
        write_json(Path(c["folder"]) / MANIFEST, data)
    except OSError as e:
        raise UserError("failed", detail=str(e))
    project.cfg = {**c, "manifest": manifest_hash(c["folder"])}
    manager.save_config()
    project.message = note("manifest_written", path=str(Path(c["folder"]) / MANIFEST))


# ---------------------------------------------------------------- Agents ---
def agent_token():
    """Lets corral_agent.py in. Opens only the /agent/ routes, never the interface's."""
    f = DATA / "agent.json"
    token = read_json(f, {}).get("token")
    if not token:
        token = secrets.token_urlsafe(24)
        write_json(f, {"token": token, "port": PORT})
    return token


def agent_view(p):
    s, last = p.summary(), p.history[-1] if p.history and p.job else {}
    running = {p.owner.get(i) for i in p.pids()}
    return {"id": p.id, "name": s["name"], "folder": s["folder"], "status": s["status"], "waiting_for_windows": s["waiting"],
            "usage": {"cpu_percent": last.get("cpu"), "memory_bytes": last.get("mem"), "gpu_percent": last.get("gpu"),
                      "gpu_memory_bytes": last.get("vram")} if last else None,
            "cpu_limit": p.cfg["cpu_limit"], "mem_alert": p.cfg["mem_alert"],
            "apps": [{**{k: a[k] for k in ("id", "name", "command", "args", "kind", "auto")}, "running": a["id"] in running}
                     for a in p.cfg["apps"]]}


def agent_route(path, b):
    m, by = manager, b.get("by") or "AI"
    if path == "/agent/projects":
        return {"projects": [agent_view(p) for p in list(m.projects.values())]}
    if path == "/agent/detect":
        return {"apps": detect(str(b.get("folder") or ""))}
    if path == "/agent/propose":
        p = m.get(b["project"]) if b.get("project") else None
        if not p:   # the same folder is the same project
            folder = os.path.normcase(os.path.abspath(str(b.get("folder") or "")))
            p = next((x for x in list(m.projects.values())
                      if os.path.normcase(os.path.abspath(x.cfg["folder"])) == folder), None)
        body = {**(p.cfg if p else {}), **{k: b[k] for k in ("name", "folder", "apps", "cpu_limit", "mem_alert") if k in b}}
        q = m.request("update" if p else "create", by, p.id if p else None, m.pin(body, p.cfg["apps"] if p else ()))
        return {"request": q["id"], "status": q["status"]}
    if path == "/agent/request":
        q, end = m.requests.get(b.get("request")), time.time() + min(30, float(b.get("wait") or 0))
        if not q:
            raise UserError("request_gone")
        while q["status"] == "waiting" and time.time() < end:
            time.sleep(0.3)
        return {"request": q["id"], "status": q["status"], "project": q["project"]}
    p = m.get(b.get("project"))
    if path == "/agent/project":
        return agent_view(p)
    if path == "/agent/start":
        p.start(b.get("app"))
        return agent_view(p)
    if path == "/agent/stop":
        kind = "restart" if b.get("restart") else "stop"
        target = p.app_pids(b["app"], p.refresh_owners()) if b.get("app") else p.pids()
        if b.get("pid") in target:   # it would shut itself down: the user decides
            q = m.request(kind, by, p.id)
            return {"request": q["id"], "status": q["status"], "reason": "you run inside this project"}
        p.stop(b.get("app"), restart=bool(b.get("restart")))
        return {"status": "closing"}
    if path == "/agent/logs":
        return read_log(p, b.get("app"))
    if path == "/agent/snapshot":
        p.snapshot(str(b.get("note") or ""))
        return {"status": "started"}
    raise UserError("bad_action")


def read_log(p, app_id):
    f = p.log_path(p.app(app_id)["id"])
    if not f.exists():
        return {"text": ""}
    with open(f, "rb") as h:
        h.seek(max(0, f.stat().st_size - 100_000))
        return {"text": h.read().decode("utf-8", "replace")}


# -------------------------------------------------------------- Detection ---
def detect(folder):
    """Suggest installed tools that suit a project."""
    out = []
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    local = os.environ.get("LOCALAPPDATA", "")
    ups = sorted(glob.glob(os.path.join(glob.escape(folder), "*.uproject"))) if folder and os.path.isdir(folder) else []
    roots = set(glob.glob(os.path.join(pf, "Epic Games", "UE_*")))
    dat = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Epic/UnrealEngineLauncher/LauncherInstalled.dat"
    try:
        for i in json.loads(dat.read_text(encoding="utf-8-sig")).get("InstallationList", []):
            if str(i.get("AppName", "")).startswith("UE_"):
                roots.add(os.path.normpath(i["InstallLocation"]))
    except (OSError, ValueError, KeyError):
        pass
    wanted = None
    if ups:
        try:
            wanted = json.loads(Path(ups[0]).read_text(encoding="utf-8-sig")).get("EngineAssociation")
        except (OSError, ValueError):
            pass
    engines = {}
    for r in roots:
        exe = os.path.join(r, "Engine", "Binaries", "Win64", "UnrealEditor.exe")
        if os.path.isfile(exe):
            engines[os.path.normcase(exe)] = (os.path.basename(r).replace("UE_", ""), exe)
    for ver, exe in sorted(engines.values(), reverse=True):
        if wanted and any(v == wanted for v, _ in engines.values()) and ver != wanted:
            continue
        out.append({"name": f"Unreal {ver}", "command": exe, "args": f'"{ups[0]}"' if ups else "", "kind": "window"})
    blenders = glob.glob(os.path.join(pf, "Blender Foundation", "Blender*", "blender.exe"))
    if blenders:
        out.append({"name": "Blender", "command": sorted(blenders)[-1], "args": "", "kind": "window"})
    if shutil.which("claude"):
        out.append({"name": "Claude Code", "command": "claude", "args": "", "kind": "console"})
    ollama = shutil.which("ollama") or os.path.join(local, "Programs", "Ollama", "ollama.exe")
    if os.path.isfile(ollama):
        out.append({"name": "Ollama", "command": ollama, "args": "serve", "kind": "background"})
    return out


# --------------------------------------------------------------- Settings ---
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def languages():
    """Every file in web/i18n is a language: {code: its own name}."""
    out = {}
    for f in sorted((HERE / "web" / "i18n").glob("*.json")):
        out[f.stem] = json.loads(f.read_text(encoding="utf-8"))["_name"]
    return out


def autostart(value=None):
    """Read, or change, whether Corral starts with Windows (current user only)."""
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if value is True:
            winreg.SetValueEx(key, "Corral", 0, winreg.REG_SZ,
                              f'"{sys.executable}" "{HERE / "corral.py"}" --no-window')
        elif value is False:
            try:
                winreg.DeleteValue(key, "Corral")
            except FileNotFoundError:
                pass
        try:
            return bool(winreg.QueryValueEx(key, "Corral")[0])
        except FileNotFoundError:
            return False


def preference(key):
    return {**DEFAULTS, **read_json(DATA / "settings.json", {})}[key]


def settings(change=None):
    current = {**DEFAULTS, **read_json(DATA / "settings.json", {})}
    if change:
        if change.get("language") in ("auto", *languages()):
            current["language"] = change["language"]
        if change.get("theme") in THEMES:
            current["theme"] = change["theme"]
        for key in ("agents", "close_all"):
            if isinstance(change.get(key), bool):
                current[key] = change[key]
        write_json(DATA / "settings.json", current)
        for p in list(manager.projects.values()) if manager else []:
            p.apply_limits()
        if isinstance(change.get("autostart"), bool):
            autostart(change["autostart"])
    return {**current, "autostart": autostart(), "languages": languages(), "version": VERSION,
            "data": str(DATA), "python": str(Path(sys.executable).with_name("python.exe")),
            "agent": str(HERE / "corral_agent.py")}


# ----------------------------------------------------------------- Server ---
STATIC = {".js": "text/javascript", ".css": "text/css", ".json": "application/json", ".svg": "image/svg+xml"}

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:")
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self, method):
        try:
            # Keeps web pages from reaching this local server (DNS rebinding, CSRF).
            if self.headers.get("Host") not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
                return self.send(403, {"code": "session_expired"})
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if method == "GET" and url.path == "/ping":
                return self.send(200, {"app": "corral"})
            if method == "GET" and url.path == "/":
                html = (HERE / "web" / "index.html").read_text(encoding="utf-8")
                return self.send(200, html.replace("__TOKEN__", TOKEN).encode(), "text/html; charset=utf-8")
            m = re.fullmatch(r"/((?:i18n/)?[a-z-]+(\.\w+))", url.path)
            if method == "GET" and m and m[2] in STATIC:
                f = HERE / "web" / m[1]
                if not f.is_file():
                    return self.send(404, {"code": "bad_action"})
                return self.send(200, f.read_bytes(), STATIC[m[2]] + "; charset=utf-8")
            agent = url.path.startswith("/agent/")
            if not secrets.compare_digest(self.headers.get("X-Corral", ""), agent_token() if agent else TOKEN):
                return self.send(403, {"code": "session_expired"})
            body = {}
            if method == "POST":
                n = int(self.headers.get("Content-Length") or 0)
                if n > 1_000_000:
                    return self.send(413, {"code": "bad_action"})
                body = json.loads(self.rfile.read(n) or b"{}")
            if agent:
                if not preference("agents"):
                    raise UserError("agents_off")
                return self.send(200, agent_route(url.path, body))
            self.send(200, self.route(method, url.path, q, body) or {"ok": True})
        except UserError as e:
            self.send(400, e.view())
        except (BrokenPipeError, ConnectionError):
            pass
        except Exception as e:
            log(traceback.format_exc())
            self.send(500, note("failed", detail=str(e)))

    def do_GET(self):
        self.handle_any("GET")

    def do_POST(self):
        self.handle_any("POST")

    def route(self, method, path, q, b):
        m = manager
        if method == "GET":
            if path == "/api/state":
                return m.state()
            if path == "/api/settings":
                return settings()
            if path == "/api/project":
                return m.get(q.get("id")).detail()
            if path == "/api/detect":
                return {"apps": detect(q.get("folder", "").strip().strip('"'))}
            if path == "/api/snapshots":
                p = m.get(q.get("id"))
                return Snapshots(p.id, p.cfg["folder"]).list()
            if path == "/api/log":
                p = m.get(q.get("id"))
                return read_log(p, q.get("app"))
            if path == "/api/manifest":
                return read_manifest(q.get("folder", "").strip().strip('"'))
        else:
            if path == "/api/save":
                return m.upsert(b)
            if path == "/api/settings":
                return settings(b)
            if path == "/api/decide":
                return m.decide(b.get("request"), b.get("approve") is True)
            if path == "/api/quit":
                threading.Thread(target=m.shutdown, daemon=True).start()
                return None
            p = m.get(b.get("id"))
            if path == "/api/start":
                return p.start(b.get("app"))
            if path == "/api/stop":
                return p.stop(b.get("app"), bool(b.get("force")), bool(b.get("restart")))
            if path == "/api/cancel":
                return p.cancel()
            if path == "/api/adopt":
                return p.adopt(b.get("app"), int(b.get("pid")))
            if path == "/api/snapshot":
                return p.snapshot(str(b.get("note") or ""))
            if path == "/api/restore":
                return p.restore(str(b.get("sha") or ""))
            if path == "/api/export":
                return write_manifest(p)
            if path == "/api/delete":
                return m.delete(p.id)
        raise UserError("bad_action")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


window = None


def open_window():
    """Corral's own Edge window. Closing it closes Corral, like any other program."""
    global window
    url = f"http://127.0.0.1:{PORT}/"
    for base in ("ProgramFiles(x86)", "ProgramFiles"):
        edge = os.path.join(os.environ.get(base, ""), "Microsoft", "Edge", "Application", "msedge.exe")
        if os.path.isfile(edge):
            # Its own profile, so that this process lives exactly as long as the window.
            p = subprocess.Popen([edge, f"--app={url}", "--window-size=1240,820", "--no-first-run",
                                  "--no-default-browser-check", f"--user-data-dir={DATA / 'window'}"])
            if manager and (window is None or window.poll() is not None):
                window = p
                threading.Thread(target=follow_window, args=(p,), daemon=True).start()
            return
    os.startfile(url)


def follow_window(p):
    opened = time.time()
    p.wait()
    # A process that ends at once only handed over to a window that was already open.
    if time.time() - opened > 5 and preference("close_all"):
        manager.shutdown()


# ------------------------------------------------------------------ Guard ---
def answering():
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/ping", timeout=2) as r:
            return json.load(r).get("app") == "corral"
    except (OSError, ValueError):
        return False


def guard_name(pid):
    return f"Local\\Corral-guard-{pid}"


def guard_running():
    h = k32.OpenMutexW(0x00100000, False, guard_name(os.getpid()))   # SYNCHRONIZE
    if h:
        k32.CloseHandle(h)
    return bool(h)


def launch(*args):
    subprocess.Popen([sys.executable, str(HERE / "corral.py"), *args], close_fds=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)


def guard(pid):
    """A second, tiny process. If Corral dies or freezes, it closes what Corral had launched."""
    global manager
    k32.CreateMutexW(None, False, guard_name(pid))
    if ctypes.get_last_error() == 183:   # ERROR_ALREADY_EXISTS: there is a guard already
        return
    held, silent, n = {}, 0, 0
    try:
        main_process = psutil.Process(pid)
        while main_process.is_running():
            names = {v.get("job") for v in read_state().values()} - {None}
            for name in names - set(held):
                try:
                    held[name] = Job(name, existing=True)   # keeps the group reachable
                except OSError:
                    pass
            for name in set(held) - names:
                held.pop(name).close()
            n += 1
            if n % 5 == 0:
                # Counting attempts, not time, so that a computer waking from sleep is not a freeze.
                silent = 0 if answering() else silent + 1
                if silent >= FROZEN_AFTER:
                    log("Corral stopped responding")
                    main_process.kill()
                    main_process.wait(10)
            time.sleep(1)
    except psutil.Error:
        pass
    if not preference("close_all"):
        return
    manager = Manager()
    manager.recover()
    if any(p.job for p in manager.projects.values()):
        log("Corral stopped unexpectedly: closing its projects")
        # If the user opens Corral again meanwhile, it takes over.
        manager.close_projects(answering)
    os._exit(0)


def read_state():
    try:
        return json.loads((DATA / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


manager = None


def main():
    global manager
    if not WIN:
        sys.exit("Corral only runs on Windows.")
    DATA.mkdir(parents=True, exist_ok=True)
    if sys.argv[1:2] == ["--guard"]:
        return guard(int(sys.argv[2]))
    if sys.argv[1:2] == ["--start-guard"]:
        # An extra hop: the guard's parent is gone, so ending Corral's process tree misses it.
        return launch("--guard", sys.argv[2])
    show = "--no-window" not in sys.argv
    try:
        server = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/ping", timeout=3) as r:
                if json.load(r).get("app") == "corral" and show:
                    open_window()
        except (OSError, ValueError):
            log(f"port {PORT} is used by another program")
            ctypes.windll.user32.MessageBoxW(None, f"Port {PORT} is already used by another program.",
                                             "Corral", 0x10)
        return
    manager = Manager()
    manager.recover()
    agent_token()
    manager.save_state()
    launch("--start-guard", str(os.getpid()))
    threading.Thread(target=manager.loop, daemon=True).start()
    if show:
        open_window()
    server.serve_forever()


if __name__ == "__main__":
    main()
