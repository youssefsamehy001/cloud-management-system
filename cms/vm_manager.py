"""QEMU virtual machine management.

A VM is made of:

* a disk image created with ``qemu-img create -f qcow2``;
* a record in ``<data_dir>/vms.json`` that stores its configuration;
* while running, a ``qemu-system-x86_64`` process whose PID is stored in the
  record.

VM settings can come from the interactive form/CLI (``config_from_dict``) or
from a JSON/YAML configuration file (``load_config_file``). Both paths go
through the same validation.
"""

from __future__ import annotations

import json
import os
import platform
import signal
import threading
import time
from dataclasses import asdict, dataclass, field

from . import runner, validators
from .runner import CommandError
from .validators import ValidationError

DISPLAY_MODES = ("window", "vnc", "headless")
ACCEL_MODES = ("auto", "kvm", "whpx", "tcg")
IS_WINDOWS = platform.system() == "Windows"


# --------------------------------------------------------------------------- #
# Locating QEMU
# --------------------------------------------------------------------------- #
def _windows_qemu_dirs() -> list[str]:
    dirs = []
    for env in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        base = os.environ.get(env)
        if base:
            dirs.append(os.path.join(base, "qemu"))
    dirs.append(r"C:\Program Files\qemu")
    return dirs


def find_tool(name: str) -> str | None:
    """Find a QEMU executable on PATH, or in the default Windows install folder."""
    found = runner.which(name)
    if found:
        return found
    if IS_WINDOWS:
        for d in _windows_qemu_dirs():
            candidate = os.path.join(d, name + ".exe")
            if os.path.isfile(candidate):
                return candidate
    return None


def qemu_img() -> str:
    path = find_tool("qemu-img")
    if not path:
        raise CommandError(
            "qemu-img was not found. Install QEMU and make sure it is on your PATH "
            "(on Windows the default folder C:\\Program Files\\qemu is detected automatically)."
        )
    return path


def qemu_system() -> str:
    path = find_tool("qemu-system-x86_64")
    if not path:
        raise CommandError(
            "qemu-system-x86_64 was not found. Install QEMU and make sure it is on your PATH."
        )
    return path


def kvm_available() -> bool:
    return platform.system() == "Linux" and os.access("/dev/kvm", os.R_OK | os.W_OK)


# --------------------------------------------------------------------------- #
# Process helpers (cross-platform)
# --------------------------------------------------------------------------- #
def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    if IS_WINDOWS:
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        return bool(ok) and code.value == STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A zombie (exited but not yet reaped) still answers kill(0); check /proc.
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii") as fh:
            return fh.read().split(")")[-1].split()[0] != "Z"
    except OSError:
        return True


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
@dataclass
class VMConfig:
    name: str
    cpus: int
    memory_mb: int
    disk_gb: int
    iso: str | None = None
    display: str = "window"
    accel: str = "auto"
    start: bool = False


_KEY_ALIASES = {
    "cpu": "cpus", "cpus": "cpus", "vcpus": "cpus", "cores": "cpus",
    "memory": "memory", "memory_mb": "memory", "ram": "memory", "mem": "memory",
    "disk": "disk", "disk_gb": "disk", "disk_size": "disk", "storage": "disk",
    "name": "name", "iso": "iso", "cdrom": "iso", "display": "display",
    "accel": "accel", "acceleration": "accel", "start": "start", "autostart": "start",
}


def _to_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "y")
    return bool(value)


