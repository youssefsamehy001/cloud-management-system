# Cloud Management System

Create and control **QEMU virtual machines** and manage **Docker** images and containers
from a web dashboard or a terminal menu.

Course project — Cloud Computing and Networking.

## Features

| Feature | Web page | Terminal option |
| --- | --- | --- |
| Create a VM from interactive input (CPU, memory, disk) | Virtual machines → Form | 1 |
| Create VMs from a JSON/YAML configuration file | Virtual machines → Config file | 2 |
| List, start, stop, delete VMs | Virtual machines | 3–6 |
| Create a Dockerfile (choose path + contents) | Dockerfiles | 7 |
| Build an image (Dockerfile + name:tag) | Build image | 8 |
| List images | Images | 9 |
| List running containers | Running containers | 10 |
| Stop a container | Running containers → Stop | 11 |
| Search local images by name/tag | Images → search | 12 |
| Search Docker Hub | Docker Hub | 13 |
| Pull an image from Docker Hub | Docker Hub → Pull | 14 |

## Requirements

- Python 3.10+ (tested with 3.13)
- Docker (Docker Desktop on Windows/macOS)
- QEMU (`qemu-img`, `qemu-system-x86_64`). On Windows the default folder
  `C:\Program Files\qemu` is detected automatically.

## Quick start

On Windows, double-click **`start.bat`**. The first time, it creates the Python
environment and installs the libraries; it starts Docker Desktop if needed and
opens the app in your browser. Close its window to stop the app.

Or by hand:

```
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

python app.py                   # web interface → http://127.0.0.1:5000
python cli.py                   # terminal interface
```

## Tests

```
pip install -r requirements-dev.txt
python -m pytest -v
```

95 tests: validation, VM configuration, Docker parsing and errors, real QEMU/Docker
integration, and the HTTP API. Integration tests skip automatically when QEMU or Docker is
missing. Latest results: `docs/test_results.txt`; timings: `docs/performance.txt`.

## Project layout

```
app.py                 Flask web server and JSON API
cli.py                 Terminal interface
cms/
  runner.py            Runs external commands, keeps the command log
  validators.py        Input validation
  vm_manager.py        QEMU virtual machines
  docker_manager.py    Docker operations
templates/, static/    Web interface (HTML, CSS, JavaScript)
configs/               Example VM configuration files
tests/                 pytest suite
docs/                  Test results, performance figures, screenshots
data/                  Created at run time: VM disks and vms.json (not in Git)
```

## Security note

The web server listens on 127.0.0.1 only and runs commands on this machine.
Do not expose it to a network.
