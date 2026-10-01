"""Console output and the harness's one error type."""
import os
import sys

WINDOWS = os.name == "nt"


class SpawnError(Exception):
    """A step failed in a way the caller can report as a one-line message (no traceback needed).

    Library code raises this instead of exiting, so a consumer can decide what a failure means.
    The `umbraco-spawn-harness` command prints it as `error: <message>` and exits 1.
    """


def utf8_stdio():
    """Make stdout/stderr UTF-8 so non-ASCII content (and emoji) prints on any platform.

    On Windows, piped output otherwise uses the ANSI code page and raises UnicodeEncodeError on emoji.
    Also switches on ANSI colour handling in older Windows consoles.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if WINDOWS:
        os.system("")  # enables virtual-terminal (ANSI) processing for this console


def colour(code, text, stream):
    """Wrap text in an ANSI colour code when the stream is a terminal.

    :param code: the SGR code, e.g. `1;36`.
    :param text: the text to colour.
    :param stream: the stream it will be written to.
    :returns: the (possibly) coloured text.
    """
    return f"\033[{code}m{text}\033[0m" if stream.isatty() else text


def say(msg):
    """Print a progress line (`==> msg`)."""
    print(f"{colour('1;36', '==>', sys.stdout)} {msg}", flush=True)


def heading(msg):
    """Print a section heading (`### msg`)."""
    print("\n" + colour("1;35", f"### {msg}", sys.stdout), flush=True)


def warn(msg):
    """Print a warning to stderr."""
    print(f"{colour('1;33', 'warn:', sys.stderr)} {msg}", file=sys.stderr, flush=True)


def die(msg, code=1):
    """Print an error to stderr and exit. For scripts; library code raises `SpawnError` instead.

    :param msg: the error message.
    :param code: the process exit code (default 1).
    :raises SystemExit: always.
    """
    print(f"{colour('1;31', 'error:', sys.stderr)} {msg}", file=sys.stderr, flush=True)
    raise SystemExit(code)
