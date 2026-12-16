"""Live provider execution remains disabled pending explicit acceptance."""
from urllib.parse import urlsplit


def require_loopback(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', '::1', 'localhost'):
        raise RuntimeError('Live provider requests are disabled; only loopback test fixtures are allowed')