def config_from_dict(data: dict) -> VMConfig:
    """Validate a dictionary of VM settings and return a :class:`VMConfig`.

    Accepts friendly aliases (``cpu``/``cpus``, ``memory``/``ram``,
    ``disk``/``disk_gb``) and sizes such as ``"2G"``.
    """
    if not isinstance(data, dict):
        raise ValidationError("A VM definition must be an object with name, cpus, memory and disk.")
    norm: dict = {}
    for key, value in data.items():
        canon = _KEY_ALIASES.get(str(key).strip().lower())
        if canon is None:
            raise ValidationError(f"Unknown setting '{key}'. Allowed: name, cpus, memory, disk, iso, display, accel, start.")
        norm[canon] = value

    missing = [k for k in ("name", "cpus", "memory", "disk") if norm.get(k) in (None, "")]
    if missing:
        raise ValidationError("Missing required setting(s): " + ", ".join(missing) + ".")

    iso = norm.get("iso") or None
    if iso:
        iso = validators.validate_path(iso, "ISO path")
        if not os.path.isfile(iso):
            raise ValidationError(f"ISO file not found: {iso}")

    display = str(norm.get("display") or "window").lower()
    if display not in DISPLAY_MODES:
        raise ValidationError(f"Display must be one of: {', '.join(DISPLAY_MODES)}.")
    accel = str(norm.get("accel") or "auto").lower()
    if accel not in ACCEL_MODES:
        raise ValidationError(f"Acceleration must be one of: {', '.join(ACCEL_MODES)}.")

    return VMConfig(
        name=validators.validate_name(norm["name"], "VM name"),
        cpus=validators.validate_cpus(norm["cpus"]),
        memory_mb=validators.validate_memory(norm["memory"]),
        disk_gb=validators.validate_disk(norm["disk"]),
        iso=iso,
        display=display,
        accel=accel,
        start=_to_bool(norm.get("start", False)),
    )


def parse_config_text(text: str, filename: str = "config.json") -> list[VMConfig]:
    """Parse a JSON or YAML configuration document.

    The document may be a single VM object, a list of VM objects, or an object
    with a ``vms`` list.
    """
    ext = os.path.splitext(filename)[1].lower()
    if ext in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore
        except ImportError:
            raise ValidationError("YAML support needs PyYAML: run 'pip install pyyaml', or use a .json file.") from None
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise ValidationError(f"The YAML file is not valid: {exc}") from None
    else:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"The JSON file is not valid (line {exc.lineno}, column {exc.colno}): {exc.msg}.") from None

    if isinstance(data, dict) and "vms" in data:
        data = data["vms"]
    items = data if isinstance(data, list) else [data]
    if not items:
        raise ValidationError("The configuration file does not define any VMs.")

    configs, names = [], set()
    for i, item in enumerate(items, 1):
        try:
            cfg = config_from_dict(item)
        except ValidationError as exc:
            prefix = f"VM #{i}: " if len(items) > 1 else ""
            raise ValidationError(prefix + str(exc)) from None
        if cfg.name in names:
            raise ValidationError(f"The name '{cfg.name}' appears more than once in the file.")
        names.add(cfg.name)
        configs.append(cfg)
    return configs


def load_config_file(path: str) -> list[VMConfig]:
    path = validators.validate_path(path, "Configuration file")
    if not os.path.isfile(path):
        raise ValidationError(f"Configuration file not found: {path}")
    with open(path, encoding="utf-8") as fh:
        return parse_config_text(fh.read(), path)


# --------------------------------------------------------------------------- #
# Manager
# --------------------------------------------------------------------------- #
@dataclass
class VMRecord:
    name: str
    cpus: int
    memory_mb: int
    disk_gb: int
    disk_path: str
    iso: str | None = None
    display: str = "window"
    accel: str = "auto"
    vnc_display: int | None = None
    pid: int | None = None
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None


