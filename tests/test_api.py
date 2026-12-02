"""TC-API: the web interface's HTTP endpoints."""

import io
import json

import pytest

from app import create_app
from cms import docker_manager as dm
from cms.runner import CommandError
from conftest import requires_qemu


@pytest.fixture
def client(data_dir):
    app = create_app(data_dir)
    app.testing = True
    yield app.test_client()
    vms = app.extensions["vms"]
    for vm in vms.list_vms():
        if vm["status"] == "running":
            vms.stop_vm(vm["name"])


def test_tc_a01_home_page_renders(client):
    r = client.get("/")
    assert r.status_code == 200 and b"Cloud Management System" in r.data


def test_tc_a02_status_endpoint(client):
    data = client.get("/api/status").get_json()["data"]
    assert {"docker", "qemu", "host"} <= data.keys() and data["host"]["cpus"] >= 1


def test_tc_a03_invalid_vm_returns_400_with_message(client):
    r = client.post("/api/vms", json={"name": "bad name", "cpus": 1, "memory": 512, "disk": 1})
    assert r.status_code == 400
    assert r.get_json() == {"ok": False, "error": r.get_json()["error"], "kind": "validation"}
    assert "not valid" in r.get_json()["error"]


@requires_qemu
def test_tc_a04_create_list_delete_vm(client):
    r = client.post("/api/vms", json={"name": "api-vm", "cpus": 1, "memory": "256M", "disk": "1G", "display": "headless"})
    assert r.status_code == 201 and r.get_json()["data"]["status"] == "stopped"
    assert [v["name"] for v in client.get("/api/vms").get_json()["data"]] == ["api-vm"]
    assert client.delete("/api/vms/api-vm").status_code == 200
    assert client.get("/api/vms").get_json()["data"] == []


@requires_qemu
def test_tc_a05_upload_config_file(client):
    cfg = json.dumps({"vms": [{"name": "u1", "cpus": 1, "memory": 256, "disk": 1}, {"name": "u2", "cpus": 1, "memory": 256, "disk": 1}]})
    r = client.post("/api/vms/config", data={"file": (io.BytesIO(cfg.encode()), "vms.json")}, content_type="multipart/form-data")
    assert r.status_code == 201 and [v["name"] for v in r.get_json()["data"]] == ["u1", "u2"]


def test_tc_a06_upload_invalid_config(client):
    r = client.post("/api/vms/config", data={"file": (io.BytesIO(b"{oops"), "vms.json")}, content_type="multipart/form-data")
    assert r.status_code == 400 and "not valid" in r.get_json()["error"]


def test_tc_a07_dockerfile_endpoints(client, tmp_path):
    r = client.post("/api/dockerfile", json={"path": str(tmp_path) + "/", "content": "FROM alpine:3.20\nCMD sh"})
    assert r.status_code == 201
    path = r.get_json()["data"]["path"]
    assert client.get(f"/api/dockerfile?path={path}").get_json()["data"]["content"].startswith("FROM alpine")
    assert client.post("/api/dockerfile", json={"path": path, "content": "FROM a:1\nCMD sh"}).status_code == 400


def test_tc_a08_docker_failure_returns_502(client, monkeypatch):
    def boom(term, limit=25):
        raise CommandError("Docker Hub could not be reached.", "docker search x")
    monkeypatch.setattr(dm, "search_hub", boom)
    r = client.get("/api/hub/search?q=nginx")
    assert r.status_code == 502 and r.get_json()["command"] == "docker search x"


def test_tc_a09_unknown_endpoint_is_json_404(client):
    r = client.get("/api/nope")
    assert r.status_code == 404 and r.get_json()["ok"] is False


def test_tc_a10_command_history_is_recorded(client):
    import sys
    from cms import runner
    last = (runner.history() or [{"id": 0}])[-1]["id"]
    runner.run([sys.executable, "-c", "print('hello from cms')"])
    with pytest.raises(CommandError):
        runner.run([sys.executable, "-c", "import sys; sys.exit(3)"])
    hist = client.get(f"/api/history?since={last}").get_json()["data"]
    assert [h["ok"] for h in hist] == [True, False]
    assert "hello from cms" in hist[0]["output"] and hist[1]["returncode"] == 3


def test_tc_a11_team_defaults_and_save(client):
    team = client.get("/api/team").get_json()["data"]
    assert team["members"] == [] and team["supervisor"] == "Dr. Mohamed ElGazzar"
    r = client.put("/api/team", json={"password": "12345", "project": "Cloud Management System", "course": "Cloud Computing",
                                      "supervisor": "Dr. Mohamed ElGazzar",
                                      "members": [{"name": "  Youssef   Ahmed ", "student_id": "2021001"},
                                                  {"name": "يوسف أحمد", "student_id": ""},
                                                  {"name": "", "student_id": ""}]})
    assert r.status_code == 200
    saved = client.get("/api/team").get_json()["data"]["members"]
    assert saved == [{"name": "Youssef Ahmed", "student_id": "2021001"}, {"name": "يوسف أحمد", "student_id": ""}]


def test_tc_a12_team_validation(client):
    r = client.put("/api/team", json={"password": "12345", "members": [{"name": "", "student_id": "123"}]})
    assert r.status_code == 400 and "no name" in r.get_json()["error"]
    r = client.put("/api/team", json={"password": "12345", "members": [{"name": "<script>"}]})
    assert r.status_code == 400
    r = client.put("/api/team", json={"password": "12345", "members": [{"name": f"M{i}"} for i in range(13)]})
    assert r.status_code == 400 and "at most 12" in r.get_json()["error"]


def test_tc_a13_team_needs_password(client):
    assert client.post("/api/team/unlock", json={"password": "12345"}).status_code == 200
    for bad in ({"password": "1234"}, {"password": ""}, {}):
        r = client.post("/api/team/unlock", json=bad)
        assert r.status_code == 403 and "Wrong password" in r.get_json()["error"]
    r = client.put("/api/team", json={"password": "wrong", "members": [{"name": "Intruder"}]})
    assert r.status_code == 403
    r = client.put("/api/team", json={"members": [{"name": "Intruder"}]})
    assert r.status_code == 403
    assert client.get("/api/team").get_json()["data"]["members"] == []
