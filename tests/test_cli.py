import pytest

from umbraco_spawn_harness.cli import build_parser, main


def test_create_takes_the_umbraco_version_as_a_parameter():
    args = build_parser().parse_args(["create", "--umbraco", "18.1.2"])

    assert args.umbraco == "18.1.2"


def test_create_defaults_to_the_latest_umbraco():
    args = build_parser().parse_args(["create"])

    assert args.umbraco == "latest"


def test_package_option_splits_id_and_version():
    args = build_parser().parse_args(["create", "--package", "Umbraco.Forms@17.1.0", "--package", "Our.Thing"])

    assert args.package == [("Umbraco.Forms", "17.1.0"), ("Our.Thing", None)]


def test_main_reports_a_missing_site_as_an_error_and_exits_1(tmp_path, capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["start", "nope", "--root", str(tmp_path)])

    assert (exit_info.value.code, "error: No site at" in capsys.readouterr().err) == (1, True)
