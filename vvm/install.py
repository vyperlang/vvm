import logging
import os
import re
import stat
import sys
import warnings
from base64 import b64encode
from pathlib import Path
from typing import Dict, List, Optional, Union
from urllib.parse import quote, unquote, urlparse, urlunparse

from packaging.version import InvalidVersion, Version

from vvm import wrapper
from vvm.exceptions import (
    DownloadError,
    UnexpectedVersionError,
    UnexpectedVersionWarning,
    VyperInstallationError,
    VyperNotInstalled,
)
from vvm.utils.convert import to_vyper_version
from vvm.utils.lock import get_process_lock

try:
    from tqdm import tqdm
except ImportError:
    tqdm = None

try:
    from requests_cache import CachedSession

    SESSION = CachedSession(
        "~/.cache/vvm",
        allowable_codes=[200],
        cache_control=True,
        expire_after=3600,
        stale_if_error=True,
    )
except ImportError:
    from requests import Session

    SESSION = Session()

GITHUB_RELEASES = "https://api.github.com/repos/vyperlang/vyper/releases?per_page=100"

LOGGER = logging.getLogger("vvm")

VVM_BINARY_PATH_VARIABLE = "VVM_BINARY_PATH"
VVM_ARTIFACT_BASE_URL_VARIABLE = "VVM_ARTIFACT_BASE_URL"

_INDEX_HREF_RE = re.compile(
    r"""<a\s[^>]*href\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""",
    re.IGNORECASE,
)
_IGNORED_INDEX_NAMES = {".", "..", "parent directory"}
_NEXUS3_REPOSITORY_RE = re.compile(r"/repository/([^/]+)(/.*)?$")

_default_vyper_binary = None
_installable_vyper_versions: Dict[Optional[str], List[Version]] = {}


def _get_os_name() -> str:
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform == "darwin":
        return "darwin"
    if sys.platform == "win32":
        return "windows"
    raise OSError(f"Unsupported OS: '{sys.platform}' - vvm supports Linux, OSX and Windows")


def get_vvm_install_folder(vvm_binary_path: Union[Path, str] = None) -> Path:
    """
    Return the directory where `vvm` stores installed `vyper` binaries.

    By default, this is `~/.vvm`

    Arguments
    ---------
    vvm_binary_path : Path | str, optional
        User-defined path, used to override the default installation directory.

    Returns
    -------
    Path
        Subdirectory where `vyper` binaries are saved.
    """
    if os.getenv(VVM_BINARY_PATH_VARIABLE):
        return Path(os.environ[VVM_BINARY_PATH_VARIABLE])
    elif vvm_binary_path is not None:
        return Path(vvm_binary_path)
    else:
        path = Path.home().joinpath(".vvm")
        path.mkdir(exist_ok=True)
        return path


def get_executable(
    version: Union[str, Version] = None, vvm_binary_path: Union[Path, str] = None
) -> Path:
    """
    Return the Path to an installed `vyper` binary.

    Arguments
    ---------
    version : str | Version, optional
        Installed `vyper` version to get the path of. If not given, returns the
        path of the active version.
    vvm_binary_path : Path | str, optional
        User-defined path, used to override the default installation directory.

    Returns
    -------
    Path
        `vyper` executable.
    """
    if not version:
        if not _default_vyper_binary:
            raise VyperNotInstalled(
                "Vyper is not installed. Call vvm.get_available_vyper_versions()"
                " to view for available versions and vvm.install_vyper() to install."
            )
        return _default_vyper_binary

    version = to_vyper_version(version)
    vyper_bin = get_vvm_install_folder(vvm_binary_path).joinpath(f"vyper-{version}")
    if _get_os_name() == "windows":
        vyper_bin = vyper_bin.with_name(f"{vyper_bin.name}.exe")

    if not vyper_bin.exists():
        raise VyperNotInstalled(
            f"vyper {version} has not been installed."
            f" Use vvm.install_vyper('{version}') to install."
        )
    return vyper_bin


def set_vyper_version(
    version: Union[str, Version], silent: bool = False, vvm_binary_path: Union[Path, str] = None
) -> None:
    """
    Set the currently active `vyper` binary.

    Arguments
    ---------
    version : str | Version, optional
        Installed `vyper` version to get the path of. If not given, returns the
        path of the active version.
    silent : bool, optional
        If True, do not generate any logger output.
    vvm_binary_path : Path | str, optional
        User-defined path, used to override the default installation directory.
    """
    version = to_vyper_version(version)
    global _default_vyper_binary
    _default_vyper_binary = get_executable(version, vvm_binary_path)
    if not silent:
        LOGGER.info(f"Using vyper version {version}")


