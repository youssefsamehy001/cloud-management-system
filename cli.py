"""Interactive terminal interface for the Cloud Management System.

Run with:  python cli.py

Offers every feature of the web interface through numbered menus and
prompts. It uses the same validation and manager modules as the web UI.
"""

from __future__ import annotations

import os
import sys

from cms import __version__, docker_manager as dm
from cms.runner import CommandError
from cms.validators import ValidationError, host_cpu_count, host_memory_mb
from cms.vm_manager import VMManager, config_from_dict, load_config_file

DATA_DIR = os.environ.get("CMS_DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))

if os.name == "nt":  # enable ANSI colours in the Windows console
    os.system("")
USE_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def c(text, code):
    return f"\033[{code}m{text}\033[0m" if USE_COLOR else str(text)


def bold(t): return c(t, "1")
def dim(t): return c(t, "2")
def green(t): return c(t, "32")
def red(t): return c(t, "31")
def blue(t): return c(t, "34")
def yellow(t): return c(t, "33")


def ask(prompt: str, default: str | None = None, required: bool = True) -> str:
    suffix = f" [{default}]" if default not in (None, "") else ""
    while True:
        try:
            value = input(f"  {prompt}{dim(suffix)}: ").strip()
        except EOFError:
            print()
            raise KeyboardInterrupt from None
        if not value and default is not None:
            return str(default)
        if value or not required:
            return value
        print(red("  This value is required."))


def ask_yes(prompt: str, default: bool = False) -> bool:
    hint = "Y/n" if default else "y/N"
    value = ask(f"{prompt} ({hint})", "", required=False).lower()
    return default if not value else value in ("y", "yes")


def ask_until_valid(prompt, validate, default=None):
    """Ask again until ``validate`` accepts the answer."""
    while True:
        raw = ask(prompt, default)
        try:
            return validate(raw)
        except ValidationError as exc:
            print(red(f"  {exc}"))


def ok(msg): print(green(f"\n  ✔ {msg}\n"))
def err(msg): print(red(f"\n  ✖ {msg}\n"))


def table(rows: list[dict], cols: list[tuple[str, str]]):
    if not rows:
        print(dim("  (nothing to show)"))
        return
    widths = [max(len(h), *(len(str(r.get(k, ""))[:60]) for r in rows)) for k, h in cols]
    print("  " + "  ".join(bold(h.ljust(w)) for (k, h), w in zip(cols, widths)))
    for r in rows:
        print("  " + "  ".join(str(r.get(k, ""))[:60].ljust(w) for (k, _), w in zip(cols, widths)))


# --------------------------------------------------------------------------- #
# VM actions
# --------------------------------------------------------------------------- #
def vm_create_interactive(vms: VMManager):
    print(bold("\n  Create a virtual machine") + dim(f"   (host: {host_cpu_count()} CPUs, {host_memory_mb()} MB RAM)"))
    data = {
        "name": ask("VM name"),
        "cpus": ask("CPU cores", "2"),
        "memory": ask("Memory (e.g. 2048, 2G, 512M)", "2G"),
        "disk": ask("Disk size (e.g. 20, 20G)", "20G"),
        "iso": ask("ISO path (leave empty for none)", "", required=False) or None,
        "display": ask("Display: window / vnc / headless", "window"),
    }
    data["start"] = ask_yes("Start it now?", False)
    cfg = config_from_dict(data)
    vm = vms.create_vm(cfg)
    ok(f"Created '{vm['name']}' ({vm['cpus']} vCPU, {vm['memory_mb']} MB, {vm['disk_gb']} GB) - {vm['status']}")
    print(dim(f"  Disk: {vm['disk_path']}"))


def vm_create_from_file(vms: VMManager):
    path = ask("Path to the configuration file (.json or .yaml)")
    configs = load_config_file(path)
    print(dim(f"  Found {len(configs)} VM definition(s): {', '.join(c.name for c in configs)}"))
    created = vms.create_from_configs(configs)
    ok("Created: " + ", ".join(f"{v['name']} ({v['status']})" for v in created))


def vm_list(vms: VMManager):
    rows = vms.list_vms()
    for r in rows:
        r["state"] = green("running") if r["status"] == "running" else dim("stopped")
        r["mem"] = f"{r['memory_mb']} MB"
        r["disk"] = f"{r['disk_gb']} GB"
    print()
    table(rows, [("name", "NAME"), ("status", "STATUS"), ("cpus", "CPUS"), ("mem", "MEMORY"), ("disk", "DISK"), ("display", "DISPLAY")])
    print()


def vm_action(vms: VMManager, action: str):
    name = ask("VM name")
    if action == "start":
        vm = vms.start_vm(name)
        ok(f"'{name}' is running (pid {vm['pid']})" + (f", VNC on {vm['vnc_address']}" if vm["vnc_address"] else ""))
    elif action == "stop":
        vms.stop_vm(name)
        ok(f"'{name}' stopped")
    elif action == "delete":
        if ask_yes(f"Delete '{name}' and its disk? This cannot be undone", False):
            vms.delete_vm(name)
            ok(f"'{name}' deleted")


# --------------------------------------------------------------------------- #
# Docker actions
# --------------------------------------------------------------------------- #
def docker_create_dockerfile():
    path = ask("Where should the Dockerfile be saved? (folder or file path)")
    print("  Templates: " + ", ".join(f"{k}" for k in dm.TEMPLATES) + ", or 'custom' to type your own")
    choice = ask("Template", "custom").lower()
    if choice in dm.TEMPLATES:
        content = dm.TEMPLATES[choice]["content"]
        print(dim("\n" + "\n".join("    " + l for l in content.splitlines()) + "\n"))
    else:
        print(dim("  Type the Dockerfile. Finish with a line containing only END."))
        lines = []
        while True:
            line = input("  | ")
            if line.strip() == "END":
                break
            lines.append(line)
        content = "\n".join(lines)
    overwrite = os.path.exists(path) and not os.path.isdir(path) and ask_yes("File exists. Replace it?", False)
    r = dm.create_dockerfile(path, content, overwrite)
    ok(f"Saved {r['path']} ({r['bytes']} bytes)")
    for w in r["warnings"]:
        print(yellow(f"  ! {w}"))


def docker_build():
    dockerfile = ask("Path to the Dockerfile")
    tag = ask("Image name:tag (e.g. myapp:1.0)")
    print(dim("  Building... this can take a few minutes."))
    r = dm.build_image(dockerfile, tag)
    print(dim("\n".join("  " + l for l in r["log"].strip().splitlines()[-12:])))
    ok(f"Built {r['tag']}")


def docker_images():
    print(); table(dm.list_images(), [("repository", "REPOSITORY"), ("tag", "TAG"), ("id", "IMAGE ID"), ("created", "CREATED"), ("size", "SIZE")]); print()


def docker_containers():
    rows = dm.list_running_containers()
    for r in rows:
        r["short"] = (r["id"] or "")[:12]
    print(); table(rows, [("short", "CONTAINER ID"), ("name", "NAME"), ("image", "IMAGE"), ("status", "STATUS"), ("ports", "PORTS")]); print()


def docker_stop():
    docker_containers()
    ref = ask("Container ID or name to stop")
    r = dm.stop_container(ref)
    ok(f"Stopped {r['name']}")


def docker_search_local():
    term = ask("Image name and/or tag to search for (e.g. nginx, myapp:1.0, :latest)")
    print(); table(dm.search_local_images(term), [("repository", "REPOSITORY"), ("tag", "TAG"), ("id", "IMAGE ID"), ("size", "SIZE")]); print()


def docker_search_hub():
    term = ask("Image name to search for on Docker Hub")
    rows = dm.search_hub(term)
    for r in rows:
        r["off"] = "yes" if r["official"] else ""
        r["desc"] = r["description"][:50]
    print(); table(rows, [("name", "NAME"), ("stars", "STARS"), ("off", "OFFICIAL"), ("desc", "DESCRIPTION")]); print()


def docker_pull():
    ref = ask("Image to download (e.g. nginx:alpine)")
    print(dim("  Downloading..."))
    r = dm.pull_image(ref)
    ok(f"Pulled {r['reference']}" + (f" ({r['digest'][:19]}...)" if r["digest"] else ""))


# --------------------------------------------------------------------------- #
# Menu
# --------------------------------------------------------------------------- #
def main():
    vms = VMManager(DATA_DIR)
    menu = [
        ("Virtual machines", None),
        ("Create a VM (answer questions)", lambda: vm_create_interactive(vms)),
        ("Create VMs from a configuration file", lambda: vm_create_from_file(vms)),
        ("List VMs", lambda: vm_list(vms)),
        ("Start a VM", lambda: vm_action(vms, "start")),
        ("Stop a VM", lambda: vm_action(vms, "stop")),
        ("Delete a VM", lambda: vm_action(vms, "delete")),
        ("Docker", None),
        ("Create a Dockerfile", docker_create_dockerfile),
        ("Build an image", docker_build),
        ("List images", docker_images),
        ("List running containers", docker_containers),
        ("Stop a container", docker_stop),
        ("Search local images", docker_search_local),
        ("Search Docker Hub", docker_search_hub),
        ("Pull an image from Docker Hub", docker_pull),
    ]
    actions = [m for m in menu if m[1]]
    while True:
        print(bold(f"\n  Cloud Management System {__version__}") + dim("  (terminal mode)\n"))
        n = 0
        for label, fn in menu:
            if fn is None:
                print(blue(f"  {label}"))
            else:
                n += 1
                print(f"   {n:>2}. {label}")
        print(f"    0. Exit\n")
        choice = ask("Choose an option", required=True)
        if choice in ("0", "q", "exit", "quit"):
            print(dim("  Bye.\n"))
            return
        if not choice.isdigit() or not 1 <= int(choice) <= len(actions):
            err(f"Enter a number between 0 and {len(actions)}.")
            continue
        label, fn = actions[int(choice) - 1]
        try:
            fn()
        except ValidationError as exc:
            err(str(exc))
        except CommandError as exc:
            err(exc.message)
        except KeyboardInterrupt:
            print(dim("\n  Cancelled."))
        input(dim("  Press Enter to return to the menu..."))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n")
