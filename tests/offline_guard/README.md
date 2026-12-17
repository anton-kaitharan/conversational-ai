# Offline pytest network guard

Run guarded tests in PowerShell from the repository root:

```powershell
$env:OLAF_OFFLINE_TEST_GUARD = '1'
$env:PYTHONPATH = "$PWD\tests\offline_guard;$PWD\tests;$PWD\src"
uv run --no-sync pytest --import-mode=importlib -p offline_network_guard -q tests
```

The pytest process and Python subprocesses that inherit these environment
variables load `sitecustomize` and reject non-loopback destinations before
Python `socket.connect`, `connect_ex`, `sendto`, or `getaddrinfo`. Only literal
loopback IP addresses and `localhost` are allowed. Regression tests patch the
underlying functions and demonstrate rejection without contacting a provider.

This is a test aid, not an operating system firewall. It does not constrain
non-Python subprocesses, native code that bypasses Python socket APIs,
subprocesses that discard the environment, already-open inherited sockets,
or trusted test code that replaces the guard. Do not use it as a production
security boundary. The extra `sitecustomize` path and environment variable are
required for Python subprocess coverage; `-p` alone covers pytest's process.
