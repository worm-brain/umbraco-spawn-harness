"""Shared fixtures: an isolated per-user cache and a stand-in for nuget.org."""
import pytest

from umbraco_spawn_harness import nuget, site

# A slice of the real Umbraco.Templates index, lower-cased as nuget.org stores it.
TEMPLATE_VERSIONS = ["17.0.0-rc1", "17.0.0", "17.0.1", "17.7.0", "18.0.0", "18.1.0-rc", "18.1.2", "18.2.0-rc"]


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    """Point the shared cache (port registry, template hives) at a temp folder for every test."""
    cache = tmp_path / "cache"
    monkeypatch.setenv("UMBRACO_SPAWN_HARNESS_CACHE", str(cache))
    return cache


@pytest.fixture
def fake_nuget(monkeypatch):
    """Answer Umbraco.Templates lookups from TEMPLATE_VERSIONS instead of nuget.org."""
    monkeypatch.setattr(nuget, "nuget_versions", lambda package: list(TEMPLATE_VERSIONS))


@pytest.fixture
def free_ports(monkeypatch):
    """Report every port as free, so tests don't depend on what this machine is running."""
    monkeypatch.setattr(site, "port_in_use", lambda port: False)
    monkeypatch.setattr(site, "port_bindable", lambda port: True)
