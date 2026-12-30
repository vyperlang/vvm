from pathlib import Path
from typing import Dict, Optional
from urllib.parse import quote

import pytest
from packaging.version import Version

import vvm.install as install
from vvm.exceptions import VyperInstallationError

BASE_URL = "https://artifacts.example/vyper"
ASSET_HASH = "e9db8d9f"
FIXTURES = Path(__file__).parent.joinpath("fixtures")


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
        if isinstance(payload, str):
            self.text = payload
        else:
            self.text = content.decode("utf-8", "replace") if content else ""

    def json(self) -> object:
        if isinstance(self._payload, (dict, list)):
            return self._payload
        raise ValueError("response is not JSON")


def _os_asset(version: str, commit: Optional[str] = ASSET_HASH) -> str:
    os_name = install._get_os_name()
    suffix = f"{os_name}.exe" if os_name == "windows" else os_name
    if commit:
        return f"vyper.{version}+commit.{commit}.{suffix}"
    return f"vyper.{version}.{suffix}"


def _other_os_asset(version: str) -> str:
    os_name = install._get_os_name()
    other = "darwin" if os_name != "darwin" else "linux"
    return f"vyper.{version}+commit.{ASSET_HASH}.{other}"


def _html_links(*hrefs: str) -> str:
    links = "\n".join(f'<a href="{href}">{href}</a>' for href in hrefs)
    return f"<html><body>{links}</body></html>"


def _nexus_index(*hrefs: str) -> str:
    rows = "\n".join(f'<tr><td><a href="{href}">{href}</a></td></tr>' for href in hrefs)
    return (
        "<!DOCTYPE html><html><head><title>vyper - Sonatype Nexus Repository</title></head>"
        f"<body><h1>vyper</h1><table>{rows}</table></body></html>"
    )


def _artifactory_index(*hrefs: str) -> str:
    links = "\n".join(f'<a href="{href}">{href.rstrip("/").split("/")[-1]}/</a>' for href in hrefs)
    return (
        "<html><head><title>vyper-generic</title></head>"
        f"<body><h2>vyper-generic</h2><pre>{links}</pre></body></html>"
    )


def _nginx_index(*hrefs: str) -> str:
    links = "\n".join(f'<a href="{href}">{href}</a>' for href in hrefs)
    return (
        "<html><head><title>Index of /vyper/</title></head>"
        f"<body><h1>Index of /vyper/</h1><hr><pre>{links}</pre><hr></body></html>"
    )


def _apache_index(*hrefs: str) -> str:
    rows = "\n".join(f'<tr><td><a href="{href}">{href}</a></td></tr>' for href in hrefs)
    return (
        "<html><head><title>Index of /vyper</title></head><body>"
        "<h1>Index of /vyper</h1><table>"
        '<tr><th><a href="?C=N;O=D">Name</a></th></tr>'
        f"{rows}</table></body></html>"
    )


@pytest.fixture(autouse=True)
def reset_install_cache(monkeypatch):
    monkeypatch.setattr(install, "_installable_vyper_versions", {})
    monkeypatch.delenv(install.VVM_ARTIFACT_BASE_URL_VARIABLE, raising=False)
    yield
    install._installable_vyper_versions = {}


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


def _binary_path(tmp_path, version: str):
    binary = tmp_path.joinpath(f"vyper-{version}")
    if install._get_os_name() == "windows":
        binary = binary.with_name(f"{binary.name}.exe")
    return binary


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


def test_resolve_artifact_base_url_prefers_argument_over_env(monkeypatch):
    monkeypatch.setenv(install.VVM_ARTIFACT_BASE_URL_VARIABLE, "https://env.example/vyper/")
    assert (
        install._resolve_artifact_base_url("https://arg.example/vyper/")
        == "https://arg.example/vyper"
    )
    assert install._resolve_artifact_base_url(None) == "https://env.example/vyper"
    monkeypatch.delenv(install.VVM_ARTIFACT_BASE_URL_VARIABLE)
    assert install._resolve_artifact_base_url(None) is None


@pytest.mark.parametrize(
    "href,expected",
    [
        ("v0.4.0/", "v0.4.0"),
        ("v0.4.0", "v0.4.0"),
        ("/repository/vyper/v0.4.0/", "v0.4.0"),
        ("https://nexus.example/repository/vyper/v0.4.0/", "v0.4.0"),
        ("vyper.0.4.0%2Bcommit.e9db8d9f.linux", "vyper.0.4.0+commit.e9db8d9f.linux"),
        ("../", None),
        ("..", None),
        ("Parent Directory", None),
        ("?C=N;O=D", None),
        ("#top", None),
    ],
)
def test_index_entry_name_handles_relative_absolute_and_parent_hrefs(href, expected):
    assert install._index_entry_name(href) == expected


