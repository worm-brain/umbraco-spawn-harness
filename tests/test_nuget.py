import pytest

from umbraco_spawn_harness.nuget import resolve_umbraco_version, version_key


@pytest.mark.parametrize("want, expected", [
    pytest.param("17.0.1", "17.0.1", id="exact release"),
    pytest.param("18.1.0-rc", "18.1.0-rc", id="exact prerelease"),
    pytest.param("18.1.0-RC", "18.1.0-rc", id="exact, any case"),
    pytest.param("17", "17.7.0", id="major -> newest stable of that major"),
    pytest.param("18", "18.1.2", id="major skips newer prereleases"),
    pytest.param("latest", "18.1.2", id="latest -> newest stable overall"),
])
def test_resolve_umbraco_version_finds_matching_version(fake_nuget, want, expected):
    assert resolve_umbraco_version(want) == expected


@pytest.mark.parametrize("want", [
    pytest.param("17.0.9", id="unknown exact"),
    pytest.param("12", id="unknown major"),
])
def test_resolve_umbraco_version_returns_none_when_nothing_matches(fake_nuget, want):
    assert resolve_umbraco_version(want) is None


def test_version_key_orders_prereleases_numerically_and_before_the_release():
    versions = ["0.1.0", "0.1.0-alpha.10", "0.1.0-alpha.9", "0.1.0-rc.1"]

    ordered = sorted(versions, key=version_key)

    assert ordered == ["0.1.0-alpha.9", "0.1.0-alpha.10", "0.1.0-rc.1", "0.1.0"]
