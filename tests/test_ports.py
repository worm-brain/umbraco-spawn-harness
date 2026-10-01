from umbraco_spawn_harness import site
from umbraco_spawn_harness.files import write_env
from umbraco_spawn_harness.site import claim_port, free_port, release_port


def make_site_dir(path, port):
    """A minimal site folder: just the site.env a Site needs."""
    path.mkdir(parents=True)
    write_env(path / "site.env", {"SITE_NAME": path.name, "UMBRACO_VERSION": "17.0.1", "PORT": port,
                                  "HOST": f"https://localhost:{port}", "PROJECT": "UmbracoSite"})
    return path


def test_free_port_skips_a_port_claimed_by_a_site_in_another_project(tmp_path, free_ports):
    claim_port(44800, make_site_dir(tmp_path / "other-project" / "a", 44800))

    assert free_port(tmp_path / "this-project") == 44801


def test_free_port_skips_a_port_used_by_a_site_in_its_own_root(tmp_path, free_ports):
    root = tmp_path / "sites"
    make_site_dir(root / "legacy", 44800)  # made before the registry existed: not claimed

    assert free_port(root) == 44801


def test_free_port_reuses_a_port_whose_site_folder_was_deleted(tmp_path, free_ports):
    claim_port(44800, tmp_path / "gone")  # no site.env there

    assert free_port() == 44800


def test_free_port_skips_a_port_something_is_listening_on(monkeypatch):
    monkeypatch.setattr(site, "port_in_use", lambda port: port == 44800)

    assert free_port() == 44801


def test_release_port_makes_the_port_available_again(tmp_path, free_ports):
    claim_port(44800, make_site_dir(tmp_path / "a", 44800))

    release_port(44800)

    assert free_port() == 44800