def _get_headers(headers: Optional[Dict]) -> Dict:
    if headers is None and os.getenv("GITHUB_TOKEN") is not None:
        auth = b64encode(os.environ["GITHUB_TOKEN"].encode()).decode()
        headers = {"Authorization": f"Basic {auth}"}

    return headers or {}


def _get_releases(headers: Optional[Dict]) -> Dict:
    data = SESSION.get(GITHUB_RELEASES, headers=headers)
    if data.status_code != 200:
        msg = (
            f"Status {data.status_code} when getting Vyper versions from Github:"
            f" '{data.json()['message']}'"
        )
        if data.status_code == 403:
            msg += (
                "\n\nIf this issue persists, generate a Github API token and store"
                " it as the environment variable `GITHUB_TOKEN`:\n"
                "https://github.blog/2013-05-16-personal-api-tokens/"
            )
        raise ConnectionError(msg)

    return data.json()


def _resolve_artifact_base_url(artifact_base_url: Optional[str] = None) -> Optional[str]:
    candidate = artifact_base_url or os.getenv(VVM_ARTIFACT_BASE_URL_VARIABLE)
    if not candidate:
        return None
    return candidate.rstrip("/")


def _join_url(artifact_base_url: str, *parts: str) -> str:
    encoded = "/".join(quote(part.strip("/"), safe="") for part in parts if part)
    if not encoded:
        return artifact_base_url.rstrip("/")
    return f"{artifact_base_url.rstrip('/')}/{encoded}"


def _release_tag_for_version(version: Version) -> str:
    """
    Return the official Vyper GitHub release tag for ``version``.

    Most tags are ``v`` plus the PEP 440 version. The 0.1.0 betas were tagged
    ``v0.1.0-beta.N`` rather than ``v0.1.0bN``.
    """
    if version.release == (0, 1, 0) and version.pre is not None and version.pre[0] == "b":
        return f"v0.1.0-beta.{version.pre[1]}"
    return f"v{version}"


def _index_entry_name(href: str) -> Optional[str]:
    href = href.strip()
    if not href or href.startswith(("#", "mailto:", "javascript:")):
        return None

    path = unquote(urlparse(href).path)
    name = path.rstrip("/").split("/")[-1]
    if not name or name.lower() in _IGNORED_INDEX_NAMES:
        return None
    return name


def _extract_html_index_names(payload: str) -> List[str]:
    names: List[str] = []
    for match in _INDEX_HREF_RE.findall(payload):
        href = next((part for part in match if part), "")
        name = _index_entry_name(href)
        if name and name not in names:
            names.append(name)
    return names


def _html_index_error(listing_url: str, detail: str, exact_version_hint: bool = False) -> str:
    message = (
        f"{detail} from {listing_url}. The mirror must expose a browsable HTML" " directory index"
    )
    if exact_version_hint:
        message += (
            " of version-tag folders. An exact version can still be installed if"
            " that version folder is listable"
        )
    else:
        message += " of each version-tag folder"
    return f"{message}."


def _nexus3_browse_url(listing_url: str) -> Optional[str]:
    """
    Map a Nexus 3 repository URL to its HTML browse URL.

    Artifacts are downloaded from ``<host>/repository/<repo>/<path>``, but a GET
    on a folder there typically 404s. The browsable index lives at
    ``<host>/service/rest/repository/browse/<repo>/<path>/``. A context-path
    prefix before ``/repository/`` is preserved.
    """
    parsed = urlparse(listing_url)
    match = _NEXUS3_REPOSITORY_RE.search(parsed.path)
    if match is None:
        return None

    repo = match.group(1)
    rest = match.group(2) or "/"
    if not rest.endswith("/"):
        rest += "/"
    prefix = parsed.path[: match.start()]
    browse_path = f"{prefix}/service/rest/repository/browse/{repo}{rest}"
    return urlunparse(parsed._replace(path=browse_path, query="", fragment=""))


def _list_mirror_directory(url: str, headers: Dict) -> List[str]:
    listing_url = url if url.endswith("/") else f"{url}/"
    response = SESSION.get(listing_url, headers=headers)
    if response.status_code == 200:
        return _extract_html_index_names(response.text)

    browse_url = _nexus3_browse_url(listing_url)
    if browse_url is not None:
        browse_response = SESSION.get(browse_url, headers=headers)
        if browse_response.status_code == 200:
            return _extract_html_index_names(browse_response.text)
        raise ConnectionError(
            f"Status {response.status_code} when listing Vyper artifacts from {listing_url}; "
            f"Nexus 3 browse URL {browse_url} returned status {browse_response.status_code}"
        )

    raise ConnectionError(
        f"Status {response.status_code} when listing Vyper artifacts from {listing_url}"
    )


def _mirror_asset_name(names: List[str]) -> Optional[str]:
    os_name = _get_os_name()
    return next((name for name in names if name.startswith("vyper.") and os_name in name), None)


