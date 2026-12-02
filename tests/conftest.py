import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cms import docker_manager, runner  # noqa: E402
from cms.vm_manager import VMManager, find_tool  # noqa: E402

HAS_QEMU = bool(find_tool("qemu-img") and find_tool("qemu-system-x86_64"))
HAS_DOCKER = docker_manager.status()["available"]

requires_qemu = pytest.mark.skipif(not HAS_QEMU, reason="QEMU is not installed")
requires_docker = pytest.mark.skipif(not HAS_DOCKER, reason="Docker daemon is not running")


@pytest.fixture
def data_dir(tmp_path):
    return str(tmp_path / "data")


@pytest.fixture
def vms(data_dir):
    manager = VMManager(data_dir)
    yield manager
    for vm in manager.list_vms():  # never leave QEMU processes behind
        if vm["status"] == "running":
            manager.stop_vm(vm["name"])


class FakeProc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


@pytest.fixture
def fake_docker(monkeypatch):
    """Replace runner.run for docker calls. Register outputs by sub-command."""
    responses = {}
    calls = []

    def fake_run(cmd, timeout=120, check=True, input_text=None):
        calls.append(cmd)
        key = cmd[1] if len(cmd) > 1 else ""
        out = responses.get(key, FakeProc())
        if isinstance(out, Exception):
            raise out
        return out

    monkeypatch.setattr(runner, "run", fake_run)
    fake_run.responses = responses
    fake_run.calls = calls
    return fake_run
