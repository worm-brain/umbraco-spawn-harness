from umbraco_spawn_harness.files import read_env, write_env


def test_env_file_round_trips_values_with_spaces_quotes_and_blanks(tmp_path):
    values = {"HOST": "https://localhost:44800", "PATH_WITH_SPACE": "C:/Program Files/x", "QUOTE": "it's", "EMPTY": ""}
    path = tmp_path / "site.env"

    write_env(path, values)

    assert read_env(path) == values