def _parse_listed_version(entry: str) -> Optional[Version]:
    try:
        return Version(entry)
    except InvalidVersion:
        return None


def _listed_version_entries(entries: List[str]) -> List[str]:
    return [entry for entry in entries if _parse_listed_version(entry) is not None]


def _get_mirror_installable_versions(artifact_base_url: str, headers: Dict) -> List[Version]:
    listing_url = f"{artifact_base_url}/"
    try:
        entries = _listed_version_entries(_list_mirror_directory(artifact_base_url, headers))
    except ConnectionError as exc:
        raise ConnectionError(
            _html_index_error(listing_url, str(exc), exact_version_hint=True)
        ) from exc

    if not entries:
        raise ConnectionError(
            _html_index_error(
                listing_url,
                "No Vyper version-tag folders were found",
                exact_version_hint=True,
            )
        )

    version_list = []
    for entry in entries:
        version = _parse_listed_version(entry)
        if version is None:
            continue
        try:
            asset_names = _list_mirror_directory(_join_url(artifact_base_url, entry), headers)
        except ConnectionError:
            continue
        if _mirror_asset_name(asset_names):
            version_list.append(version)

    if not version_list:
        raise ConnectionError(
            _html_index_error(
                listing_url,
                "No installable Vyper versions were found",
                exact_version_hint=True,
            )
        )

    return sorted(version_list, reverse=True)


def _resolve_mirror_tag(artifact_base_url: str, version: Version, headers: Dict) -> str:
    try:
        entries = _list_mirror_directory(artifact_base_url, headers)
    except ConnectionError:
        return _release_tag_for_version(version)

    for entry in entries:
        listed = _parse_listed_version(entry)
        if listed == version:
            return entry
    return _release_tag_for_version(version)


def get_installable_vyper_versions(
    headers: Dict = None, artifact_base_url: str = None
) -> List[Version]:
    """
    Return a list of all `vyper` versions that can be installed by vvm.

    Note: this function is cached, so subsequent calls will not change the result.
    When new versions of vyper are released, the cache will need to be cleared
    manually or the application restarted.

    Arguments
    ---------
    headers : Dict, optional
        Headers to include in requests to GitHub or to a configured mirror.
    artifact_base_url : str, optional
        Base URL of an alternative artifact registry. When set, installable
        versions are discovered from that mirror instead of the GitHub API.
        Falls back to the ``VVM_ARTIFACT_BASE_URL`` environment variable.

    Returns
    -------
    List
        List of Versions objects of installable `vyper` versions.
    """
    resolved_base = _resolve_artifact_base_url(artifact_base_url)
    if resolved_base in _installable_vyper_versions:
        return _installable_vyper_versions[resolved_base]

    if resolved_base:
        version_list = _get_mirror_installable_versions(resolved_base, headers or {})
    else:
        version_list = []
        headers = _get_headers(headers)

        for release in _get_releases(headers):
            version = Version(release["tag_name"])
            asset = next((i for i in release["assets"] if _get_os_name() in i["name"]), False)
            if asset:
                version_list.append(version)
        version_list = sorted(version_list, reverse=True)

    _installable_vyper_versions[resolved_base] = version_list
    return version_list


def get_installed_vyper_versions(vvm_binary_path: Union[Path, str] = None) -> List[Version]:
    """
    Return a list of currently installed `vyper` versions.

    Arguments
    ---------
    vvm_binary_path : Path | str, optional
        User-defined path, used to override the default installation directory.

    Returns
    -------
    List
        List of Version objects of installed `vyper` versions.
    """
    install_path = get_vvm_install_folder(vvm_binary_path)
    if _get_os_name() == "windows":
        version_list = [i.stem[6:] for i in install_path.glob("vyper-*")]
    else:
        version_list = [i.name[6:] for i in install_path.glob("vyper-*")]
    return sorted([Version(i) for i in version_list], reverse=True)


