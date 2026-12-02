"""Web interface for the Cloud Management System.

Run with:  python app.py            (then open http://127.0.0.1:5000)

The server listens on 127.0.0.1 only: it can run commands on this machine,
so it must not be exposed to the network.

Every endpoint returns JSON of the form ``{"ok": true, "data": ...}`` or
``{"ok": false, "error": "..."}``.
"""

from __future__ import annotations

import os
import platform
import webbrowser

from flask import Flask, jsonify, render_template, request

from cms import __version__, docker_manager as dm, runner, team, validators
from cms.runner import CommandError
from cms.validators import ValidationError
from cms.vm_manager import VMManager, config_from_dict, find_tool, kvm_available, parse_config_text

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("CMS_DATA_DIR", os.path.join(BASE_DIR, "data"))
MAX_CONFIG_BYTES = 256 * 1024


def create_app(data_dir: str = DATA_DIR) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
    vms = VMManager(data_dir)
    app.extensions["vms"] = vms

    def ok(data=None, status: int = 200):
        return jsonify({"ok": True, "data": data}), status

    def body() -> dict:
        data = request.get_json(silent=True)
        if data is None:
            data = request.form.to_dict()
        if not isinstance(data, dict):
            raise ValidationError("The request body must be a JSON object.")
        return data

    @app.errorhandler(ValidationError)
    def _validation(exc):
        return jsonify({"ok": False, "error": str(exc), "kind": "validation"}), 400

    @app.errorhandler(team.PasswordError)
    def _password(exc):
        return jsonify({"ok": False, "error": str(exc), "kind": "password"}), 403

    @app.errorhandler(CommandError)
    def _command(exc):
        return jsonify({"ok": False, "error": exc.message, "command": exc.command, "kind": "command"}), 502

    @app.errorhandler(404)
    def _not_found(exc):
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "Unknown API endpoint."}), 404
        return exc

    @app.errorhandler(413)
    def _too_large(exc):
        return jsonify({"ok": False, "error": "The uploaded file is too large."}), 413

    @app.errorhandler(Exception)
    def _unexpected(exc):
        if hasattr(exc, "code") and hasattr(exc, "get_response"):  # HTTP errors
            return exc
        app.logger.exception("Unexpected error")
        return jsonify({"ok": False, "error": f"Unexpected error: {exc}"}), 500

    # ------------------------------------------------------------------ pages
    @app.get("/")
    def index():
        return render_template("index.html", version=__version__)

    # ----------------------------------------------------------------- system
    @app.get("/api/status")
    def api_status():
        qemu = find_tool("qemu-system-x86_64")
        return ok({
            "docker": dm.status(),
            "qemu": {
                "available": bool(qemu and find_tool("qemu-img")),
                "path": qemu,
                "kvm": kvm_available(),
            },
            "host": {
                "os": f"{platform.system()} {platform.release()}",
                "cpus": validators.host_cpu_count(),
                "memory_mb": validators.host_memory_mb(),
            },
            "version": __version__,
        })

    @app.get("/api/history")
    def api_history():
        since = request.args.get("since", 0, type=int)
        return ok(runner.history(since))

    @app.delete("/api/history")
    def api_history_clear():
        runner.clear_history()
        return ok()

    # ------------------------------------------------------------------- team
    @app.get("/api/team")
    def api_team():
        return ok(team.load(data_dir))

    @app.post("/api/team/unlock")
    def api_team_unlock():
        team.check_password(body().get("password"))
        return ok({"unlocked": True})

    @app.put("/api/team")
    def api_team_save():
        data = body()
        team.check_password(data.pop("password", None))
        return ok(team.save(data_dir, data))

    # -------------------------------------------------------------------- VMs
    @app.get("/api/vms")
    def api_vms():
        return ok(vms.list_vms())

    @app.post("/api/vms")
    def api_vm_create():
        return ok(vms.create_vm(config_from_dict(body())), 201)

    @app.post("/api/vms/config")
    def api_vm_from_config():
        """Create VMs from an uploaded config file, pasted text, or a path on disk."""
        if "file" in request.files:
            f = request.files["file"]
            raw = f.read(MAX_CONFIG_BYTES + 1)
            if len(raw) > MAX_CONFIG_BYTES:
                raise ValidationError("The configuration file is larger than 256 KB.")
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                raise ValidationError("The configuration file must be UTF-8 text.") from None
            configs = parse_config_text(text, f.filename or "config.json")
        else:
            data = body()
            if data.get("path"):
                path = validators.validate_path(data["path"], "Configuration file")
                if not os.path.isfile(path):
                    raise ValidationError(f"Configuration file not found: {path}")
                with open(path, encoding="utf-8") as fh:
                    configs = parse_config_text(fh.read(), path)
            elif data.get("text"):
                configs = parse_config_text(data["text"], data.get("filename") or "config.json")
            else:
                raise ValidationError("Choose a configuration file to upload.")
        return ok(vms.create_from_configs(configs), 201)

    @app.post("/api/vms/<name>/start")
    def api_vm_start(name):
        return ok(vms.start_vm(name))

    @app.post("/api/vms/<name>/stop")
    def api_vm_stop(name):
        return ok(vms.stop_vm(name))

    @app.delete("/api/vms/<name>")
    def api_vm_delete(name):
        vms.delete_vm(name, delete_disk=request.args.get("keep_disk") != "1")
        return ok({"deleted": name})

    @app.get("/api/vms/<name>/disk")
    def api_vm_disk(name):
        return ok(vms.disk_info(name))

    # ------------------------------------------------------------- Dockerfile
    @app.get("/api/dockerfile/templates")
    def api_templates():
        return ok(dm.TEMPLATES)

    @app.post("/api/dockerfile")
    def api_dockerfile_create():
        data = body()
        return ok(dm.create_dockerfile(data.get("path"), data.get("content", ""), bool(data.get("overwrite"))), 201)

    @app.get("/api/dockerfile")
    def api_dockerfile_read():
        return ok(dm.read_dockerfile(request.args.get("path", "")))

    # ----------------------------------------------------------------- images
    @app.get("/api/images")
    def api_images():
        q = request.args.get("q", "").strip()
        return ok(dm.search_local_images(q) if q else dm.list_images())

    @app.post("/api/images/build")
    def api_build():
        data = body()
        return ok(dm.build_image(data.get("dockerfile"), data.get("tag"), data.get("context") or None, bool(data.get("no_cache"))), 201)

    @app.post("/api/images/pull")
    def api_pull():
        return ok(dm.pull_image(body().get("reference")))

    @app.get("/api/hub/search")
    def api_hub_search():
        return ok(dm.search_hub(request.args.get("q", ""), request.args.get("limit", 25, type=int)))

    # ------------------------------------------------------------- containers
    @app.get("/api/containers")
    def api_containers():
        return ok(dm.list_running_containers())

    @app.post("/api/containers")
    def api_container_run():
        data = body()
        return ok(dm.run_container(data.get("image"), data.get("name") or None, data.get("command") or None, data.get("ports") or None), 201)

    @app.post("/api/containers/<ref>/stop")
    def api_container_stop(ref):
        return ok(dm.stop_container(ref))

    return app


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Cloud Management System web interface")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    args = parser.parse_args()
    url = f"http://127.0.0.1:{args.port}"
    print(f"\n  Cloud Management System {__version__}\n  Open {url} in your browser. Press Ctrl+C to stop.\n")
    if not args.no_browser:
        webbrowser.open(url)
    create_app().run(host="127.0.0.1", port=args.port, debug=False, threaded=True)