class VMManager:
    def __init__(self, data_dir: str):
        self.data_dir = os.path.abspath(data_dir)
        self.disk_dir = os.path.join(self.data_dir, "vms")
        self.registry_path = os.path.join(self.data_dir, "vms.json")
        os.makedirs(self.disk_dir, exist_ok=True)
        self._lock = threading.RLock()
        self._procs: dict[str, object] = {}

    # ---- registry ------------------------------------------------------- #
    def _load(self) -> dict[str, VMRecord]:
        if not os.path.exists(self.registry_path):
            return {}
        try:
            with open(self.registry_path, encoding="utf-8") as fh:
                raw = json.load(fh)
            return {name: VMRecord(**rec) for name, rec in raw.items()}
        except (json.JSONDecodeError, TypeError):
            backup = self.registry_path + ".corrupt"
            os.replace(self.registry_path, backup)
            return {}

    def _save(self, records: dict[str, VMRecord]) -> None:
        tmp = self.registry_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({n: asdict(r) for n, r in records.items()}, fh, indent=2)
        os.replace(tmp, self.registry_path)

    def _status(self, rec: VMRecord) -> str:
        proc = self._procs.get(rec.name)
        if proc is not None:
            return "running" if proc.poll() is None else "stopped"
        return "running" if pid_alive(rec.pid) else "stopped"

    def _public(self, rec: VMRecord) -> dict:
        data = asdict(rec)
        data["status"] = self._status(rec)
        data["disk_exists"] = os.path.exists(rec.disk_path)
        data["vnc_address"] = f"127.0.0.1:{5900 + rec.vnc_display}" if rec.vnc_display is not None else None
        data["log_path"] = self._log_path(rec.name)
        return data

    def _log_path(self, name: str) -> str:
        return os.path.join(self.disk_dir, f"{name}.log")

    # ---- queries -------------------------------------------------------- #
    def list_vms(self) -> list[dict]:
        with self._lock:
            return [self._public(r) for r in sorted(self._load().values(), key=lambda r: r.created_at)]

    def get_vm(self, name: str) -> dict:
        with self._lock:
            rec = self._load().get(name)
            if not rec:
                raise ValidationError(f"There is no VM named '{name}'.")
            return self._public(rec)

    def disk_info(self, name: str) -> dict:
        rec = self.get_vm(name)
        proc = runner.run([qemu_img(), "info", "--output=json", "-U", rec["disk_path"]])
        return json.loads(proc.stdout)

    # ---- operations ----------------------------------------------------- #
    def create_vm(self, cfg: VMConfig) -> dict:
        """Create the disk image and register the VM. Starts it if ``cfg.start``."""
        with self._lock:
            records = self._load()
            if cfg.name in records:
                raise ValidationError(f"A VM named '{cfg.name}' already exists. Choose another name.")
            disk_path = os.path.join(self.disk_dir, f"{cfg.name}.qcow2")
            if os.path.exists(disk_path):
                raise ValidationError(f"A disk file for '{cfg.name}' already exists at {disk_path}.")
            runner.run([qemu_img(), "create", "-f", "qcow2", disk_path, f"{cfg.disk_gb}G"])
            rec = VMRecord(
                name=cfg.name, cpus=cfg.cpus, memory_mb=cfg.memory_mb, disk_gb=cfg.disk_gb,
                disk_path=disk_path, iso=cfg.iso, display=cfg.display, accel=cfg.accel,
            )
            records[cfg.name] = rec
            self._save(records)
        if cfg.start:
            return self.start_vm(cfg.name)
        return self.get_vm(cfg.name)

    def create_from_configs(self, configs: list[VMConfig]) -> list[dict]:
        """Create several VMs; stops at the first failure and reports what was created."""
        created = []
        for cfg in configs:
            try:
                created.append(self.create_vm(cfg))
            except (ValidationError, CommandError) as exc:
                done = ", ".join(c["name"] for c in created) or "none"
                raise type(exc)(f"Could not create '{cfg.name}': {exc}. Created before the error: {done}.") from None
        return created

    def _resolve_accel(self, accel: str) -> str:
        if accel == "auto":
            return "kvm" if kvm_available() else "tcg"
        if accel == "kvm" and not kvm_available():
            raise ValidationError("KVM acceleration is not available on this host. Use 'auto' or 'tcg'.")
        return accel

    def _free_vnc_display(self, records: dict[str, VMRecord]) -> int:
        used = {r.vnc_display for r in records.values() if r.vnc_display is not None and self._status(r) == "running"}
        n = 1
        while n in used:
            n += 1
        return n

    def build_command(self, rec: VMRecord) -> list[str]:
        accel = self._resolve_accel(rec.accel)
        # Without hardware acceleration (TCG) the emulated q35 chipset is too slow
        # for the Linux kernel's IO-APIC timer check, which then panics
        # ("IO-APIC + timer doesn't work"). The classic i440FX "pc" machine
        # boots reliably under TCG; q35 is used when KVM/WHPX is available.
        machine = "q35" if accel in ("kvm", "whpx") else "pc"
        cmd = [
            qemu_system(),
            "-name", rec.name,
            "-machine", f"{machine},accel={accel}",
            "-smp", str(rec.cpus),
            "-m", str(rec.memory_mb),
            "-drive", f"file={rec.disk_path},format=qcow2,if=virtio",
            "-netdev", "user,id=net0",
            "-device", "virtio-net-pci,netdev=net0",
        ]
        if accel == "kvm":
            cmd += ["-cpu", "host"]
        if rec.iso:
            cmd += ["-cdrom", rec.iso, "-boot", "order=dc"]
        if rec.display == "headless":
            cmd += ["-display", "none"]
        elif rec.display == "vnc":
            cmd += ["-display", "none", "-vnc", f"127.0.0.1:{rec.vnc_display}"]
        return cmd

    def start_vm(self, name: str) -> dict:
        with self._lock:
            records = self._load()
            rec = records.get(name)
            if not rec:
                raise ValidationError(f"There is no VM named '{name}'.")
            if self._status(rec) == "running":
                raise ValidationError(f"'{name}' is already running.")
            if not os.path.exists(rec.disk_path):
                raise ValidationError(f"The disk for '{name}' is missing ({rec.disk_path}). Delete and recreate the VM.")
            if rec.iso and not os.path.isfile(rec.iso):
                raise ValidationError(f"The ISO for '{name}' was moved or deleted: {rec.iso}")
            rec.vnc_display = self._free_vnc_display(records) if rec.display == "vnc" else None
            cmd = self.build_command(rec)
            proc = runner.spawn(cmd, self._log_path(name))
            # QEMU fails fast on bad options; wait briefly so we can report it.
            time.sleep(1.0)
            if proc.poll() is not None:
                tail = ""
                try:
                    with open(self._log_path(name), encoding="utf-8", errors="replace") as fh:
                        tail = fh.read()[-600:].strip()
                except OSError:
                    pass
                raise CommandError(f"QEMU exited immediately. {tail or 'See the VM log for details.'}")
            self._procs[name] = proc
            rec.pid = proc.pid
            rec.started_at = time.time()
            self._save(records)
            return self._public(rec)

    def stop_vm(self, name: str, timeout: float = 10.0) -> dict:
        with self._lock:
            records = self._load()
            rec = records.get(name)
            if not rec:
                raise ValidationError(f"There is no VM named '{name}'.")
            if self._status(rec) != "running":
                raise ValidationError(f"'{name}' is not running.")
            proc = self._procs.pop(name, None)
            if proc is not None:
                proc.terminate()
                try:
                    proc.wait(timeout)
                except Exception:
                    proc.kill()
                    proc.wait(5)
            elif rec.pid:
                if IS_WINDOWS:
                    runner.run(["taskkill", "/PID", str(rec.pid), "/F"], check=False)
                else:
                    os.kill(rec.pid, signal.SIGTERM)
                    deadline = time.time() + timeout
                    while pid_alive(rec.pid) and time.time() < deadline:
                        time.sleep(0.2)
                    if pid_alive(rec.pid):
                        os.kill(rec.pid, signal.SIGKILL)
            rec.pid = None
            rec.started_at = None
            rec.vnc_display = None
            self._save(records)
            return self._public(rec)

    def delete_vm(self, name: str, delete_disk: bool = True) -> None:
        with self._lock:
            records = self._load()
            rec = records.get(name)
            if not rec:
                raise ValidationError(f"There is no VM named '{name}'.")
            if self._status(rec) == "running":
                raise ValidationError(f"Stop '{name}' before deleting it.")
            if delete_disk:
                for path in (rec.disk_path, self._log_path(name)):
                    if os.path.exists(path):
                        os.remove(path)
            del records[name]
            self._procs.pop(name, None)
            self._save(records)
