"""Docker operations, implemented on top of the ``docker`` command-line client.

Using the CLI (instead of a Python SDK) keeps the project dependency-free and
mirrors the commands taught in the course; every call is visible in the
command history. Output is requested as JSON (``--format "{{json .}}"``) so it
can be parsed reliably.
"""

from __future__ import annotations

import json
import os
import re

from . import runner, validators
from .runner import CommandError
from .validators import ValidationError

BUILD_TIMEOUT = 1800
PULL_TIMEOUT = 1800

TEMPLATES: dict[str, dict] = {
    "python": {
        "label": "Python web app",
        "content": (
            "FROM python:3.12-slim\n"
            "WORKDIR /app\n"
            "COPY requirements.txt .\n"
            "RUN pip install --no-cache-dir -r requirements.txt\n"
            "COPY . .\n"
            "EXPOSE 8000\n"
            'CMD ["python", "app.py"]\n'
        ),
    },
    "node": {
        "label": "Node.js app",
        "content": (
            "FROM node:20-alpine\n"
            "WORKDIR /app\n"
            "COPY package*.json ./\n"
            "RUN npm ci --omit=dev\n"
            "COPY . .\n"
            "EXPOSE 3000\n"
            'CMD ["node", "server.js"]\n'
        ),
    },
    "nginx": {
        "label": "Static site (nginx)",
        "content": (
            "FROM nginx:alpine\n"
            "COPY . /usr/share/nginx/html\n"
            "EXPOSE 80\n"
        ),
    },
    "alpine": {
        "label": "Minimal Alpine",
        "content": (
            "FROM alpine:latest\n"
            'CMD ["echo", "Hello from the Cloud Management System"]\n'
        ),
    },
}

_INSTRUCTIONS = {
    "FROM", "RUN", "CMD", "LABEL", "MAINTAINER", "EXPOSE", "ENV", "ADD", "COPY",
    "ENTRYPOINT", "VOLUME", "USER", "WORKDIR", "ARG", "ONBUILD", "STOPSIGNAL",
    "HEALTHCHECK", "SHELL",
}


def _friendly(exc: CommandError) -> CommandError:
    """Translate common Docker failures into actionable messages."""
    msg = exc.message
    low = msg.lower()
    if "cannot connect to the docker daemon" in low or "failed to connect to the docker api" in low \
            or "docker_engine" in low or "dockerdesktoplinuxengine" in low:
        msg = ("Docker is not running. Start Docker Desktop (Windows/macOS) or run "
               "'sudo systemctl start docker' (Linux), then try again.")
    elif "permission denied" in low and "docker.sock" in low:
        msg = ("Permission denied on the Docker socket. Add your user to the 'docker' group "
               "('sudo usermod -aG docker $USER') and log in again.")
    elif "no such host" in low or "dial tcp" in low or ("docker.io" in low and ("forbidden" in low or "timeout" in low)):
        msg = "Docker Hub could not be reached. Check your internet connection. (" + msg + ")"
    elif "pull access denied" in low or "manifest unknown" in low or "not found: manifest" in low:
        msg = "That image or tag does not exist on Docker Hub, or it is private. (" + msg + ")"
    elif "no such container" in low:
        msg = "No container with that ID or name exists. (" + msg + ")"
    return CommandError(msg, exc.command, exc.returncode)


def _docker(args: list[str], timeout: float = 120) -> str:
    try:
        return runner.run(["docker", *args], timeout=timeout).stdout
    except CommandError as exc:
        raise _friendly(exc) from None


def _json_lines(text: str) -> list[dict]:
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


# --------------------------------------------------------------------------- #
# Status
# --------------------------------------------------------------------------- #
def status() -> dict:
    """Report whether the Docker client and daemon are available."""
    if not runner.which("docker"):
        return {"available": False, "message": "The docker command is not installed."}
    try:
        out = runner.run(["docker", "version", "--format", "{{json .}}"], timeout=15).stdout
        info = json.loads(out)
        server = (info.get("Server") or {}).get("Version")
        return {"available": True, "client": info.get("Client", {}).get("Version"), "server": server}
    except CommandError as exc:
        return {"available": False, "message": _friendly(exc).message}
    except json.JSONDecodeError:
        return {"available": False, "message": "Unexpected output from 'docker version'."}


