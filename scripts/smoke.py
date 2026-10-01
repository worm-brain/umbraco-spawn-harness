#!/usr/bin/env python3
"""smoke.py - the live end-to-end check: spawn a site, sign in as the admin, remove it.

  uv run scripts/smoke.py --umbraco 17.0.1 [--umbraco 18 ...] [--keep]

Exits 1 when any version fails. Sites go in a temp folder; --keep leaves them there (and running).
"""
import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from umbraco_spawn_harness import SpawnError, create_site, heading, say, utf8_stdio, warn  # noqa: E402


def smoke(root, version):
    """Spawn one version and check the admin can call the Management API.

    :param root: the sites folder.
    :param version: the Umbraco version request.
    :returns: the site.
    :raises SpawnError: when any step fails.
    """
    site = create_site(root, f"smoke-{version}", version)
    me = site.admin_session().json("GET", "/user/current")
    say(f"Umbraco {site.umbraco_version} at {site.host}: signed in as {me['email']}")
    return site


def main():
    utf8_stdio()
    p = argparse.ArgumentParser(prog="smoke.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--umbraco", action="append", required=True, help="Version to spawn (repeatable)")
    p.add_argument("--keep", action="store_true", help="Leave the sites running in their temp folder")
    a = p.parse_args()

    root = Path(tempfile.mkdtemp(prefix="umbraco-spawn-smoke-"))
    failed = []
    for version in a.umbraco:
        heading(f"Umbraco {version}")
        site = None
        try:
            site = smoke(root, version)
        except SpawnError as e:
            warn(f"{version}: {e}")
            failed.append(version)
        finally:
            if site and not a.keep:
                site.remove()
    print(f"\n{len(a.umbraco) - len(failed)}/{len(a.umbraco)} passed" + (f" (kept in {root})" if a.keep else ""))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
