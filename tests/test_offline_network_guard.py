"""Check rejection before the underlying network functions can run."""
import socket
import subprocess
import sys
from unittest.mock import patch

import pytest
import offline_network_guard as guard


@pytest.mark.parametrize('host', ['api.groq.com', 'api.fish.audio', '8.8.8.8', '192.168.1.2'])
def test_non_loopback_is_rejected_before_connect_or_dns(host):
    with patch.object(guard, '_original_connect') as connect, patch.object(guard, '_original_getaddrinfo') as dns:
        with pytest.raises(PermissionError): guard.connect(object(), (host, 443))
        with pytest.raises(PermissionError): guard.getaddrinfo(host, 443)
        connect.assert_not_called()
        dns.assert_not_called()


def test_loopback_is_allowed_by_guard():
    for host in ('127.0.0.1', '::1', 'localhost'):
        guard._check((host, 1234))


def test_guard_is_inherited_by_python_subprocess_when_enabled():
    code = ("import socket\n"
            "try: socket.getaddrinfo('api.groq.com', 443)\n"
            "except PermissionError: print('blocked')\n"
            "else: raise SystemExit('guard absent')\n")
    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == 'blocked'
