"""NuGet version lookups and ordering, without `jq` or `sort -V`."""
import json
import os
import re
import urllib.request
from pathlib import Path

from .process import run


def version_key(v):
    """Sort key for NuGet/SemVer versions: numeric parts numerically, and a release after its prereleases.

    `0.1.0-alpha.9 < 0.1.0-alpha.10 < 0.1.0`, which plain string sorting gets wrong.

    :param v: a version string such as `17.7.0` or `0.1.0-alpha.13`.
    :returns: a tuple that orders versions correctly.
    """
    core, _, pre = v.split("+", 1)[0].partition("-")
    nums = tuple(int(x) if x.isdigit() else 0 for x in core.split("."))
    if not pre:
        return nums, (1,)
    return nums, (0, tuple((0, int(p), "") if p.isdigit() else (1, 0, p.lower()) for p in pre.split(".")))


def nuget_versions(package):
    """Every published version of a package, from the nuget.org flat-container index.

    :param package: the package id (any case).
    :returns: a list of version strings (lower-case, as nuget.org stores them).
    :raises urllib.error.URLError: when nuget.org can't be reached.
    """
    url = f"https://api.nuget.org/v3-flatcontainer/{package.lower()}/index.json"
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.loads(r.read())["versions"]


def resolve_umbraco_version(want):
    """Resolve an Umbraco version request against Umbraco.Templates on nuget.org.

    :param want: `latest` (newest stable release), a major (`17`: its newest stable release) or an exact
        version, prereleases included (`17.0.1`, `18.1.2`, `18.1.0-rc`).
    :returns: the exact version, or None when nothing on nuget.org matches.
    :raises urllib.error.URLError: when nuget.org can't be reached.
    """
    versions = nuget_versions("umbraco.templates")
    stable = [v for v in versions if re.fullmatch(r"\d+\.\d+\.\d+", v)]
    want = str(want).strip().lower()
    if want == "latest":
        return max(stable, key=version_key, default=None)
    if "." in want:
        return want if want in versions else None
    return max((v for v in stable if v.split(".")[0] == want), key=version_key, default=None)


def nuget_global_packages():
    """The NuGet global-packages folder (`~/.nuget/packages` unless NUGET_PACKAGES or config moves it).

    :returns: the folder as a Path.
    """
    res = run(["dotnet", "nuget", "locals", "global-packages", "--list"], capture_output=True)
    m = re.search(r"global-packages:\s*(.+)", res.stdout or "")
    if res.returncode == 0 and m:
        return Path(m.group(1).strip())
    return Path(os.environ.get("NUGET_PACKAGES") or Path.home() / ".nuget" / "packages")