# TODO: maybe rename this function to `ensure_installed`
def install_vyper(
    version: Union[str, Version] = "latest",
    show_progress: bool = False,
    vvm_binary_path: Union[Path, str] = None,
    headers: Dict = None,
    validate: bool = True,
    artifact_base_url: str = None,
) -> Version:
    """
    Download and install a precompiled version of `vyper`.

    Arguments
    ---------
    version : str | Version, optional
        Version of `vyper` to install. Default is the newest available version.
    show_progress : bool, optional
        If True, display a progress bar while downloading. Requires installing
        the `tqdm` package.
    vvm_binary_path : Path | str, optional
        User-defined path, used to override the default installation directory.
    validate : bool
        Set to False to skip validating the downloaded binary. Defaults to True.
        Useful for when debugging why a binary fails to run on your OS (may need
        additional setup) or if managing binaries without needing to run them
        (such as a mirror).
    artifact_base_url : str, optional
        Base URL of an alternative artifact registry. When set, the binary is
        downloaded from ``<artifact_base_url>/<version tag>/<asset file name>``
        instead of GitHub releases. Falls back to the
        ``VVM_ARTIFACT_BASE_URL`` environment variable. Trailing slashes are
        ignored.

    Returns
    -------
    Version
        installed vyper version
    """

    resolved_base = _resolve_artifact_base_url(artifact_base_url)

    if version == "latest":
        if resolved_base:
            version = get_installable_vyper_versions(
                headers=headers, artifact_base_url=artifact_base_url
            )[0]
        else:
            version = get_installable_vyper_versions()[0]
    else:
        version = to_vyper_version(version)

    os_name = _get_os_name()
    process_lock = get_process_lock(str(version))

    with process_lock:
        if _check_for_installed_version(version, vvm_binary_path):
            path = get_vvm_install_folder(vvm_binary_path).joinpath(f"vyper-{version}")
            LOGGER.info(f"vyper {version} already installed at: {path}")
            return version

        if resolved_base:
            headers = headers or {}
            tag = _resolve_mirror_tag(resolved_base, version, headers)
            listing_url = f"{_join_url(resolved_base, tag)}/"
            try:
                asset_names = _list_mirror_directory(_join_url(resolved_base, tag), headers)
            except ConnectionError as exc:
                raise VyperInstallationError(_html_index_error(listing_url, str(exc))) from exc
            if not any(name.startswith("vyper.") for name in asset_names):
                raise VyperInstallationError(
                    _html_index_error(
                        listing_url,
                        f"No Vyper release assets were found for {tag}",
                    )
                )
            asset_name = _mirror_asset_name(asset_names)
            if not asset_name:
                raise VyperInstallationError(f"Vyper binary not available for v{version}")
            url = _join_url(resolved_base, tag, asset_name)
        else:
            headers = _get_headers(headers)
            data = _get_releases(headers)
            try:
                release = next(i for i in data if Version(i["tag_name"]) == version)
                asset = next(i for i in release["assets"] if _get_os_name() in i["name"])
            except StopIteration:
                raise VyperInstallationError(f"Vyper binary not available for v{version}")
            url = asset["browser_download_url"]

        install_path = get_vvm_install_folder(vvm_binary_path).joinpath(f"vyper-{version}")
        if os_name == "windows":
            install_path = install_path.with_name(f"{install_path.name}.exe")

        content = _download_vyper(url, headers, show_progress)
        with open(install_path, "wb") as fp:
            fp.write(content)

        if os_name != "windows":
            install_path.chmod(install_path.stat().st_mode | stat.S_IEXEC)

        if validate:
            _validate_installation(version, vvm_binary_path)

    return version


def _check_for_installed_version(
    version: Version, vvm_binary_path: Union[Path, str] = None
) -> bool:
    path = get_vvm_install_folder(vvm_binary_path).joinpath(f"vyper-{version}")
    return path.exists()


def _download_vyper(url: str, headers: Dict, show_progress: bool) -> bytes:
    LOGGER.info(f"Downloading from {url}")
    response = SESSION.get(url, headers=headers, stream=show_progress)
    if response.status_code == 404:
        raise DownloadError(
            "404 error when attempting to download from {} - are you sure this"
            " version of vyper is available?".format(url)
        )
    if response.status_code != 200:
        raise DownloadError(
            f"Received status code {response.status_code} when attempting to download from {url}"
        )
    if not show_progress:
        return response.content

    total_size = int(response.headers.get("content-length", 0))
    progress_bar = tqdm(total=total_size, unit="iB", unit_scale=True)
    content = bytes()

    for data in response.iter_content(None, decode_unicode=True):
        progress_bar.update(len(data))
        content += data
    progress_bar.close()

    return content


def _validate_installation(version: Version, vvm_binary_path: Union[Path, str, None]) -> None:
    binary_path = get_executable(version, vvm_binary_path)
    try:
        installed_version = wrapper._get_vyper_version(binary_path)
    except Exception:
        binary_path.unlink()
        raise VyperInstallationError(
            "Downloaded binary would not execute, or returned unexpected output."
        )

    if installed_version.base_version != version.base_version:
        # raise if the version of the tag is not the same as the binary version
        binary_path.unlink()
        raise UnexpectedVersionError(
            f"Attempted to install vyper v{version}, but got vyper v{installed_version}"
        )
    if installed_version != version:
        # warn, but don't raise, when pre or post release is not the same.
        warnings.warn(f"Installed vyper version is v{installed_version}", UnexpectedVersionWarning)

    if not _default_vyper_binary:
        set_vyper_version(version)
    LOGGER.info(f"vyper {version} successfully installed at: {binary_path}")


if get_installed_vyper_versions():
    set_vyper_version(get_installed_vyper_versions()[0], silent=True)
