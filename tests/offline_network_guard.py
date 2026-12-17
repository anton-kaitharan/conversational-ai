"""Opt-in pytest guard: allow only literal loopback network destinations.

Invoke via ``-p offline_network_guard`` with tests on PYTHONPATH. This guards
Python socket APIs in the pytest process; it is not an OS firewall and is not
inherited by arbitrary subprocesses or native libraries that bypass Python.
"""
import ipaddress
import socket

_original_connect = socket.socket.connect
_original_connect_ex = socket.socket.connect_ex
_original_sendto = socket.socket.sendto
_original_getaddrinfo = socket.getaddrinfo
_installed = False


def _check(address):
    if not isinstance(address, tuple) or not address:
        raise PermissionError('Offline guard rejected network destination')
    host = address[0]
    if not isinstance(host, str):
        raise PermissionError('Offline guard rejected network destination')
    if host.lower() == 'localhost':
        return
    try:
        if ipaddress.ip_address(host.split('%', 1)[0]).is_loopback:
            return
    except ValueError:
        pass
    raise PermissionError('Offline guard rejected network destination')


def connect(sock, address):
    _check(address)
    return _original_connect(sock, address)


def connect_ex(sock, address):
    _check(address)
    return _original_connect_ex(sock, address)


def sendto(sock, data, *args):
    if not args:
        raise PermissionError('Offline guard rejected network destination')
    _check(args[-1])
    return _original_sendto(sock, data, *args)


def getaddrinfo(host, *args, **kwargs):
    _check((host, 0))
    return _original_getaddrinfo(host, *args, **kwargs)


def install():
    global _installed
    if _installed:
        return
    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.socket.sendto = sendto
    socket.getaddrinfo = getaddrinfo
    _installed = True


def pytest_configure(config):
    install()


def pytest_unconfigure(config):
    global _installed
    socket.socket.connect = _original_connect
    socket.socket.connect_ex = _original_connect_ex
    socket.socket.sendto = _original_sendto
    socket.getaddrinfo = _original_getaddrinfo
    _installed = False
