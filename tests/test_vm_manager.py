"""TC-VM: virtual machine creation from interactive input and config files."""

import json
import os
import time

import pytest

from cms.runner import CommandError
from cms.validators import ValidationError
from cms.vm_manager import VMRecord, config_from_dict, load_config_file, parse_config_text
from conftest import requires_qemu

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---------------------------------------------------------------- configuration
def test_tc_vm01_interactive_input_with_aliases():
    cfg = config_from_dict({"name": "lab", "cpu": "1", "ram": "512M", "disk_gb": "4G"})
    assert (cfg.name, cfg.cpus, cfg.memory_mb, cfg.disk_gb) == ("lab", 1, 512, 4)
    assert cfg.display == "window" and cfg.accel == "auto" and cfg.start is False


def test_tc_vm02_missing_fields_are_reported():
    with pytest.raises(ValidationError, match="cpus, memory"):
        config_from_dict({"name": "lab", "disk": 5})


def test_tc_vm03_unknown_setting_is_rejected():
    with pytest.raises(ValidationError, match="Unknown setting 'gpu'"):
        config_from_dict({"name": "lab", "cpus": 1, "memory": 512, "disk": 5, "gpu": 1})


def test_tc_vm04_bad_display_and_missing_iso():
    base = {"name": "lab", "cpus": 1, "memory": 512, "disk": 5}
    with pytest.raises(ValidationError, match="Display"):
        config_from_dict({**base, "display": "hologram"})
    with pytest.raises(ValidationError, match="ISO file not found"):
        config_from_dict({**base, "iso": "/no/such/file.iso"})


def test_tc_vm05_sample_json_config_file():
    configs = load_config_file(os.path.join(PROJECT, "configs", "sample_vms.json"))
    assert [c.name for c in configs] == ["web-server", "db-server"]
    assert configs[0].memory_mb == 2048 and configs[1].disk_gb == 10


def test_tc_vm06_yaml_config():
    pytest.importorskip("yaml")
    configs = parse_config_text("name: y1\ncpus: 1\nmemory: 1G\ndisk: 2G\nstart: yes\n", "vm.yaml")
    assert configs[0].memory_mb == 1024 and configs[0].start is True


def test_tc_vm07_malformed_json_reports_line():
    with pytest.raises(ValidationError, match="line 1"):
        parse_config_text('{"name": "x", cpus: 1}', "bad.json")


def test_tc_vm08_duplicate_names_in_file():
    text = json.dumps([{"name": "a", "cpus": 1, "memory": 256, "disk": 1}] * 2)
    with pytest.raises(ValidationError, match="more than once"):
        parse_config_text(text)


def test_tc_vm09_invalid_example_file_names_the_problem():
    with pytest.raises(ValidationError, match="VM name 'bad vm' is not valid"):
        load_config_file(os.path.join(PROJECT, "configs", "invalid_example.json"))


def test_tc_vm10_config_file_not_found():
    with pytest.raises(ValidationError, match="not found"):
        load_config_file("/no/such/config.json")


# ------------------------------------------------------------- command building
def test_tc_vm11_qemu_command_line(vms, monkeypatch):
    monkeypatch.setattr("cms.vm_manager.qemu_system", lambda: "qemu-system-x86_64")
    monkeypatch.setattr("cms.vm_manager.kvm_available", lambda: False)
    rec = VMRecord(name="lab", cpus=2, memory_mb=1024, disk_gb=5, disk_path="/d/lab.qcow2",
                   iso="/i/a.iso", display="vnc", vnc_display=3)
    cmd = vms.build_command(rec)
    joined = " ".join(cmd)
    assert "-smp 2" in joined and "-m 1024" in joined and "-machine pc,accel=tcg" in joined
    assert "-cdrom /i/a.iso" in joined and "-vnc 127.0.0.1:3" in joined


def test_tc_vm12_kvm_requested_but_unavailable(vms, monkeypatch):
    monkeypatch.setattr("cms.vm_manager.kvm_available", lambda: False)
    with pytest.raises(ValidationError, match="KVM"):
        vms._resolve_accel("kvm")


# --------------------------------------------------------------- real QEMU runs
@requires_qemu
def test_tc_vm13_create_vm_creates_qcow2_disk(vms):
    vm = vms.create_vm(config_from_dict({"name": "t1", "cpus": 1, "memory": 256, "disk": 2, "display": "headless"}))
    assert vm["status"] == "stopped" and os.path.exists(vm["disk_path"])
    info = vms.disk_info("t1")
    assert info["format"] == "qcow2" and info["virtual-size"] == 2 * 1024 ** 3


@requires_qemu
def test_tc_vm14_duplicate_vm_name_rejected(vms):
    cfg = config_from_dict({"name": "dup", "cpus": 1, "memory": 256, "disk": 1})
    vms.create_vm(cfg)
    with pytest.raises(ValidationError, match="already exists"):
        vms.create_vm(cfg)


@requires_qemu
def test_tc_vm15_start_and_stop_vm(vms):
    vms.create_vm(config_from_dict({"name": "run1", "cpus": 1, "memory": 256, "disk": 1, "display": "headless"}))
    vm = vms.start_vm("run1")
    assert vm["status"] == "running" and vm["pid"]
    time.sleep(1)
    assert vms.get_vm("run1")["status"] == "running"
    with pytest.raises(ValidationError, match="already running"):
        vms.start_vm("run1")
    with pytest.raises(ValidationError, match="Stop 'run1' before deleting"):
        vms.delete_vm("run1")
    assert vms.stop_vm("run1")["status"] == "stopped"


@requires_qemu
def test_tc_vm16_create_from_config_and_delete(vms):
    created = vms.create_from_configs(load_config_file(os.path.join(PROJECT, "configs", "sample_vms.json")))
    assert len(created) == 2 and len(vms.list_vms()) == 2
    path = created[0]["disk_path"]
    vms.delete_vm("web-server")
    assert not os.path.exists(path) and [v["name"] for v in vms.list_vms()] == ["db-server"]


@requires_qemu
def test_tc_vm17_missing_disk_is_reported_on_start(vms):
    vm = vms.create_vm(config_from_dict({"name": "lost", "cpus": 1, "memory": 256, "disk": 1, "display": "headless"}))
    os.remove(vm["disk_path"])
    with pytest.raises(ValidationError, match="disk .* is missing"):
        vms.start_vm("lost")


def test_tc_vm18_unknown_vm_operations(vms):
    for op in (vms.start_vm, vms.stop_vm, vms.delete_vm, vms.get_vm):
        with pytest.raises(ValidationError, match="no VM named"):
            op("ghost")


def test_tc_vm19_missing_qemu_gives_clear_error(vms, monkeypatch):
    monkeypatch.setattr("cms.vm_manager.find_tool", lambda name: None)
    with pytest.raises(CommandError, match="qemu-img was not found"):
        vms.create_vm(config_from_dict({"name": "x", "cpus": 1, "memory": 256, "disk": 1}))


def test_tc_vm20_corrupt_registry_is_recovered(vms):
    with open(vms.registry_path, "w") as fh:
        fh.write("{not json")
    assert vms.list_vms() == []
    assert os.path.exists(vms.registry_path + ".corrupt")
