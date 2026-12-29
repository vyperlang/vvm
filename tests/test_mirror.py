import json
from typing import Dict, Optional
from urllib.parse import quote

import pytest
from packaging.version import Version

import vvm.install as install
from vvm.exceptions import VyperInstallationError

BASE_URL = "https://artifacts.example/vyper"
ASSET_HASH = "e9db8d9f"


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        payload: Optional[object] = None,
        content: bytes = b"",
        headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        self.content = content
        self.headers = headers or {}
        if isinstance(payload, (dict, list)):
            self.text = json.dumps(payload)
        elif isinstance(payload, str):
            self.text = payload
        else:
            self.text = content.decode("utf-8", "replace") if content else ""

    def json(self) -> object:
        if isinstance(self._payload, (dict, list)):
            return self._payload
        return json.loads(self.text)


def _os_asset(version: str, commit: Optional[str] = ASSET_HASH) -> str:
    os_name = install._get_os_name()
    suffix = f"{os_name}.exe" if os_name == "windows" else os_name
    if commit:
        return f"vyper.{version}+commit.{commit}.{suffix}"
    return f"vyper.{version}.{suffix}"


def _html_listing(*names: str) -> str:
    links = "\n".join(f'<a href="{name}">{name}</a>' for name in names)
    return f"<html><body>{links}</body></html>"


@pytest.fixture(autouse=True)
def reset_install_cache(monkeypatch):
    monkeypatch.setattr(install, "_installable_vyper_versions", {})
    monkeypatch.delenv(install.VVM_BASE_URL_VARIABLE, raising=False)
    yield
    install._installable_vyper_versions = {}


def test_join_url_strips_trailing_slash_and_encodes_asset_name():
    asset = "vyper.0.4.0+commit.e9db8d9f.linux"
    url = install._join_url("https://artifacts.example/vyper/", "v0.4.0", asset)
    assert url == ("https://artifacts.example/vyper/v0.4.0/" + quote(asset, safe=""))
    assert "%2B" in url


def test_release_tag_matches_official_github_tags():
    assert install._release_tag_for_version(Version("0.4.0")) == "v0.4.0"
    assert install._release_tag_for_version(Version("0.4.0b1")) == "v0.4.0b1"
    assert install._release_tag_for_version(Version("0.3.10rc5")) == "v0.3.10rc5"
    assert install._release_tag_for_version(Version("0.1.0b16")) == "v0.1.0-beta.16"
    assert install._release_tag_for_version(Version("0.1.0-beta.17")) == "v0.1.0-beta.17"


def test_resolve_base_url_prefers_argument_over_env(monkeypatch):
    monkeypatch.setenv(install.VVM_BASE_URL_VARIABLE, "https://env.example/vyper/")
    assert install._resolve_base_url("https://arg.example/vyper/") == "https://arg.example/vyper"
    assert install._resolve_base_url(None) == "https://env.example/vyper"
    monkeypatch.delenv(install.VVM_BASE_URL_VARIABLE)
    assert install._resolve_base_url(None) is None


def test_default_install_still_uses_github_releases(monkeypatch, tmp_path):
    asset_name = _os_asset("0.4.0")
    download_url = "https://github.com/vyperlang/vyper/releases/download/v0.4.0/" + quote(
        asset_name, safe=""
    )
    requested = []

    def fake_get(url, headers=None, stream=False):
        requested.append(url)
        if url == install.GITHUB_RELEASES:
            return FakeResponse(
                payload=[
                    {
                        "tag_name": "v0.4.0",
                        "assets": [
                            {"name": asset_name, "browser_download_url": download_url},
                        ],
                    }
                ]
            )
        if url == download_url:
            return FakeResponse(content=b"github-binary")
        raise AssertionError(f"unexpected URL {url}")

    monkeypatch.setattr(install.SESSION, "get", fake_get)

    version = install.install_vyper("0.4.0", vvm_binary_path=tmp_path, validate=False)

    assert version == Version("0.4.0")
    assert install.GITHUB_RELEASES in requested
    assert download_url in requested
    binary = tmp_path.joinpath("vyper-0.4.0")
    if install._get_os_name() == "windows":
        binary = binary.with_name(f"{binary.name}.exe")
    assert binary.read_bytes() == b"github-binary"


def _mirror_get_factory(listings, downloads, requested):
    def fake_get(url, headers=None, stream=False):
        requested.append((url, headers))
        if url in listings:
            payload = listings[url]
            if isinstance(payload, int):
                return FakeResponse(status_code=payload, payload="")
            return FakeResponse(payload=payload)
        if url in downloads:
            return FakeResponse(content=downloads[url])
        raise AssertionError(f"unexpected URL {url}")

    return fake_get


