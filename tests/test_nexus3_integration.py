import os
from pathlib import Path

import pytest
from packaging.version import Version

import vvm.install as install

NEXUS3_URL = os.getenv("VVM_NEXUS3_URL")

pytestmark = pytest.mark.skipif(
    not NEXUS3_URL,
    reason="VVM_NEXUS3_URL is not set",
)


@pytest.fixture(autouse=True)
def reset_install_cache(monkeypatch):
    monkeypatch.setattr(install, "_installable_vyper_versions", {})
    yield
    install._installable_vyper_versions = {}


def test_nexus3_lists_versions_and_installs_stub(tmp_path):
    assert NEXUS3_URL is not None
    versions = install.get_installable_vyper_versions(artifact_base_url=NEXUS3_URL)
    assert Version("0.4.0") in versions
    assert Version("0.3.10") in versions

    installed = install.install_vyper(
        "0.4.0",
        vvm_binary_path=tmp_path,
        validate=False,
        artifact_base_url=NEXUS3_URL,
    )
    assert installed == Version("0.4.0")

    binary = Path(tmp_path).joinpath("vyper-0.4.0")
    if install._get_os_name() == "windows":
        binary = binary.with_name(f"{binary.name}.exe")
    assert binary.read_bytes() == b"vyper-stub-0.4.0"
