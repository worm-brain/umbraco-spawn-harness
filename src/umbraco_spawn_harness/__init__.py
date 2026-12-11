"""umbraco-spawn-harness: spawn throwaway Umbraco sites of any version for testing.

    from umbraco_spawn_harness import create_site
    site = create_site("sites", "smoke", umbraco="17.0.1")   # scaffold + build + start (unattended, SQLite)
    me = site.admin_session().json("GET", "/user/current")   # Management API as the admin

Standard library only; runs on Windows, macOS and Linux with Python 3.9+ and .NET.
"""
from .console import WINDOWS, SpawnError, colour, die, heading, say, utf8_stdio, warn
from .files import read_env, write_env, write_text
from .nuget import nuget_global_packages, nuget_versions, resolve_umbraco_version, version_key
from .process import (kill_tree, pid_alive, port_bindable, port_in_use, port_owner_pids, remove_tree, run,
                      spawn_detached)
from .site import (DEFAULT_ADMIN, Site, cache_dir, claim_port, create_site, free_port, install_templates, list_sites,
                   release_port, scaffold)
from .web import INSECURE, Http, ManagementApi, get_text, pkce_pair, sign_in

__version__ = "0.2.1"

__all__ = [
    "DEFAULT_ADMIN", "INSECURE", "WINDOWS", "Http", "ManagementApi", "Site", "SpawnError", "cache_dir", "claim_port",
    "colour", "create_site", "die", "free_port", "get_text", "heading", "install_templates", "kill_tree", "list_sites",
    "nuget_global_packages", "nuget_versions", "pid_alive", "pkce_pair", "port_bindable", "port_in_use", "port_owner_pids",
    "read_env", "release_port", "remove_tree", "resolve_umbraco_version", "run", "say", "scaffold", "sign_in", "spawn_detached",
    "utf8_stdio", "version_key", "warn", "write_env", "write_text",
]
