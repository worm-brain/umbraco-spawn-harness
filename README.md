# umbraco-spawn-harness

Spawn a throwaway Umbraco site of any version for testing, on Windows, macOS or Linux:

1. `dotnet new umbraco` from the exact `Umbraco.Templates` version you ask for
2. a local SQLite database
3. an unattended install with an admin user
4. built, started in the background, and waited on until Umbraco reports `Run`

Each project then layers what it needs on top: an API user, a package under test, fixture content.

Standard library only. Needs Python 3.9+, the .NET SDK for the Umbraco version you spawn (.NET 10 for
Umbraco 17 and 18, .NET 11 for Umbraco 19), and [`uv`](https://docs.astral.sh/uv/) to install it. `scaffold` checks
that SDK is installed before it writes anything, and pins it with a `global.json` in the site folder so a
`global.json` in your repo can't pick a different one.

**Versions:** Umbraco 17, 18 and 19 are supported. 14-16 are best effort. Older versions are out of scope (no Management API,
so `admin_session()` can't work).

## Command line

```bash
uvx --from git+https://github.com/worm-brain/umbraco-spawn-harness@v0.2.1 umbraco-spawn-harness create --umbraco 17.0.1
```

| Command | Does |
|---|---|
| `create [--umbraco <ver>] [--name <n>] [--port <p>] [--package Id[@Ver]]... [--no-start] [--json]` | scaffold, build and start a site |
| `start <name>` / `stop <name>` | start (and wait for `Run`) / stop a site |
| `remove <name>` | stop it and delete its folder |
| `list` | every site and whether it's running |

`--umbraco` takes an exact version (`17.0.1`, `18.1.2`, `19.0.0`, `18.1.0-rc`), a major (`17` = newest stable 17.x) or
`latest` (the default). Every command takes `--root <folder>` (default `$UMBRACO_SPAWN_ROOT`, else `./sites`).
The admin is `admin@example.com` / `Password1234!` unless you pass `--admin-email` / `--admin-password`.

## Library

Pin a tag in your script's inline metadata ([PEP 723](https://peps.python.org/pep-0723/)) and run it with `uv run`:

```python
# /// script
# requires-python = ">=3.9"
# dependencies = ["umbraco-spawn-harness @ git+https://github.com/worm-brain/umbraco-spawn-harness@v0.2.1"]
# ///
from umbraco_spawn_harness import scaffold

site = scaffold("sites", "my-test", umbraco="18.1.2")   # checks everything, then dotnet new umbraco
site.add_package("Our.Umbraco.Thing", "1.2.0")         # optional, before the build
site.build()
site.start()                                            # first start runs the unattended install

api = site.admin_session()                              # Management API, signed in as the admin
me = api.json("GET", "/user/current")
```

`admin_session()` (and `sign_in`) picks the sign-in each version needs: on Umbraco 19+ the backoffice login cookie
is the session, so `api.token` is `None` and no `Authorization` header is sent; on 14-18 it runs the backoffice's
PKCE flow and sends a Bearer token.

`create_site(root, name, umbraco, packages=[...])` does scaffold + build + start in one call. Or put the dependency
in a `pyproject.toml` (`[tool.uv] package = false`) when several scripts share it.

Failures raise `SpawnError` with a one-line message; the command prints it as `error: ...` and exits 1.

## A site's folder

```
<root>/<name>/
  global.json    pins the .NET SDK major the Umbraco version needs
  site.env       SITE_NAME, UMBRACO_VERSION, PORT, HOST, PROJECT (KEY=value, bash-sourceable)
  admin.json     the admin user's name, email and password
  UmbracoSite/   the Umbraco project; SQLite database in umbraco/Data
  site.pid       the running server's process id
  logs/          build.log, site.log
```

Those files belong to this package. Write your own layer's files next to them (e.g. `api-user.json`) rather
than adding keys to these.

## Shared per-user cache

Template installs (one per Umbraco version, never touching your global `dotnet new` templates) and a port
registry live in `%LOCALAPPDATA%\umbraco-spawn-harness` (Windows), `~/Library/Caches/umbraco-spawn-harness`
(macOS) or `~/.cache/umbraco-spawn-harness` (Linux). Override with `UMBRACO_SPAWN_HARNESS_CACHE`. Because of the
registry, sites in different projects never pick the same port, even while one is stopped. Picking and claiming
a port happens under a lock file (`ports.lock`) in that folder, so spawns started at the same moment get distinct
ports; a port something else is listening on, or that the OS won't let us bind, is skipped.

## Developing

```bash
uv run --group dev pytest                                     # unit tests (no network, no dotnet)
uv run scripts/smoke.py --umbraco 17 --umbraco 19             # live: spawn, sign in as admin, remove
```

To try a local change from a consuming project: `uv run --with-editable ../umbraco-spawn-harness <script>`.

Release: bump `version` in `pyproject.toml` and `__version__`, then tag `vX.Y.Z` and push the tag. Consumers pin
tags, so never move one.
