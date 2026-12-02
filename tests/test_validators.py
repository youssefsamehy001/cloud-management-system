"""TC-V: input validation."""

import pytest

from cms import validators as v
from cms.validators import ValidationError


@pytest.mark.parametrize("value,expected", [
    (2048, 2048), ("2048", 2048), ("2G", 2048), ("2GB", 2048), ("512M", 512), ("1.5G", 1536), ("2 GiB", 2048),
])
def test_tc_v01_memory_sizes_are_parsed(value, expected):
    assert v.parse_size(value, "M", "Memory") == expected


@pytest.mark.parametrize("value,expected", [(20, 20), ("20", 20), ("20G", 20), ("1T", 1024), ("2048M", 2)])
def test_tc_v02_disk_sizes_are_parsed(value, expected):
    assert v.parse_size(value, "G", "Disk") == expected


@pytest.mark.parametrize("bad", ["lots", "", "-1G", "2X", None, True])
def test_tc_v03_bad_sizes_are_rejected(bad):
    with pytest.raises(ValidationError):
        v.parse_size(bad, "M", "Memory")


def test_tc_v04_cpu_limits():
    assert v.validate_cpus(1) == 1
    with pytest.raises(ValidationError, match="at least 1"):
        v.validate_cpus(0)
    with pytest.raises(ValidationError, match="more than this host"):
        v.validate_cpus(v.host_cpu_count() + 1)
    with pytest.raises(ValidationError, match="whole number"):
        v.validate_cpus("two")


def test_tc_v05_memory_limits():
    with pytest.raises(ValidationError, match="at least"):
        v.validate_memory(64)
    with pytest.raises(ValidationError, match="more than this host"):
        v.validate_memory(f"{v.host_memory_mb() + 1024}M")


def test_tc_v06_disk_limits():
    with pytest.raises(ValidationError):
        v.validate_disk(0)
    with pytest.raises(ValidationError):
        v.validate_disk("5000G")


@pytest.mark.parametrize("name", ["web", "web-server", "db_01", "vm.test", "A1"])
def test_tc_v07_valid_names(name):
    assert v.validate_name(name) == name


@pytest.mark.parametrize("name", ["", "  ", "bad name", "-start", "a" * 70, "x/y", "rm;ls"])
def test_tc_v08_invalid_names(name):
    with pytest.raises(ValidationError):
        v.validate_name(name)


@pytest.mark.parametrize("ref", ["nginx", "nginx:alpine", "user/app:1.0", "localhost:5000/team/app:v2", "my-app_2:latest"])
def test_tc_v09_valid_image_references(ref):
    assert v.validate_image_ref(ref) == ref


@pytest.mark.parametrize("ref", ["", "MyApp", "app:", "app::1", "with space", "app:tag with space"])
def test_tc_v10_invalid_image_references(ref):
    with pytest.raises(ValidationError):
        v.validate_image_ref(ref)


def test_tc_v11_search_terms():
    assert v.validate_search_term(" nginx ") == "nginx"
    with pytest.raises(ValidationError):
        v.validate_search_term("")
    with pytest.raises(ValidationError):
        v.validate_search_term("nginx; rm -rf /")
