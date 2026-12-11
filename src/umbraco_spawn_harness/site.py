"""Spawned sites: scaffold, build, start, stop and remove a throwaway Umbraco site.

A site is a folder `<root>/<name>/` holding:

- `global.json`   pins the .NET SDK major the Umbraco version needs (when it is known)
- `site.env`      SITE_NAME, UMBRACO_VERSION, PORT, HOST, PROJECT (bash-sourceable `KEY=value`)
- `admin.json`    the unattended admin user's name, email and password
- `<PROJECT>/`    the Umbraco project (`dotnet new umbraco`, SQLite database under umbraco/Data)
- `site.pid`      the running server's process id
- `logs/`         build.log and site.log

Those files belong to this package. A consumer that layers more on top (an API user, a tool install)
keeps its own files alongside them rather than adding keys to these.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .console import WINDOWS, SpawnError
from .files import read_env, write_env
from .nuget import resolve_umbraco_version
from .process import (file_lock, kill_tree, pid_alive, port_bindable, port_in_use, port_owner_pids, remove_tree, run,
                      spawn_detached)
from .web import get_text, sign_in

DEFAULT_PROJECT = "UmbracoSite"
DEFAULT_ADMIN = {"name": "Administrator", "email": "admin@example.com", "password": "Password1234!"}
FIRST_PORT = 44800
NAME_PATTERN = r"[A-Za-z0-9._-]+"

# The .NET SDK major each Umbraco major builds with. Majors not listed here are not checked.
SDK_FOR_UMBRACO = {17: 10, 18: 10, 19: 11}


# ---------------------------------------------------------------- cache --
def cache_dir():
    """The per-user cache shared by every project: Umbraco.Templates hives and the port registry.

    `UMBRACO_SPAWN_HARNESS_CACHE` overrides it; otherwise %LOCALAPPDATA% on Windows, ~/Library/Caches
    on macOS and $XDG_CACHE_HOME (or ~/.cache) elsewhere.

    :returns: the folder (not created).
    """
    if os.environ.get("UMBRACO_SPAWN_HARNESS_CACHE"):
        return Path(os.environ["UMBRACO_SPAWN_HARNESS_CACHE"])
    if WINDOWS:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "umbraco-spawn-harness"


def _registry_path():
    return cache_dir() / "ports.json"


# How deep this thread is inside `_registry_lock`, so nested calls (claim_port inside _reserve_site) don't
# deadlock on the OS lock they already hold.
_lock_depth = threading.local()


@contextmanager
def _registry_lock():
    """Serialise every read-modify-write of the port registry across processes (and threads) on this machine.

    Re-entrant within a thread. Without it, spawns started together all read the same registry, all pick the
    same first free port and only one site starts (worm-brain/planning#120).
    """
    if getattr(_lock_depth, "n", 0):
        _lock_depth.n += 1
        try:
            yield
        finally:
            _lock_depth.n -= 1
        return
    with file_lock(cache_dir() / "ports.lock"):
        _lock_depth.n = 1
        try:
            yield
        finally:
            _lock_depth.n = 0


def _read_registry():
    """The port registry: `{port: site folder}` for every site that still exists, across all projects."""
    try:
        entries = json.loads(_registry_path().read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}
    # Sites deleted by hand (not through Site.remove) drop out here.
    return {int(port): folder for port, folder in entries.items() if (Path(folder) / "site.env").exists()}


def _write_registry(entries):
    path = _registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({str(k): v for k, v in sorted(entries.items())}, indent=2), encoding="utf-8")


def claim_port(port, site_dir):
    """Record that a site owns a port, so sites in other projects don't pick it while it is stopped.

    :param port: the HTTPS port.
    :param site_dir: the site's folder.
    """
    with _registry_lock():
        entries = _read_registry()
        entries[int(port)] = str(Path(site_dir).resolve())
        _write_registry(entries)


def release_port(port):
    """Forget a port's owner (the site was removed), and prune claims whose site folder is gone.

    Always rewrites the file: `Site.remove` deletes the folder first, after which the read below has already
    filtered the entry out, so "only write if something was popped" left it in ports.json for good.

    :param port: the HTTPS port.
    """
    with _registry_lock():
        entries = _read_registry()
        entries.pop(int(port), None)
        _write_registry(entries)


def free_port(root=None, first=FIRST_PORT):
    """The first port from `first` that no existing site claims and that is neither listening nor unbindable.

    This only looks; to keep the port, claim it under the same lock (as `scaffold` does), or a concurrent
    spawn can pick it too.

    :param root: a sites folder whose sites also count as claimed (covers sites made before the registry).
    :param first: where to start looking.
    :returns: the port.
    """
    with _registry_lock():
        claimed = set(_read_registry())
    if root:
        claimed |= {s.port for s in list_sites(root)}
    port = first
    while port in claimed or port_in_use(port) or not port_bindable(port):
        port += 1
    return port


# ----------------------------------------------------------------- site --
class Site:
    """A spawned site in `<root>/<name>/` (see the module docstring for its files).

    :param path: the site's folder.
    :raises SpawnError: when the folder has no site.env.
    """

    def __init__(self, path):
        self.dir = Path(path).resolve()
        if not (self.dir / "site.env").exists():
            raise SpawnError(f"No site at {self.dir} (expected a site.env there)")
        self.env = read_env(self.dir / "site.env")
        self.name = self.env["SITE_NAME"]
        self.host = self.env["HOST"]
        self.port = int(self.env["PORT"])
        self.umbraco_version = self.env["UMBRACO_VERSION"]
        self.project = self.dir / self.env["PROJECT"]
        self.pid_file = self.dir / "site.pid"
        self.log = self.dir / "logs" / "site.log"

    def __repr__(self):
        return f"Site({str(self.dir)!r})"

    def admin(self):
        """The unattended admin user from admin.json.

        :returns: a dict with `name`, `email` and `password`.
        :raises SpawnError: when admin.json is missing (a site made by something other than `scaffold`).
        """
        try:
            return json.loads((self.dir / "admin.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise SpawnError(f"{self.name} has no admin.json") from None

    # --- project -------------------------------------------------------
    def add_package(self, package, version=None, source=None):
        """Add a NuGet package reference to the project (before `build`), e.g. the package under test.

        :param package: the package id.
        :param version: an exact version, or None for the latest.
        :param source: an extra package source (a folder of .nupkg files or a feed URL).
        :raises SpawnError: when `dotnet add package` fails.
        """
        cmd = ["dotnet", "add", self.project, "package", package]
        cmd += ["--version", version] if version else []
        cmd += ["--source", source] if source else []
        # Run from the site folder so its global.json (not a parent repo's) picks the SDK.
        res = run(cmd, cwd=self.dir, capture_output=True)
        if res.returncode:
            raise SpawnError(f"Adding {package} failed:\n{(res.stdout + res.stderr).strip()[-2000:]}")

    def build(self):
        """Build the project (`dotnet build`, output in logs/build.log).

        :raises SpawnError: when the build fails; the message carries the end of the log.
        """
        log_path = self.dir / "logs" / "build.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "wb") as log:
            # cwd: the site folder's global.json picks the SDK (dotnet resolves it from cwd, not the project).
            code = run(["dotnet", "build", self.project, "-nologo", "-v", "q"], cwd=self.dir, stdout=log,
                       stderr=log).returncode
        if code:
            tail = "\n".join(log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-30:])
            raise SpawnError(f"Build failed (full log: {log_path})\n{tail}")

    def app_dll(self):
        """The built application DLL (bin/Debug/<tfm>/<project>.dll).

        :returns: its path.
        :raises SpawnError: when the site hasn't been built.
        """
        dlls = sorted(self.project.glob(f"bin/Debug/*/{self.env['PROJECT']}.dll"))
        if not dlls:
            raise SpawnError(f"{self.name} isn't built: run dotnet build {self.project}")
        return dlls[-1]

    # --- process -------------------------------------------------------
    def pid(self):
        """The running server's process id from site.pid, or None when it isn't running."""
        try:
            pid = int(self.pid_file.read_text().strip())
        except (FileNotFoundError, ValueError):
            return None
        return pid if pid_alive(pid) else None

    def is_running(self):
        """True when the server process is alive."""
        return self.pid() is not None

    def server_status(self):
        """Umbraco's `serverStatus` (`Install`, `Run`, `BootFailed`, ...), or None if it doesn't answer yet."""
        try:
            status, body = get_text(f"{self.host}/umbraco/management/api/v1/server/status", timeout=3)
            return json.loads(body).get("serverStatus") if status == 200 else None
        except (OSError, ValueError):
            return None

    def start(self, timeout=None):
        """Start the site in the background (logs -> logs/site.log) and wait until Umbraco reports `Run`.

        The first start runs the unattended install. Runs the built DLL directly rather than `dotnet run`,
        so the pid file holds the real server process. Already running is not an error.

        :param timeout: seconds to wait (default: STARTUP_TIMEOUT or 300).
        :raises SpawnError: when Umbraco fails to boot, the process exits or it times out.
        """
        pid = self.pid()
        if pid:
            print(f"Already running at {self.host} (pid {pid})")
            return
        timeout = int(timeout or os.environ.get("STARTUP_TIMEOUT") or 300)
        self.log.parent.mkdir(parents=True, exist_ok=True)
        env = {**os.environ, "ASPNETCORE_ENVIRONMENT": "Development"}  # the unattended settings are Development-only
        pid = spawn_detached(["dotnet", self.app_dll(), "--urls", self.host], self.project, self.log, env)
        self.pid_file.write_text(str(pid))
        print(f"Starting {self.host} ", end="", flush=True)
        status = None
        for _ in range(timeout):
            status = self.server_status()
            if status == "Run":
                print(" running.")
                return
            if status == "BootFailed" or not pid_alive(pid):
                print()
                print(self.tail_log())
                raise SpawnError("Umbraco failed to boot." if status == "BootFailed" else "Site process exited.")
            print(".", end="", flush=True)
            time.sleep(1)
        print()
        raise SpawnError(f"Timed out waiting for Umbraco (last status: {status or 'none'}). See {self.log}")

    def stop(self):
        """Stop the site: its process tree, then anything still listening on its port."""
        try:
            kill_tree(int(self.pid_file.read_text().strip()))
        except (FileNotFoundError, ValueError):
            pass
        self.pid_file.unlink(missing_ok=True)
        for stray in port_owner_pids(self.port):
            kill_tree(stray)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and port_in_use(self.port):
            time.sleep(0.2)
        print(f"Stopped {self.name}")

    def remove(self):
        """Stop the site, delete its folder and release its port."""
        self.stop()
        remove_tree(self.dir)
        release_port(self.port)
        print(f"Deleted {self.dir}")

    def tail_log(self, lines=40):
        """The last lines of logs/site.log."""
        try:
            return "\n".join(self.log.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
        except FileNotFoundError:
            return "(no log yet)"

    # --- API -----------------------------------------------------------
    def admin_session(self):
        """Sign in as the admin and return a Management API session (Umbraco 14+, site running).

        :returns: a `ManagementApi`, e.g. `site.admin_session().json("GET", "/user/current")`.
        :raises SpawnError: when the sign-in fails.
        """
        admin = self.admin()
        return sign_in(self.host, admin["email"], admin["password"])


def list_sites(root):
    """Every site under a sites folder, sorted by name.

    :param root: the sites folder.
    :returns: a list of `Site`.
    """
    return [Site(p.parent) for p in sorted(Path(root).glob("*/site.env"))]


# ------------------------------------------------------------- scaffold --
def sdk_major_for(umbraco_version):
    """The .NET SDK major an Umbraco version builds with.

    :param umbraco_version: an exact Umbraco version, e.g. `19.0.0` or `18.1.0-rc`.
    :returns: the SDK major (e.g. 11), or None for a major not in `SDK_FOR_UMBRACO`.
    """
    return SDK_FOR_UMBRACO.get(int(umbraco_version.split(".")[0]))


def installed_sdk_majors():
    """The majors of the installed .NET SDKs, from `dotnet --list-sdks`.

    :returns: a set of ints, e.g. `{8, 10, 11}`; empty when the command fails.
    """
    res = run(["dotnet", "--list-sdks"], capture_output=True)
    if res.returncode:
        return set()
    # Lines look like "10.0.116 [C:\Program Files\dotnet\sdk]".
    return {int(m.group(1)) for m in re.finditer(r"^(\d+)\.", res.stdout, re.MULTILINE)}


def check_sdk(umbraco_version):
    """Fail early when the .NET SDK an Umbraco version needs isn't installed.

    :param umbraco_version: the exact Umbraco version.
    :returns: the required SDK major, or None when the version's major is unknown (nothing checked).
    :raises SpawnError: when the required SDK major isn't installed.
    """
    sdk = sdk_major_for(umbraco_version)
    if sdk is not None and sdk not in installed_sdk_majors():
        raise SpawnError(f"Umbraco {umbraco_version} needs the .NET {sdk} SDK, which isn't installed "
                         f"(see `dotnet --list-sdks`).")
    return sdk


def write_global_json(site_dir, sdk_major):
    """Write a global.json pinning an SDK major into the site folder.

    Without it, a global.json in a parent folder (e.g. the consuming repo's) would choose the SDK.
    `latestFeature` rolls forward to the newest installed `<major>.0.x` SDK.

    :param site_dir: the site's folder.
    :param sdk_major: the SDK major, e.g. 11.
    """
    pin = {"sdk": {"version": f"{sdk_major}.0.100", "rollForward": "latestFeature"}}
    (Path(site_dir) / "global.json").write_text(json.dumps(pin, indent=2) + "\n", encoding="utf-8")


def install_templates(version):
    """Install Umbraco.Templates <version> into its own cached hive (never the global templates).

    :param version: the exact version.
    :returns: the hive folder, for `dotnet new --debug:custom-hive`.
    :raises SpawnError: when the install fails.
    """
    hive = cache_dir() / "templates" / version
    if not hive.is_dir():
        print(f"Installing Umbraco.Templates {version} (cached in {hive})", flush=True)
        # cwd: the cache, so a global.json in the caller's folder can't pick a missing SDK.
        hive.parent.mkdir(parents=True, exist_ok=True)
        if run(["dotnet", "new", "install", f"Umbraco.Templates@{version}", "--debug:custom-hive", hive],
               cwd=hive.parent, stdout=subprocess.DEVNULL).returncode:
            remove_tree(hive)
            raise SpawnError(f"Installing Umbraco.Templates {version} failed.")
    return hive


def scaffold(root, name=None, umbraco="latest", *, port=None, admin=None, project=DEFAULT_PROJECT):
    """Create a new, unbuilt site: `dotnet new umbraco` with a SQLite database and an unattended admin.

    Everything is checked before anything is written, so a bad version, name or port leaves no folder behind.
    Next steps are `add_package` (optional), `build` and `start`, or call `create_site` for all of them.

    :param root: the sites folder (created if needed).
    :param name: the site folder name; default `u<version>-<timestamp>`.
    :param umbraco: `latest`, a major (`17`) or an exact version (`17.0.1`, `18.1.2`, `18.1.0-rc`).
    :param port: the HTTPS port; default the first free one from 44800.
    :param admin: a dict with any of `name`, `email`, `password` (defaults: Administrator /
        admin@example.com / Password1234!).
    :param project: the project folder and name inside the site.
    :returns: the new `Site`.
    :raises SpawnError: when dotnet or the .NET SDK the version needs is missing, the version isn't on
        nuget.org, the name is invalid or taken, the port is busy, or `dotnet new` fails.
    """
    shutil.which("dotnet") or _fail("'dotnet' is required but not installed.")
    version = resolve_umbraco_version(umbraco) or _fail(f"No Umbraco.Templates version matching '{umbraco}' on nuget.org.")
    name = name or f"u{version}-{time.strftime('%Y%m%d-%H%M%S')}"
    re.fullmatch(NAME_PATTERN, name) or _fail("Site name may only contain letters, digits, '.', '_' and '-'.")
    root = Path(root).resolve()
    site_dir = root / name
    if site_dir.exists():
        raise SpawnError(f"{site_dir} already exists.")
    if port and port_in_use(port):
        raise SpawnError(f"Port {port} is already in use.")
    admin = {**DEFAULT_ADMIN, **(admin or {})}
    sdk = check_sdk(version)

    hive = install_templates(version)
    print(f"Scaffolding Umbraco {version} into {site_dir} (restore can take a few minutes)", flush=True)
    port = _reserve_site(root, site_dir, port, {"SITE_NAME": name, "UMBRACO_VERSION": version, "PROJECT": project})
    if sdk is not None:
        write_global_json(site_dir, sdk)  # before dotnet new, which resolves the SDK from site_dir too
    res = run(["dotnet", "new", "umbraco", "-n", project, "--friendly-name", admin["name"], "--email", admin["email"],
               "--password", admin["password"], "--development-database-type", "SQLite", "--debug:custom-hive", hive],
              cwd=site_dir, capture_output=True)
    if res.returncode:
        release_port(port)
        remove_tree(site_dir)
        raise SpawnError(f"dotnet new umbraco failed:\n{(res.stdout + res.stderr).strip()[-2000:]}")

    admin_file = site_dir / "admin.json"
    # Local throwaway site, so a plaintext password is fine; keep it private to the user anyway.
    admin_file.write_text(json.dumps(admin, indent=2), encoding="utf-8")
    if not WINDOWS:
        os.chmod(admin_file, 0o600)
    return Site(site_dir)


def _reserve_site(root, site_dir, port, env):
    """Pick (unless given) and claim a port, and create the site folder with its site.env, in one locked step.

    Picking and claiming under one registry lock is what gives concurrent spawns distinct ports. site.env is
    written here, not after `dotnet new`, because the registry drops claims whose folder has no site.env: a
    claim without one would vanish for every other spawn during the minutes `dotnet new` takes.

    :param root: the sites folder.
    :param site_dir: the new site's folder (must not exist yet).
    :param port: an explicit port, used as given; None to take the first free one.
    :param env: site.env values other than PORT and HOST.
    :returns: the port.
    :raises SpawnError: when the folder appeared meanwhile (a concurrent spawn with the same name).
    """
    with _registry_lock():
        port = port or free_port(root)
        site_dir.parent.mkdir(parents=True, exist_ok=True)
        try:
            site_dir.mkdir()  # not exist_ok: a same-named concurrent spawn must fail, not share the folder
        except FileExistsError:
            raise SpawnError(f"{site_dir} already exists.") from None
        (site_dir / "logs").mkdir()
        write_env(site_dir / "site.env", {"SITE_NAME": env["SITE_NAME"], "UMBRACO_VERSION": env["UMBRACO_VERSION"],
                                          "PORT": port, "HOST": f"https://localhost:{port}",
                                          "PROJECT": env["PROJECT"]})
        claim_port(port, site_dir)
    return port


def create_site(root, name=None, umbraco="latest", *, port=None, admin=None, packages=(), start=True):
    """Scaffold, build and (by default) start a site: the whole spawn in one call.

    :param root: the sites folder.
    :param name: the site folder name (see `scaffold`).
    :param umbraco: the Umbraco version request (see `scaffold`).
    :param port: the HTTPS port (see `scaffold`).
    :param admin: admin user overrides (see `scaffold`).
    :param packages: `(id, version or None)` pairs to add before building.
    :param start: start the site and wait for the unattended install.
    :returns: the `Site`.
    :raises SpawnError: when any step fails.
    """
    site = scaffold(root, name, umbraco, port=port, admin=admin)
    for package, version in packages:
        site.add_package(package, version)
    print("Building", flush=True)
    site.build()
    if start:
        site.start()
    return site


def _fail(msg):
    raise SpawnError(msg)