def test_mirror_download_uses_listed_asset_name(monkeypatch, tmp_path):
    asset = _os_asset("0.4.0")
    download_url = install._join_url(BASE_URL, "v0.4.0", asset)
    listings = {
        f"{BASE_URL}/": _html_listing("v0.4.0", "v0.3.10"),
        f"{BASE_URL}/v0.4.0/": _html_listing(asset, _os_asset("0.4.0").replace("linux", "darwin")),
    }
    requested = []
    monkeypatch.setattr(
        install.SESSION,
        "get",
        _mirror_get_factory(listings, {download_url: b"mirror-binary"}, requested),
    )

    version = install.install_vyper(
        "0.4.0",
        vvm_binary_path=tmp_path,
        validate=False,
        base_url=f"{BASE_URL}/",
        headers={"Authorization": "Bearer corp"},
    )

    assert version == Version("0.4.0")
    urls = [url for url, _headers in requested]
    assert download_url in urls
    assert all(install.GITHUB_RELEASES not in url for url in urls)
    assert all("api.github.com" not in url for url in urls)
    assert requested[-1][1] == {"Authorization": "Bearer corp"}
    binary = tmp_path.joinpath("vyper-0.4.0")
    if install._get_os_name() == "windows":
        binary = binary.with_name(f"{binary.name}.exe")
    assert binary.read_bytes() == b"mirror-binary"


def test_mirror_download_from_environment_variable(monkeypatch, tmp_path):
    monkeypatch.setenv(install.VVM_BASE_URL_VARIABLE, f"{BASE_URL}/")
    asset = _os_asset("0.3.1", commit=None)
    download_url = install._join_url(BASE_URL, "v0.3.1", asset)
    listings = {
        f"{BASE_URL}/": 404,
        f"{BASE_URL}/v0.3.1/": json.dumps([asset]),
    }
    requested = []
    monkeypatch.setattr(
        install.SESSION,
        "get",
        _mirror_get_factory(listings, {download_url: b"legacy-binary"}, requested),
    )

    install.install_vyper("0.3.1", vvm_binary_path=tmp_path, validate=False)

    urls = [url for url, _headers in requested]
    assert f"{BASE_URL}/v0.3.1/" in urls
    assert download_url in urls


def test_mirror_beta_tag_folder_when_base_listing_unavailable(monkeypatch, tmp_path):
    asset = _os_asset("0.1.0-beta.16", commit="5e4a94a")
    download_url = install._join_url(BASE_URL, "v0.1.0-beta.16", asset)
    listings = {
        f"{BASE_URL}/": 404,
        f"{BASE_URL}/v0.1.0-beta.16/": _html_listing(asset),
    }
    requested = []
    monkeypatch.setattr(
        install.SESSION,
        "get",
        _mirror_get_factory(listings, {download_url: b"beta-binary"}, requested),
    )

    install.install_vyper(
        "0.1.0b16",
        vvm_binary_path=tmp_path,
        validate=False,
        base_url=BASE_URL,
    )

    urls = [url for url, _headers in requested]
    assert f"{BASE_URL}/v0.1.0-beta.16/" in urls
    assert download_url in urls
    assert f"{BASE_URL}/v0.1.0b16/" not in urls


def test_get_installable_versions_from_mirror(monkeypatch):
    linux_040 = _os_asset("0.4.0")
    linux_0310 = _os_asset("0.3.10", commit="91361694")
    listings = {
        f"{BASE_URL}/": {
            "children": [{"uri": "/v0.4.0", "folder": True}, {"uri": "/v0.3.10", "folder": True}]
        },
        f"{BASE_URL}/v0.4.0/": [linux_040],
        f"{BASE_URL}/v0.3.10/": [linux_0310],
    }
    requested = []
    monkeypatch.setattr(install.SESSION, "get", _mirror_get_factory(listings, {}, requested))

    versions = install.get_installable_vyper_versions(base_url=BASE_URL)

    assert versions == [Version("0.4.0"), Version("0.3.10")]
    urls = [url for url, _headers in requested]
    assert all("api.github.com" not in url for url in urls)


def test_mirror_listing_failure_explains_commit_hash(monkeypatch, tmp_path):
    listings = {
        f"{BASE_URL}/": 404,
        f"{BASE_URL}/v0.4.0/": 403,
    }
    requested = []
    monkeypatch.setattr(install.SESSION, "get", _mirror_get_factory(listings, {}, requested))

    with pytest.raises(VyperInstallationError, match="commit hash"):
        install.install_vyper("0.4.0", vvm_binary_path=tmp_path, validate=False, base_url=BASE_URL)


def test_argument_base_url_overrides_environment(monkeypatch, tmp_path):
    monkeypatch.setenv(install.VVM_BASE_URL_VARIABLE, "https://env.example/vyper")
    asset = _os_asset("0.4.0")
    download_url = install._join_url(BASE_URL, "v0.4.0", asset)
    listings = {
        f"{BASE_URL}/": _html_listing("v0.4.0"),
        f"{BASE_URL}/v0.4.0/": _html_listing(asset),
    }
    requested = []
    monkeypatch.setattr(
        install.SESSION,
        "get",
        _mirror_get_factory(listings, {download_url: b"arg-binary"}, requested),
    )

    install.install_vyper(
        "0.4.0",
        vvm_binary_path=tmp_path,
        validate=False,
        base_url=BASE_URL,
    )

    urls = [url for url, _headers in requested]
    assert all("env.example" not in url for url in urls)
    assert download_url in urls
