"""Installazione offline del pacchetto locale con il Marketplace di HA 2026.12.3."""

import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from zipfile import ZipFile

from homeassistant.components.lovelace import LOVELACE_DATA
from homeassistant.components.marketplace.base import MarketplaceManager
from homeassistant.components.marketplace.data_client import CatalogClient
from homeassistant.components.marketplace.enums import RepositoryCategory
from homeassistant.components.marketplace.repositories.base import RepositoryManifest
from homeassistant.components.marketplace.repositories.integration import (
    _check_loadable_manifest,
)
from pytest_homeassistant.common import MockConfigEntry

HERE = Path(__file__).parent
REPO = "moox-it/hass-moox-track"
DOMAIN = "moox_track"
VERSION = json.loads(
    (HERE.parent / "custom_components" / DOMAIN / "manifest.json").read_text()
)["version"]


def catalog_entry():
    """Use the release metadata with a local catalog entry."""
    record = json.loads((HERE / "catalogo.json").read_text())
    record["368653916"]["last_version"] = VERSION
    record["368653916"]["manifest"]["name"] = "MOOX Track"
    return record


def sources():
    component = HERE.parent / "custom_components" / DOMAIN
    archive = io.BytesIO()
    with ZipFile(archive, "w") as package:
        # Marketplace discovers the README from the GitHub tag archive, even
        # though the installed component must contain only the plugin files.
        for name in ("README.md", "README_it.md", "hacs.json"):
            package.writestr(
                f"hass-moox-track-{VERSION}/{name}", (HERE.parent / name).read_bytes()
            )
        for path, content in read_installation(component).items():
            package.writestr(
                f"hass-moox-track-{VERSION}/custom_components/{DOMAIN}/{path}", content
            )
    return {
        f"{REPO}/{VERSION}/README.md": (HERE.parent / "README.md").read_bytes(),
        f"{REPO}/{VERSION}/hacs.json": (HERE.parent / "hacs.json").read_bytes(),
        f"{REPO}/archive/refs/tags/{VERSION}.zip": archive.getvalue(),
        f"{REPO}/{VERSION}/custom_components/{DOMAIN}/manifest.json": (
            component / "manifest.json"
        ).read_bytes(),
    }, catalog_entry()


def test_catalog_entry_and_manifest():
    """Convalida dell'estratto pubblico e del pacchetto con i parser della stabile."""
    catalog = catalog_entry()
    record = CatalogClient(None, "offline", None)._valid_category(
        "integration", catalog
    )["368653916"]
    assert record["full_name"] == "moox-it/hass-moox-track"
    assert record["domain"] == DOMAIN
    root = Path(__file__).resolve().parents[1]
    directory = root / "custom_components" / DOMAIN
    _check_loadable_manifest(directory, record["domain"])
    release = json.loads((directory / "manifest.json").read_text())
    assert release["version"] == record["last_version"]
    assert release["config_flow"] is True
    assert release["single_config_entry"] is True
    assert release["categories"] == ["presence_location.trackers"]
    assert release["connectivity"] == ["cloud"]
    manifest = RepositoryManifest.from_dict(
        json.loads((root / "hacs.json").read_text())
    )
    assert manifest.name == record["manifest"]["name"] == release["name"]
    assert manifest.homeassistant == "2025.11.0"


def read_installation(folder):
    return {
        str(p.relative_to(folder)): p.read_bytes()
        for p in folder.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    }


async def test_catalog_install_from_release(hass, tmp_path, monkeypatch):
    """Usa il gestore, il lettore ZIP, il controllo e la scrittura di Home Assistant."""
    files, record = await hass.async_add_executor_job(sources)
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    monkeypatch.setitem(
        hass.data, LOVELACE_DATA, SimpleNamespace(resource_mode="storage")
    )
    manager = MarketplaceManager(hass, MockConfigEntry(domain="marketplace", data={}))
    category = RepositoryCategory.INTEGRATION
    manager.common.categories.add(category)
    manager.coordinators[category] = MagicMock()
    seen = []

    async def download(remote, **kwargs):
        seen.append(remote.path)
        return files[remote.path]

    with (
        patch.object(manager.data_client, "_async_fetch", return_value=(record, None)),
        patch.object(manager, "async_download_file", side_effect=download),
    ):
        await manager.async_get_category_repositories_from_catalog(category)
        repository = manager.repositories.get_by_full_name(REPO)
        assert repository and manager.repositories.is_default("368653916")
        await repository.async_install_repository()
        readme = await repository.async_get_readme_contents()
        assert readme == files[f"{REPO}/{VERSION}/README.md"].decode()
    assert set(seen) == set(files)
    assert repository.data.installed
    assert repository.data.domain == DOMAIN
    assert repository.data.installed_version == VERSION
    assert repository.data.config_flow
    installed = await hass.async_add_executor_job(
        read_installation, tmp_path / "custom_components" / DOMAIN
    )
    expected = await hass.async_add_executor_job(
        read_installation, HERE.parent / "custom_components" / DOMAIN
    )
    assert installed and installed == expected
    assert "strings.json" not in installed
    for locale in ("en", "it"):
        assert b"[%key:" not in installed[f"translations/{locale}.json"]
    for file, size in (("icon.png", 256), ("icon@2x.png", 512)):
        png = installed[f"brand/{file}"]
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        assert png[16:24] == size.to_bytes(4, "big") * 2
    print(
        "Release installata",
        repository.data.installed_version,
        "file verificati",
        len(installed),
        "riavvio richiesto",
        repository.pending_restart,
    )
