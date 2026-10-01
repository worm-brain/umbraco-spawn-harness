"""`KEY=value` env files and fixed-line-ending text writes."""
import shlex
from pathlib import Path


def read_env(path):
    """Read a `KEY=value` file (such as a site's site.env) written by `write_env`.

    :param path: the file to read.
    :returns: a dict of keys to (unquoted) values.
    """
    out = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            parts = shlex.split(value) if value.strip() else [""]
            out[key.strip()] = parts[0] if parts else ""
    return out


def write_env(path, values):
    """Write a `KEY=value` file. Values are shell-quoted, so the file can still be `source`d from bash.

    :param path: the file to write.
    :param values: a dict of keys to values (None becomes an empty value).
    """
    lines = [f"{k}={shlex.quote(str(v)) if v not in (None, '') else ''}" for k, v in values.items()]
    write_text(path, "\n".join(lines) + "\n")


def write_text(path, text, newline="\n"):
    """Write UTF-8 text with fixed line endings (Path.write_text only takes `newline` from Python 3.10).

    :param path: the file to write.
    :param text: the content.
    :param newline: the line ending to write (`\\n` by default, `\\r\\n` for .cmd files).
    """
    with open(path, "w", encoding="utf-8", newline=newline) as f:
        f.write(text)
