"""TC-D: Docker features. Unit tests use a fake docker CLI; integration tests use the real daemon."""

import json
import os
import subprocess
import uuid

import pytest

from cms import docker_manager as dm
from cms.runner import CommandError
from cms.validators import ValidationError
from conftest import FakeProc, requires_docker


# ------------------------------------------------------------------ Dockerfile
def test_tc_d01_create_dockerfile_in_folder(tmp_path):
    r = dm.create_dockerfile(str(tmp_path / "app") + "/", "FROM alpine:3.20\nCMD [\"echo\", \"hi\"]")
    assert r["path"].endswith(os.path.join("app", "Dockerfile"))
    assert open(r["path"]).read() == 'FROM alpine:3.20\nCMD ["echo", "hi"]\n'
    assert r["warnings"] == []


def test_tc_d02_dockerfile_must_start_with_from(tmp_path):
    with pytest.raises(ValidationError, match="must start with a FROM"):
        dm.create_dockerfile(str(tmp_path / "Dockerfile"), "RUN echo hi\nFROM alpine")
    with pytest.raises(ValidationError, match="empty"):
        dm.create_dockerfile(str(tmp_path / "Dockerfile"), "# only a comment\n")
    dm.lint_dockerfile("ARG V=3.20\nFROM alpine:${V}\nCMD sh")  # ARG before FROM is allowed


def test_tc_d03_dockerfile_warnings():
    w = dm.lint_dockerfile("FROM alpine\nRUNN echo hi\n")
    assert any("Unknown instruction" in x for x in w)
    assert any("CMD or ENTRYPOINT" in x for x in w)
    assert any("version tag" in x for x in w)


def test_tc_d04_existing_dockerfile_not_overwritten(tmp_path):
    p = str(tmp_path / "Dockerfile")
    dm.create_dockerfile(p, "FROM alpine:3.20\nCMD sh")
    with pytest.raises(ValidationError, match="already exists"):
        dm.create_dockerfile(p, "FROM alpine:3.19\nCMD sh")
    dm.create_dockerfile(p, "FROM alpine:3.19\nCMD sh", overwrite=True)
    assert "3.19" in open(p).read()


def test_tc_d05_templates_are_valid():
    for key, tpl in dm.TEMPLATES.items():
        dm.lint_dockerfile(tpl["content"])  # must not raise


# ---------------------------------------------------------------- parsing (fake)
IMAGES = "\n".join(json.dumps(x) for x in [
    {"Repository": "nginx", "Tag": "alpine", "ID": "aaa111", "CreatedSince": "2 days ago", "Size": "45MB"},
    {"Repository": "myapp", "Tag": "1.0", "ID": "bbb222", "CreatedSince": "1 hour ago", "Size": "120MB"},
    {"Repository": "myapp", "Tag": "latest", "ID": "ccc333", "CreatedSince": "1 hour ago", "Size": "120MB"},
])


def test_tc_d06_list_images_parses_json(fake_docker):
    fake_docker.responses["images"] = FakeProc(IMAGES)
    imgs = dm.list_images()
    assert [i["reference"] for i in imgs] == ["nginx:alpine", "myapp:1.0", "myapp:latest"]


@pytest.mark.parametrize("term,expected", [
    ("myapp", ["myapp:1.0", "myapp:latest"]),
    ("myapp:1", ["myapp:1.0"]),
    (":latest", ["myapp:latest"]),
    ("NGINX", ["nginx:alpine"]),
    ("redis", []),
])
def test_tc_d07_search_local_images(fake_docker, term, expected):
    fake_docker.responses["images"] = FakeProc(IMAGES)
    assert [i["reference"] for i in dm.search_local_images(term)] == expected


def test_tc_d08_list_running_containers(fake_docker):
    fake_docker.responses["ps"] = FakeProc(json.dumps({"ID": "abc123def456", "Names": "web", "Image": "nginx:alpine",
                                                       "Status": "Up 3 minutes", "Ports": "0.0.0.0:8080->80/tcp", "Command": "\"nginx\""}))
    c = dm.list_running_containers()[0]
    assert c["name"] == "web" and c["ports"].startswith("0.0.0.0:8080") and c["command"] == "nginx"


def test_tc_d09_stop_container_by_name_or_prefix(fake_docker):
    fake_docker.responses["ps"] = FakeProc(json.dumps({"ID": "abc123def456", "Names": "web", "Image": "nginx"}))
    assert dm.stop_container("web")["id"] == "abc123def456"
    assert dm.stop_container("abc1")["name"] == "web"
    assert ["docker", "stop", "-t", "10", "abc123def456"] in fake_docker.calls
    with pytest.raises(ValidationError, match="No running container"):
        dm.stop_container("nothere")


