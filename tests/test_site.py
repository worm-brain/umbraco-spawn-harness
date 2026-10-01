import pytest

from umbraco_spawn_harness import site
from umbraco_spawn_harness.console import SpawnError
from umbraco_spawn_harness.site import Site, scaffold


@pytest.fixture
def dotnet_installed(monkeypatch):
    """Pretend dotnet is on PATH (the checks under test run before dotnet is ever invoked)."""
    monkeypatch.setattr(site.shutil, "which", lambda tool: f"/usr/bin/{tool}")


def test_site_raises_when_the_folder_has_no_site_env(tmp_path):
    with pytest.raises(SpawnError, match="No site at"):
        Site(tmp_path)


def test_scaffold_rejects_an_unknown_version_without_creating_the_site(tmp_path, fake_nuget, dotnet_installed):
    with pytest.raises(SpawnError, match="No Umbraco.Templates version matching '17.0.9'"):
        scaffold(tmp_path, "s", "17.0.9")

    assert not (tmp_path / "s").exists()


def test_scaffold_rejects_an_invalid_site_name(tmp_path, fake_nuget, dotnet_installed):
    with pytest.raises(SpawnError, match="Site name may only contain"):
        scaffold(tmp_path, "bad name", "17.0.1")


def test_scaffold_refuses_to_overwrite_an_existing_folder(tmp_path, fake_nuget, dotnet_installed):
    (tmp_path / "taken").mkdir()

    with pytest.raises(SpawnError, match="already exists"):
        scaffold(tmp_path, "taken", "17.0.1")


def test_scaffold_fails_clearly_when_dotnet_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(site.shutil, "which", lambda tool: None)

    with pytest.raises(SpawnError, match="'dotnet' is required"):
        scaffold(tmp_path, "s", "17.0.1")
