import json
import shutil
import socket
import threading
import time

import pytest

from umbraco_spawn_harness import site
from umbraco_spawn_harness.console import SpawnError
from umbraco_spawn_harness.files import read_env, write_env
from umbraco_spawn_harness.process import file_lock, port_bindable
from umbraco_spawn_harness.site import Site, _reserve_site, claim_port, free_port, release_port

SITE_ENV = {"SITE_NAME": "s", "UMBRACO_VERSION": "17.0.1", "PROJECT": "UmbracoSite"}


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


def test_free_port_skips_a_port_something_is_listening_on(monkeypatch, free_ports):
    monkeypatch.setattr(site, "port_in_use", lambda port: port == 44800)

    assert free_port() == 44801


def test_release_port_makes_the_port_available_again(tmp_path, free_ports):
    claim_port(44800, make_site_dir(tmp_path / "a", 44800))

    release_port(44800)

    assert free_port() == 44800


def test_free_port_skips_a_port_that_cannot_be_bound(monkeypatch, free_ports):
    monkeypatch.setattr(site, "port_bindable", lambda port: port != 44800)  # e.g. an OS-reserved range

    assert free_port() == 44801


def test_port_bindable_is_false_for_a_port_another_socket_holds():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as held:
        held.bind(("127.0.0.1", 0))  # an OS-chosen free port, so no clash with anything else running
        held.listen()

        assert not port_bindable(held.getsockname()[1])


def test_reserve_site_claims_the_port_and_writes_site_env(tmp_path, free_ports):
    port = _reserve_site(tmp_path, tmp_path / "s", None, SITE_ENV)

    assert (port, read_env(tmp_path / "s" / "site.env")["PORT"]) == (44800, "44800")


def test_reserve_site_keeps_an_explicit_port_as_given(tmp_path, free_ports):
    claim_port(44800, make_site_dir(tmp_path / "other", 44800))

    assert _reserve_site(tmp_path, tmp_path / "s", 44800, SITE_ENV) == 44800


def test_reserve_site_refuses_a_folder_that_appeared_meanwhile(tmp_path, free_ports):
    (tmp_path / "s").mkdir()

    with pytest.raises(SpawnError, match="already exists"):
        _reserve_site(tmp_path, tmp_path / "s", None, SITE_ENV)


def test_concurrent_reservations_get_distinct_ports(tmp_path, monkeypatch, free_ports):
    # A slow probe widens the window between picking and claiming, where unlocked spawns all chose 44800.
    monkeypatch.setattr(site, "port_in_use", lambda port: time.sleep(0.02) or False)
    ports, errors = [], []

    def spawn(i):
        try:
            ports.append(_reserve_site(tmp_path / f"project{i}", tmp_path / f"project{i}" / "s", None, SITE_ENV))
        except Exception as e:  # surfaced by the assertion below
            errors.append(e)

    threads = [threading.Thread(target=spawn, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert (errors, sorted(ports)) == ([], list(range(44800, 44806)))


def test_file_lock_times_out_while_another_holder_has_it(tmp_path):
    with file_lock(tmp_path / "x.lock"):
        with pytest.raises(SpawnError, match="Timed out"):
            with file_lock(tmp_path / "x.lock", timeout=0.2):
                pass


def registry_on_disk(cache):
    """The raw ports.json, unfiltered, as `{port: folder}`."""
    return {int(k): v for k, v in json.loads((cache / "ports.json").read_text(encoding="utf-8")).items()}


def test_release_port_drops_the_entry_after_the_site_folder_was_deleted(tmp_path, isolated_cache, free_ports):
    claim_port(44800, make_site_dir(tmp_path / "a", 44800))
    shutil.rmtree(tmp_path / "a")

    release_port(44800)

    assert 44800 not in registry_on_disk(isolated_cache)


def test_site_remove_drops_its_entry_from_the_registry(tmp_path, isolated_cache, monkeypatch, free_ports):
    claim_port(44800, make_site_dir(tmp_path / "a", 44800))
    monkeypatch.setattr(Site, "stop", lambda self: None)  # nothing is running

    Site(tmp_path / "a").remove()

    assert 44800 not in registry_on_disk(isolated_cache)
