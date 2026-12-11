"""The `umbraco-spawn-harness` command: create, start, stop, remove and list spawned sites."""
import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__
from .console import SpawnError, die, utf8_stdio
from .site import DEFAULT_ADMIN, Site, create_site, list_sites

EXAMPLES = """examples:
  umbraco-spawn-harness create --umbraco 17.0.1
  umbraco-spawn-harness create --umbraco 18 --name v18-smoke --package Umbraco.Forms
  umbraco-spawn-harness create --umbraco 19
  umbraco-spawn-harness list
  umbraco-spawn-harness stop v18-smoke
  umbraco-spawn-harness remove v18-smoke

Sites live in --root (default: $UMBRACO_SPAWN_ROOT, else ./sites).
"""


def parse_package(text):
    """Parse a `--package` value.

    :param text: `Id` or `Id@Version`.
    :returns: `(id, version or None)`.
    """
    package, _, version = text.partition("@")
    return package, version or None


def build_parser():
    """The argument parser for every subcommand.

    :returns: the `argparse.ArgumentParser`.
    """
    p = argparse.ArgumentParser(prog="umbraco-spawn-harness", formatter_class=argparse.RawDescriptionHelpFormatter,
                                description="Spawn throwaway Umbraco sites: unattended install, SQLite, admin user.",
                                epilog=EXAMPLES)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True, metavar="{create,start,stop,remove,list}")

    def with_root(s):
        s.add_argument("--root", default=os.environ.get("UMBRACO_SPAWN_ROOT") or "sites",
                       help="The sites folder. Default: $UMBRACO_SPAWN_ROOT, else ./sites")
        return s

    c = with_root(sub.add_parser("create", help="Scaffold, build and start a new site"))
    c.add_argument("-u", "--umbraco", default="latest",
                   help='Umbraco version: exact ("17.0.1", "18.1.0-rc"), major ("17" = latest stable 17.x) or "latest" '
                        "(the default)")
    c.add_argument("-n", "--name", help="Site folder name. Default: u<version>-<timestamp>")
    c.add_argument("-p", "--port", type=int, help="HTTPS port. Default: first free port from 44800")
    c.add_argument("--admin-email", default=DEFAULT_ADMIN["email"])
    c.add_argument("--admin-password", default=DEFAULT_ADMIN["password"])
    c.add_argument("--package", action="append", default=[], type=parse_package, metavar="ID[@VERSION]",
                   help="Add a NuGet package before building (repeatable)")
    c.add_argument("--no-start", action="store_true", help="Build but don't start the site")
    c.add_argument("--json", action="store_true", help="Print the site's details as JSON when done")

    for verb, text in (("start", "Start a site and wait until Umbraco is running"), ("stop", "Stop a site"),
                       ("remove", "Stop a site and delete its folder")):
        with_root(sub.add_parser(verb, help=text)).add_argument("name")
    with_root(sub.add_parser("list", help="List sites and whether they are running"))
    return p


def describe(site):
    """A site's details for `create --json`.

    :param site: the `Site`.
    :returns: a JSON-serialisable dict.
    """
    return {"name": site.name, "dir": str(site.dir), "host": site.host, "port": site.port,
            "umbracoVersion": site.umbraco_version, "admin": site.admin()}


def run_command(a):
    """Run one parsed command.

    :param a: the parsed arguments.
    :raises SpawnError: when the command fails.
    """
    root = Path(a.root)
    if a.command == "create":
        site = create_site(root, a.name, a.umbraco, port=a.port, packages=a.package, start=not a.no_start,
                           admin={"email": a.admin_email, "password": a.admin_password})
        if a.json:
            print(json.dumps(describe(site), indent=2))
        else:
            print(f"\nReady: {site.host}/umbraco  ({a.admin_email} / {a.admin_password}), Umbraco {site.umbraco_version}")
    elif a.command == "list":
        for s in list_sites(root):
            print(f"{s.name:<40} umbraco {s.umbraco_version:<14} {s.host:<26} {'running' if s.is_running() else 'stopped'}")
    else:
        site = Site(root / a.name)
        {"start": site.start, "stop": site.stop, "remove": site.remove}[a.command]()


def main(argv=None):
    """Entry point for the `umbraco-spawn-harness` command.

    :param argv: the arguments (default: sys.argv[1:]).
    :raises SystemExit: with 1 when the command fails.
    """
    utf8_stdio()
    a = build_parser().parse_args(argv)
    try:
        run_command(a)
    except SpawnError as e:
        die(str(e))
    except KeyboardInterrupt:
        sys.exit(130)