def test_extract_html_index_ignores_parent_and_non_matching_entries():
    html = _apache_index("../", "Parent Directory", "v0.4.0/", "README.txt", "?C=N;O=D")
    names = install._extract_html_index_names(html)
    assert "v0.4.0" in names
    assert "README.txt" in names
    assert ".." not in names
    assert "Parent Directory" not in names
    assert install._listed_version_entries(names) == ["v0.4.0"]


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
    assert _binary_path(tmp_path, "0.4.0").read_bytes() == b"github-binary"


@pytest.mark.parametrize(
    "index_factory,base_hrefs,asset_hrefs",
    [
        (
            _nexus_index,
            ("../", "v0.4.0/", "v0.3.10/", "README.txt"),
            None,
        ),
        (
            _artifactory_index,
            (
                "../",
                "/artifactory/vyper-generic/v0.4.0/",
                "https://artifactory.example/artifactory/vyper-generic/v0.3.10/",
            ),
            None,
        ),
        (
            _nginx_index,
            ("../", "v0.4.0/", "notes.txt"),
            None,
        ),
        (
            _apache_index,
            ("/vyper/", "v0.4.0/", "checksums.txt"),
            None,
        ),
    ],
)
def test_mirror_download_from_html_index_styles(
    monkeypatch, tmp_path, index_factory, base_hrefs, asset_hrefs
):
    asset = _os_asset("0.4.0")
    download_url = install._join_url(BASE_URL, "v0.4.0", asset)
    if asset_hrefs is None:
        if index_factory is _artifactory_index:
            asset_hrefs = (
                "../",
                f"/artifactory/vyper-generic/v0.4.0/{quote(asset, safe='')}",
                _other_os_asset("0.4.0"),
            )
        elif index_factory is _apache_index:
            asset_hrefs = ("/vyper/v0.4.0/", quote(asset, safe=""), "SHA256SUMS")
        else:
            asset_hrefs = ("../", quote(asset, safe=""), _other_os_asset("0.4.0"))

    listings = {
        f"{BASE_URL}/": index_factory(*base_hrefs),
        f"{BASE_URL}/v0.4.0/": index_factory(*asset_hrefs),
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
        artifact_base_url=f"{BASE_URL}/",
        headers={"Authorization": "Bearer corp"},
    )

    assert version == Version("0.4.0")
    urls = [url for url, _headers in requested]
    assert download_url in urls
    assert all("api.github.com" not in url for url in urls)
    assert requested[-1][1] == {"Authorization": "Bearer corp"}
    assert _binary_path(tmp_path, "0.4.0").read_bytes() == b"mirror-binary"


def test_mirror_download_from_environment_variable(monkeypatch, tmp_path):
    monkeypatch.setenv(install.VVM_ARTIFACT_BASE_URL_VARIABLE, f"{BASE_URL}/")
    asset = _os_asset("0.3.1", commit=None)
    download_url = install._join_url(BASE_URL, "v0.3.1", asset)
    listings = {
        f"{BASE_URL}/": 404,
        f"{BASE_URL}/v0.3.1/": _nginx_index("../", asset),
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
        f"{BASE_URL}/v0.1.0-beta.16/": _html_links(asset),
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
        artifact_base_url=BASE_URL,
    )

    urls = [url for url, _headers in requested]
    assert f"{BASE_URL}/v0.1.0-beta.16/" in urls
    assert download_url in urls
    assert f"{BASE_URL}/v0.1.0b16/" not in urls


def test_get_installable_versions_from_html_index(monkeypatch):
    asset_040 = _os_asset("0.4.0")
    asset_0310 = _os_asset("0.3.10", commit="91361694")
    listings = {
        f"{BASE_URL}/": _nexus_index("../", "v0.4.0/", "v0.3.10/", "README.txt"),
        f"{BASE_URL}/v0.4.0/": _nexus_index("../", asset_040, _other_os_asset("0.4.0")),
        f"{BASE_URL}/v0.3.10/": _nexus_index("../", asset_0310),
    }
    requested = []
    monkeypatch.setattr(install.SESSION, "get", _mirror_get_factory(listings, {}, requested))

    versions = install.get_installable_vyper_versions(artifact_base_url=BASE_URL)

    assert versions == [Version("0.4.0"), Version("0.3.10")]
    urls = [url for url, _headers in requested]
    assert all("api.github.com" not in url for url in urls)


