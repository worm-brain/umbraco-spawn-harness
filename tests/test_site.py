import json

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


# --- .NET SDK check and global.json ---------------------------------------
class _Listed:
    """A fake `dotnet --list-sdks` result."""

    def __init__(self, stdout, returncode=0):
        self.stdout, self.returncode = stdout, returncode


@pytest.fixture
def sdks(monkeypatch):
    """Fake `dotnet --list-sdks`: call with the output to report."""
    def install(stdout, returncode=0):
        monkeypatch.setattr(site, "run", lambda cmd, **kw: _Listed(stdout, returncode))
    return install


@pytest.mark.parametrize("version, expected", [
    pytest.param("17.0.1", 10, id="17 -> .NET 10"),
    pytest.param("18.1.0-rc", 10, id="18 -> .NET 10"),
    pytest.param("19.0.0", 11, id="19 -> .NET 11"),
    pytest.param("20.0.0", None, id="unknown future major -> None"),
])
def test_sdk_major_for_maps_umbraco_majors_to_sdk_majors(version, expected):
    assert site.sdk_major_for(version) == expected


def test_installed_sdk_majors_parses_dotnet_list_sdks(sdks):
    sdks("8.0.428 [C:\\Program Files\\dotnet\\sdk]\n10.0.116 [C:\\Program Files\\dotnet\\sdk]\n"
         "11.0.101 [/usr/share/dotnet/sdk]\n")

    assert site.installed_sdk_majors() == {8, 10, 11}


def test_check_sdk_returns_the_major_when_it_is_installed(sdks):
    sdks("11.0.101 [/usr/share/dotnet/sdk]\n")

    assert site.check_sdk("19.0.0") == 11


def test_check_sdk_names_the_missing_sdk(sdks):
    sdks("10.0.116 [/usr/share/dotnet/sdk]\n")

    with pytest.raises(SpawnError, match=r"Umbraco 19\.0\.0 needs the \.NET 11 SDK"):
        site.check_sdk("19.0.0")


def test_check_sdk_skips_unknown_future_majors(sdks):
    sdks("", returncode=1)

    assert site.check_sdk("20.0.0") is None


def test_scaffold_fails_before_creating_the_site_when_the_sdk_is_missing(tmp_path, fake_nuget, dotnet_installed,
                                                                           free_ports, sdks):
    sdks("8.0.428 [/usr/share/dotnet/sdk]\n")

    with pytest.raises(SpawnError, match=r"needs the \.NET 10 SDK"):
        scaffold(tmp_path, "s", "17.0.1")

    assert not (tmp_path / "s").exists()


def test_write_global_json_pins_the_sdk_major_with_latest_feature_roll_forward(tmp_path):
    site.write_global_json(tmp_path, 11)

    assert json.loads((tmp_path / "global.json").read_text(encoding="utf-8")) == {
        "sdk": {"version": "11.0.100", "rollForward": "latestFeature"}}
