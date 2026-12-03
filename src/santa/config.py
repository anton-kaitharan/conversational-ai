"""Small, dependency-free loader for the project-local .env file."""

from __future__ import annotations

import os
import re
from pathlib import Path


_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def load_dotenv(path: Path | None = None) -> tuple[str, ...]:
    """Load simple dotenv assignments without overriding the process environment.

    Returns names only. Values (especially credentials) are never returned or logged.
    Supports blank/comment lines, ``export``, single/double quoted values, and
    unquoted inline comments preceded by whitespace. No shell expansion is performed.
    """

    source = Path(path) if path is not None else project_root() / ".env"
    try:
        lines = source.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return ()
    loaded: list[str] = []
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        name, separator, raw_value = line.partition("=")
        name = name.strip()
        if not separator or not _KEY.fullmatch(name):
            continue
        value = raw_value.strip()
        if value[:1] in {'"', "'"}:
            quote = value[0]
            end = 1
            escaped = False
            while end < len(value):
                char = value[end]
                if char == quote and not escaped:
                    break
                escaped = char == "\\" and not escaped
                if char != "\\":
                    escaped = False
                end += 1
            if end < len(value):
                value = value[1:end]
                if quote == '"':
                    value = value.replace('\\"', '"').replace('\\\\', '\\')
            else:
                value = re.split(r"\s+#", value, maxsplit=1)[0].strip(quote).rstrip()
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].rstrip()
        if name not in os.environ:
            os.environ[name] = value
            loaded.append(name)
    return tuple(loaded)