def test_base_listing_http_failure_explains_html_index(monkeypatch):
    listings = {f"{BASE_URL}/": 404}
    requested = []
    monkeypatch.setattr(install.SESSION, "get", _mirror_get_factory(listings, {}, requested))

    with pytest.raises(ConnectionError, match="browsable HTML directory index") as excinfo:
        install.get_installable_vyper_versions(artifact_base_url=BASE_URL)
    assert "exact version can still be installed" in str(excinfo.value)


def test_base_listing_without_version_folders_explains_html_index(monkeypatch):
    listings = {f"{BASE_URL}/": _nginx_index("../", "README.txt", "notes.txt")}
    requested = []
    monkeypatch.setattr(install.SESSION, "get", _mirror_get_factory(listings, {}, requested))

    with pytest.raises(ConnectionError, match="browsable HTML directory index") as excinfo:
        install.get_installable_vyper_versions(artifact_base_url=BASE_URL)
    assert "exact version can still be installed" in str(excinfo.value)


def test_version_folder_listing_failure_explains_html_index(monkeypatch, tmp_path):
    listings = {
        f"{BASE_URL}/": 404,
        f"{BASE_URL}/v0.4.0/": 403,
    }
    requested = []
    monkeypatch.setattr(install.SESSION, "get", _mirror_get_factory(listings, {}, requested))

    with pytest.raises(VyperInstallationError, match="browsable HTML directory index"):
        install.install_vyper(
            "0.4.0",
            vvm_binary_path=tmp_path,
            validate=False,
            artifact_base_url=BASE_URL,
        )


def test_version_folder_without_assets_explains_html_index(monkeypatch, tmp_path):
    listings = {
        f"{BASE_URL}/": _html_links("v0.4.0/"),
        f"{BASE_URL}/v0.4.0/": _html_links("../", "README.txt"),
    }
    requested = []
    monkeypatch.setattr(install.SESSION, "get", _mirror_get_factory(listings, {}, requested))

    with pytest.raises(VyperInstallationError, match="browsable HTML directory index"):
        install.install_vyper(
            "0.4.0",
            vvm_binary_path=tmp_path,
            validate=False,
            artifact_base_url=BASE_URL,
        )


def _fixture(name: str) -> str:
    return FIXTURES.joinpath(name).read_text()


@pytest.mark.parametrize(
    "base_fixture,version_fixture",
    [
        ("artifactory_base.html", "artifactory_version.html"),
        ("nexus2_base.html", "nexus2_version.html"),
        ("nexus3_base.html", "nexus3_version.html"),
    ],
)
def test_real_html_snapshots_list_versions_and_assets(base_fixture, version_fixture):
    base_names = install._extract_html_index_names(_fixture(base_fixture))
    version_names = install._extract_html_index_names(_fixture(version_fixture))

    assert set(install._listed_version_entries(base_names)) >= {"v0.4.0", "v0.3.10"}
    assert ".." not in base_names
    assert install._mirror_asset_name(version_names) == _os_asset("0.4.0")
    assert any(name.startswith("vyper.") for name in version_names)


@pytest.mark.parametrize(
    "base_fixture,version_fixture",
    [
        ("artifactory_base.html", "artifactory_version.html"),
        ("nexus2_base.html", "nexus2_version.html"),
        ("nexus3_base.html", "nexus3_version.html"),
    ],
)
def test_mirror_download_from_real_html_snapshots(
    monkeypatch, tmp_path, base_fixture, version_fixture
):
    asset = _os_asset("0.4.0")
    download_url = install._join_url(BASE_URL, "v0.4.0", asset)
    listings = {
        f"{BASE_URL}/": _fixture(base_fixture),
        f"{BASE_URL}/v0.4.0/": _fixture(version_fixture),
        f"{BASE_URL}/v0.3.10/": _html_links("../", "README.txt"),
        f"{BASE_URL}/v0.4.1/": _html_links("../", "README.txt"),
    }
    requested = []
    monkeypatch.setattr(
        install.SESSION,
        "get",
        _mirror_get_factory(listings, {download_url: b"snapshot-binary"}, requested),
    )

    install.install_vyper(
        "0.4.0",
        vvm_binary_path=tmp_path,
        validate=False,
        artifact_base_url=BASE_URL,
    )

    assert _binary_path(tmp_path, "0.4.0").read_bytes() == b"snapshot-binary"
    urls = [url for url, _headers in requested]
    assert download_url in urls


