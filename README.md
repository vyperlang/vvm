# vvm

[![Pypi Status](https://img.shields.io/pypi/v/vvm.svg)](https://pypi.org/project/vvm/) [![Build Status](https://img.shields.io/github/actions/workflow/status/vyperlang/vvm/main.yaml?branch=master)](https://github.com/vyperlang/vvm/actions) [![Coverage Status](https://img.shields.io/codecov/c/github/vyperlang/vvm)](https://codecov.io/gh/vyperlang/vvm)

Vyper version management tool.

## Installation

### via `pip`

```bash
pip install vvm
```

### via `setuptools`

```bash
git clone https://github.com/vyperlang/vvm.git
cd vvm
python3 setup.py install
```

## Quickstart

Use `vvm` to install versions of Vyper:

```python
from vvm import install_vyper

install_vyper(version="0.4.0")
```

**Note**: On macOS with the Apple chips, installing some versions of Vyper may fail if you have not first run this
command:

```bash
softwareupdate --install-rosetta
```

To install Vyper without validating the binary (useful for debugging), you can set `validate=False`.

```python
from vvm import install_vyper

install_vyper(version="0.4.0", validate=False)
```

## Alternative artifact registry

By default, `vvm` discovers versions through the GitHub API and downloads binaries from GitHub releases. To use a corporate mirror instead, set an artifact base URL. The only required configuration is that URL.

Under the artifact base URL there must be one subfolder per official Vyper release tag, and each subfolder must contain the same asset file names as the matching GitHub release. A binary normally fetched for tag `v0.4.0` is then downloaded from:

```text
<artifact_base_url>/v0.4.0/<same asset file name>
```

Trailing slashes on the artifact base URL are ignored. Pass the URL as `artifact_base_url`, or set the `VVM_ARTIFACT_BASE_URL` environment variable. The function argument takes precedence over the environment variable.

```python
from vvm import install_vyper

install_vyper(version="0.4.0", artifact_base_url="https://artifacts.example/vyper")
```

```bash
export VVM_ARTIFACT_BASE_URL="https://artifacts.example/vyper"
```

When a mirror is configured, `vvm` does not call the GitHub API. Vyper release asset names include a commit hash, so the mirror must expose a browsable HTML directory index of the artifact base URL and of each version-tag folder. `vvm` reads links from Nexus raw repositories, Artifactory generic repositories, and nginx or Apache autoindex pages, including relative and absolute `href`s. On Nexus 3, folder URLs under `/repository/<repo>/` often return 404; `vvm` then retries the matching `/service/rest/repository/browse/<repo>/` index and still downloads from the repository URL. If the base URL cannot be listed, installing a specific version still works when that version-tag folder is listable; listing installable versions and `install_vyper("latest")` require a browsable index of the base URL.

## Testing

`vvm` is tested on Linux, macOS and Windows with Vyper versions `>=0.1.0-beta.16`.

To run the test suite:

```bash
pytest tests/
```

By default, the test suite installs all available `vyper` versions for your OS. If you only wish to test against already installed versions, include the `--no-install` flag. Use the `--vyper-verions` flag to test against one or more specific versions.

## Contributing

Help is always appreciated! Feel free to open an issue if you find a problem, or a pull request if you've solved an issue.

Please check out our [Contribution Guide](CONTRIBUTING.md) prior to opening a pull request.

## License

This project is licensed under the [MIT license](LICENSE).