# --------------------------------------------------------------------------- #
# Dockerfiles
# --------------------------------------------------------------------------- #
def lint_dockerfile(content: str) -> list[str]:
    """Light checks that catch the most common Dockerfile mistakes.

    Returns a list of warnings. Raises ValidationError for problems that would
    make every build fail (empty file, no FROM).
    """
    lines = [l.strip() for l in content.splitlines()]
    instr = [l for l in lines if l and not l.startswith("#")]
    if not instr:
        raise ValidationError("The Dockerfile is empty. Add at least a FROM instruction.")
    # Join continuation lines to find instruction keywords.
    first_words = []
    continuing = False
    for l in instr:
        if not continuing:
            first_words.append(l.split()[0].upper())
        continuing = l.endswith("\\")
    real = [w for w in first_words if w != "ARG"]
    if not real or real[0] != "FROM":
        raise ValidationError("A Dockerfile must start with a FROM instruction (only ARG may come before it).")
    warnings = []
    unknown = sorted({w for w in first_words if w not in _INSTRUCTIONS})
    if unknown:
        warnings.append("Unknown instruction(s): " + ", ".join(unknown) + ".")
    if not any(w in ("CMD", "ENTRYPOINT") for w in first_words):
        warnings.append("No CMD or ENTRYPOINT: containers will use the base image's default command.")
    if any(re.match(r"(?i)^FROM\s+\S+:latest\b", l) or re.match(r"(?i)^FROM\s+[^:\s@]+\s*$", l) for l in instr):
        warnings.append("The base image has no fixed version tag; builds may change over time.")
    return warnings


def create_dockerfile(path: str, content: str, overwrite: bool = False) -> dict:
    """Write a Dockerfile.

    ``path`` may be a directory (``Dockerfile`` is created inside it) or a full
    file path. Missing parent folders are created.
    """
    wants_dir = str(path or "").strip().endswith(("/", "\\"))
    path = validators.validate_path(path, "Save location")
    if os.path.isdir(path) or wants_dir:
        path = os.path.join(path, "Dockerfile")
    content = (content or "").replace("\r\n", "\n")
    warnings = lint_dockerfile(content)
    if os.path.exists(path) and not overwrite:
        raise ValidationError(f"{path} already exists. Turn on 'Replace existing file' to overwrite it.")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not content.endswith("\n"):
        content += "\n"
    try:
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
    except OSError as exc:
        raise ValidationError(f"Could not write {path}: {exc.strerror}.") from None
    return {"path": path, "bytes": len(content.encode()), "warnings": warnings}


def read_dockerfile(path: str) -> dict:
    path = validators.validate_path(path, "Dockerfile path")
    if os.path.isdir(path):
        path = os.path.join(path, "Dockerfile")
    if not os.path.isfile(path):
        raise ValidationError(f"Dockerfile not found: {path}")
    with open(path, encoding="utf-8", errors="replace") as fh:
        return {"path": path, "content": fh.read()}


# --------------------------------------------------------------------------- #
# Images
# --------------------------------------------------------------------------- #
def build_image(dockerfile: str, tag: str, context: str | None = None, no_cache: bool = False) -> dict:
    """Build an image: ``docker build -t <tag> -f <dockerfile> <context>``."""
    dockerfile = validators.validate_path(dockerfile, "Dockerfile path")
    if os.path.isdir(dockerfile):
        dockerfile = os.path.join(dockerfile, "Dockerfile")
    if not os.path.isfile(dockerfile):
        raise ValidationError(f"Dockerfile not found: {dockerfile}")
    tag = validators.validate_image_ref(tag, "Image name/tag")
    context = validators.validate_path(context, "Build context") if context else os.path.dirname(dockerfile)
    if not os.path.isdir(context):
        raise ValidationError(f"Build context folder not found: {context}")
    args = ["build", "-t", tag, "-f", dockerfile]
    if no_cache:
        args.append("--no-cache")
    args.append(context)
    try:
        proc = runner.run(["docker", *args], timeout=BUILD_TIMEOUT)
    except CommandError as exc:
        raise _friendly(exc) from None
    log = (proc.stdout or "") + (proc.stderr or "")
    image_id = None
    try:
        image_id = _docker(["image", "inspect", "--format", "{{.Id}}", tag]).strip()
    except CommandError:
        pass
    return {"tag": tag, "image_id": image_id, "log": log[-20000:]}


def list_images() -> list[dict]:
    rows = _json_lines(_docker(["images", "--format", "{{json .}}"]))
    return [
        {
            "repository": r.get("Repository"),
            "tag": r.get("Tag"),
            "id": r.get("ID"),
            "created": r.get("CreatedSince"),
            "size": r.get("Size"),
            "reference": f"{r.get('Repository')}:{r.get('Tag')}",
        }
        for r in rows
    ]