def test_tc_d10_search_docker_hub(fake_docker):
    fake_docker.responses["search"] = FakeProc("\n".join(json.dumps(x) for x in [
        {"Name": "nginx", "Description": "Official build of Nginx.", "StarCount": "20000", "IsOfficial": "[OK]"},
        {"Name": "bitnami/nginx", "Description": "Bitnami nginx", "StarCount": 190, "IsOfficial": ""},
    ]))
    rows = dm.search_hub("nginx")
    assert rows[0] == {"name": "nginx", "description": "Official build of Nginx.", "stars": 20000, "official": True}
    assert rows[1]["official"] is False
    assert fake_docker.calls[-1][:2] == ["docker", "search"] and fake_docker.calls[-1][-1] == "nginx"


def test_tc_d11_pull_adds_latest_and_reads_digest(fake_docker):
    fake_docker.responses["pull"] = FakeProc("latest: Pulling from library/alpine\nDigest: sha256:" + "a" * 64 + "\nStatus: Downloaded")
    r = dm.pull_image("alpine")
    assert r["reference"] == "alpine:latest" and r["digest"] == "sha256:" + "a" * 64


def test_tc_d12_daemon_not_running_message(fake_docker):
    fake_docker.responses["images"] = CommandError("Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?")
    with pytest.raises(CommandError, match="Docker is not running"):
        dm.list_images()


def test_tc_d13_hub_unreachable_and_unknown_image(fake_docker):
    fake_docker.responses["search"] = CommandError('Get "https://index.docker.io/v1/search": dial tcp: lookup index.docker.io: no such host')
    with pytest.raises(CommandError, match="could not be reached"):
        dm.search_hub("nginx")
    fake_docker.responses["pull"] = CommandError("pull access denied for nosuchimage, repository does not exist")
    with pytest.raises(CommandError, match="does not exist on Docker Hub"):
        dm.pull_image("nosuchimage")


def test_tc_d14_build_validates_inputs(tmp_path):
    with pytest.raises(ValidationError, match="Dockerfile not found"):
        dm.build_image(str(tmp_path / "missing"), "app:1")
    df = dm.create_dockerfile(str(tmp_path) + "/", "FROM alpine:3.20\nCMD sh")["path"]
    with pytest.raises(ValidationError, match="not a valid Docker reference"):
        dm.build_image(df, "Bad Name")


# ------------------------------------------------------------ real Docker daemon
@pytest.fixture
def base_image():
    """A tiny local base image, so integration tests work without Docker Hub."""
    for ref in ("localbase:1.0", "busybox:latest", "alpine:latest"):
        if subprocess.run(["docker", "image", "inspect", ref], capture_output=True).returncode == 0:
            return ref
    # Otherwise any local alpine or busybox image will do (e.g. alpine:3.20).
    out = subprocess.run(["docker", "images", "--format", "{{.Repository}}:{{.Tag}}"], capture_output=True, text=True).stdout
    for ref in out.split():
        if ref.split(":")[0] in ("alpine", "busybox") and not ref.endswith(":<none>"):
            return ref
    pytest.skip("No small base image available locally (run: docker pull alpine)")


@requires_docker
def test_tc_d15_full_docker_workflow(tmp_path, base_image):
    tag = f"cms-test-{uuid.uuid4().hex[:6]}:1.0"
    name = f"cms-test-{uuid.uuid4().hex[:6]}"
    df = dm.create_dockerfile(str(tmp_path) + "/", f'FROM {base_image}\nCMD ["sleep", "300"]\n')["path"]
    try:
        built = dm.build_image(df, tag)                                    # build
        assert built["image_id"].startswith("sha256:")
        assert tag in [i["reference"] for i in dm.list_images()]           # list
        assert [i["reference"] for i in dm.search_local_images(tag)] == [tag]   # search
        dm.run_container(tag, name=name)                                   # run
        assert name in [c["name"] for c in dm.list_running_containers()]   # list running
        dm.stop_container(name)                                            # stop
        assert name not in [c["name"] for c in dm.list_running_containers()]
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        subprocess.run(["docker", "rmi", "-f", tag], capture_output=True)


@requires_docker
def test_tc_d16_build_error_is_reported(tmp_path):
    df = dm.create_dockerfile(str(tmp_path) + "/", "FROM localbase:1.0\nRUN exit 3\n")["path"]
    with pytest.raises(CommandError):
        dm.build_image(df, "cms-should-fail:1")