@pytest.mark.parametrize(
    "listing_url,expected",
    [
        (
            "https://nexus.example/repository/vyper/",
            "https://nexus.example/service/rest/repository/browse/vyper/",
        ),
        (
            "https://nexus.example/repository/vyper/v0.4.0/",
            "https://nexus.example/service/rest/repository/browse/vyper/v0.4.0/",
        ),
        (
            "https://nexus.example/nexus/repository/vyper/v0.4.0/",
            "https://nexus.example/nexus/service/rest/repository/browse/vyper/v0.4.0/",
        ),
        ("https://artifacts.example/vyper/v0.4.0/", None),
    ],
)
def test_nexus3_browse_url_mapping(listing_url, expected):
    assert install._nexus3_browse_url(listing_url) == expected


def test_nexus3_listing_retries_browse_url_and_downloads_from_repository(monkeypatch, tmp_path):
    base = "https://nexus.example/repository/vyper"
    asset = _os_asset("0.4.0")
    download_url = install._join_url(base, "v0.4.0", asset)
    listings = {
        f"{base}/": 404,
        "https://nexus.example/service/rest/repository/browse/vyper/": _html_links(
            "../", "v0.4.0/", "README.txt"
        ),
        f"{base}/v0.4.0/": 404,
        "https://nexus.example/service/rest/repository/browse/vyper/v0.4.0/": _html_links(
            "../", asset, _other_os_asset("0.4.0")
        ),
    }
    requested = []
    monkeypatch.setattr(
        install.SESSION,
        "get",
        _mirror_get_factory(listings, {download_url: b"nexus3-binary"}, requested),
    )

    versions = install.get_installable_vyper_versions(artifact_base_url=base)
    assert versions == [Version("0.4.0")]

    install.install_vyper(
        "0.4.0",
        vvm_binary_path=tmp_path,
        validate=False,
        artifact_base_url=base,
    )

    urls = [url for url, _headers in requested]
    assert f"{base}/" in urls
    assert "https://nexus.example/service/rest/repository/browse/vyper/" in urls
    assert f"{base}/v0.4.0/" in urls
    assert "https://nexus.example/service/rest/repository/browse/vyper/v0.4.0/" in urls
    assert download_url in urls
    assert _binary_path(tmp_path, "0.4.0").read_bytes() == b"nexus3-binary"


def test_nexus3_browse_retry_honors_context_path(monkeypatch, tmp_path):
    base = "https://nexus.example/nexus/repository/vyper"
    asset = _os_asset("0.4.0")
    download_url = install._join_url(base, "v0.4.0", asset)
    listings = {
        f"{base}/": 404,
        "https://nexus.example/nexus/service/rest/repository/browse/vyper/": _html_links("v0.4.0/"),
        f"{base}/v0.4.0/": 404,
        "https://nexus.example/nexus/service/rest/repository/browse/vyper/v0.4.0/": _html_links(
            asset
        ),
    }
    requested = []
    monkeypatch.setattr(
        install.SESSION,
        "get",
        _mirror_get_factory(listings, {download_url: b"context-binary"}, requested),
    )

    install.install_vyper(
        "0.4.0",
        vvm_binary_path=tmp_path,
        validate=False,
        artifact_base_url=base,
    )

    urls = [url for url, _headers in requested]
    assert "https://nexus.example/nexus/service/rest/repository/browse/vyper/v0.4.0/" in urls
    assert download_url in urls
    assert _binary_path(tmp_path, "0.4.0").read_bytes() == b"context-binary"


def test_nexus3_listing_error_when_repository_and_browse_fail(monkeypatch, tmp_path):
    base = "https://nexus.example/repository/vyper"
    listings = {
        f"{base}/": 404,
        "https://nexus.example/service/rest/repository/browse/vyper/": 404,
        f"{base}/v0.4.0/": 404,
        "https://nexus.example/service/rest/repository/browse/vyper/v0.4.0/": 403,
    }
    requested = []
    monkeypatch.setattr(install.SESSION, "get", _mirror_get_factory(listings, {}, requested))

    with pytest.raises(VyperInstallationError, match="browsable HTML directory index") as excinfo:
        install.install_vyper(
            "0.4.0",
            vvm_binary_path=tmp_path,
            validate=False,
            artifact_base_url=base,
        )
    assert "Nexus 3 browse URL" in str(excinfo.value)


def test_argument_artifact_base_url_overrides_environment(monkeypatch, tmp_path):
    monkeypatch.setenv(install.VVM_ARTIFACT_BASE_URL_VARIABLE, "https://env.example/vyper")
    asset = _os_asset("0.4.0")
    download_url = install._join_url(BASE_URL, "v0.4.0", asset)
    listings = {
        f"{BASE_URL}/": _html_links("v0.4.0/"),
        f"{BASE_URL}/v0.4.0/": _html_links(asset),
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
        artifact_base_url=BASE_URL,
    )

    urls = [url for url, _headers in requested]
    assert all("env.example" not in url for url in urls)
    assert download_url in urls