def search_local_images(term: str) -> list[dict]:
    """Search images on this machine by name and/or tag.

    ``nginx`` matches any repository containing "nginx"; ``nginx:1.27`` must
    match both repository and tag; ``:latest`` matches a tag only.
    """
    term = validators.validate_search_term(term) if not str(term).strip().startswith(":") else str(term).strip()
    term_l = term.lower()
    repo_part, _, tag_part = term_l.partition(":")
    results = []
    for img in list_images():
        repo, tag = (img["repository"] or "").lower(), (img["tag"] or "").lower()
        if tag_part:
            if (not repo_part or repo_part in repo) and tag.startswith(tag_part):
                results.append(img)
        elif term_l in repo or term_l == (img["id"] or "").lower()[: len(term_l)]:
            results.append(img)
    return results


def search_hub(term: str, limit: int = 25) -> list[dict]:
    """Search Docker Hub: ``docker search <term>``."""
    term = validators.validate_search_term(term)
    limit = max(1, min(int(limit), 100))
    rows = _json_lines(_docker(["search", "--no-trunc", "--limit", str(limit), "--format", "{{json .}}", term], timeout=60))
    results = []
    for r in rows:
        official = str(r.get("IsOfficial", "")).strip().lower() in ("[ok]", "true", "ok")
        stars = r.get("StarCount", 0)
        try:
            stars = int(stars)
        except (TypeError, ValueError):
            stars = 0
        results.append({"name": r.get("Name"), "description": r.get("Description") or "", "stars": stars, "official": official})
    return results


def pull_image(ref: str) -> dict:
    """Download an image from Docker Hub: ``docker pull <ref>``."""
    ref = validators.validate_image_ref(ref)
    if ":" not in ref.rsplit("/", 1)[-1] and "@" not in ref:
        ref += ":latest"
    out = _docker(["pull", ref], timeout=PULL_TIMEOUT)
    digest = None
    m = re.search(r"Digest:\s*(sha256:[a-f0-9]+)", out)
    if m:
        digest = m.group(1)
    return {"reference": ref, "digest": digest, "log": out[-8000:]}


# --------------------------------------------------------------------------- #
# Containers
# --------------------------------------------------------------------------- #
def _container_row(r: dict) -> dict:
    return {
        "id": r.get("ID"),
        "name": r.get("Names"),
        "image": r.get("Image"),
        "status": r.get("Status"),
        "state": r.get("State"),
        "ports": r.get("Ports") or "",
        "running_for": r.get("RunningFor"),
        "command": (r.get("Command") or "").strip('"'),
    }


def list_running_containers() -> list[dict]:
    """``docker ps``: containers that are currently running."""
    return [_container_row(r) for r in _json_lines(_docker(["ps", "--no-trunc", "--format", "{{json .}}"]))]


def stop_container(ref: str, timeout: int = 10) -> dict:
    """``docker stop -t <timeout> <id|name>``."""
    ref = validators.validate_container_ref(ref)
    running = list_running_containers()
    match = [c for c in running if c["name"] == ref or (c["id"] or "").startswith(ref)]
    if not match:
        raise ValidationError(f"No running container matches '{ref}'.")
    if len(match) > 1:
        raise ValidationError(f"'{ref}' matches {len(match)} containers. Use a longer ID or the container name.")
    _docker(["stop", "-t", str(int(timeout)), match[0]["id"]], timeout=timeout + 60)
    return {"id": match[0]["id"], "name": match[0]["name"], "stopped": True}


def run_container(image: str, name: str | None = None, command: str | None = None, ports: str | None = None) -> dict:
    """Start a detached container (helper so stop/list can be demonstrated)."""
    image = validators.validate_image_ref(image)
    # --init runs a tiny init process as PID 1 that forwards signals, so
    # `docker stop` ends the container immediately instead of waiting 10 s.
    args = ["run", "-d", "--init"]
    if name:
        args += ["--name", validators.validate_name(name, "Container name")]
    if ports:
        for p in [p.strip() for p in ports.split(",") if p.strip()]:
            if not re.match(r"^(\d{1,5}:)?\d{1,5}(/(tcp|udp))?$", p):
                raise ValidationError(f"Port mapping '{p}' is not valid. Use host:container, e.g. 8080:80.")
            args += ["-p", p]
    args.append(image)
    if command:
        import shlex
        args += shlex.split(command)
    cid = _docker(args, timeout=300).strip().splitlines()[-1]
    return {"id": cid, "image": image}
