"""Enable the test-only network guard in Python subprocesses when requested."""
import os

if os.environ.get('OLAF_OFFLINE_TEST_GUARD') == '1':
    import offline_network_guard
    offline_network_guard.install()
