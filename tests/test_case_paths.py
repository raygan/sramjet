"""Paths that differ only in case: per-device aliasing and collision warnings.

Reproduces the Android case: RetroArch reuses an existing `saves/mgba/`
folder on case-insensitive storage, while other devices use the core's
own spelling, `saves/mGBA/`.
"""

import hashlib
import json

import pytest

import app.config
from app import manifest as mf
from app.sync import paths

IPHONE = "iphone"   # spells the folder saves/mGBA/
THOR = "thor"       # spells the folder saves/mgba/


def _manifest(entries: dict[str, bytes | None]) -> bytes:
    return json.dumps([
        {"path": p, "hash": "" if d is None else hashlib.md5(d).hexdigest()}
        for p, d in sorted(entries.items())
    ]).encode()


async def _sync(client, device: str, files: dict[str, bytes]) -> None:
    await client.options(f"/sync/{device}/")
    await client.get(f"/sync/{device}/manifest.server")
    for path, data in files.items():
        r = await client.put(f"/sync/{device}/{path}", content=data)
        assert r.status_code == 201
    await client.put(f"/sync/{device}/manifest.server", content=_manifest(files))


async def _served(client, device: str) -> dict[str, str]:
    r = await client.get(f"/sync/{device}/manifest.server")
    assert r.status_code == 200
    return {e["path"]: e["hash"] for e in json.loads(r.content)}


# ─── Unit: path mapping ───────────────────────────────────────────────────────


def _live(*paths_: str) -> mf.Manifest:
    return [{"path": p, "hash": "abc"} for p in paths_]


def test_to_canonical_exact_path_unchanged():
    path, aliases = paths.to_canonical("saves/mGBA/a.srm", {}, _live("saves/mGBA/a.srm"))
    assert path == "saves/mGBA/a.srm"
    assert aliases == {}


def test_to_canonical_learns_folder_alias():
    path, aliases = paths.to_canonical("saves/mgba/new.srm", {}, _live("saves/mGBA/a.srm"))
    assert path == "saves/mGBA/new.srm"
    assert aliases == {"saves/mgba": "saves/mGBA"}


def test_to_canonical_learns_file_alias():
    path, aliases = paths.to_canonical("saves/mGBA/POKEMON.srm", {}, _live("saves/mGBA/Pokemon.srm"))
    assert path == "saves/mGBA/Pokemon.srm"
    assert aliases == {"saves/mGBA/POKEMON.srm": "saves/mGBA/Pokemon.srm"}


def test_to_canonical_ignores_deleted_spelling():
    manifest = [{"path": "saves/mgba/a.srm", "hash": ""}]
    path, aliases = paths.to_canonical("saves/mGBA/a.srm", {}, manifest)
    assert path == "saves/mGBA/a.srm"
    assert aliases == {}


def test_to_device_manifest_hides_deleted_other_case_twin():
    manifest = [
        {"path": "saves/mGBA/a.srm", "hash": "abc"},
        {"path": "saves/mgba/a.srm", "hash": ""},
        {"path": "saves/mgba/gone.srm", "hash": ""},
    ]
    served = mf.to_dict(paths.to_device_manifest(manifest, {}))
    assert served == {"saves/mGBA/a.srm": "abc", "saves/mgba/gone.srm": ""}


def test_find_case_collisions_reports_folder_once():
    manifest = _live("saves/mGBA/a.srm", "saves/mGBA/b.srm", "saves/mgba/a.srm", "saves/SameBoy/c.srm")
    assert paths.find_case_collisions(manifest) == [["saves/mGBA", "saves/mgba"]]


def test_find_case_collisions_ignores_deleted():
    manifest = _live("saves/mGBA/a.srm") + [{"path": "saves/mgba/a.srm", "hash": ""}]
    assert paths.find_case_collisions(manifest) == []


# ─── Integration: two devices, two spellings ──────────────────────────────────


@pytest.mark.asyncio
async def test_other_case_upload_lands_on_canonical_spelling(client):
    await _sync(client, IPHONE, {"saves/mGBA/Minish Cap.srm": b"iphone v1"})
    await _sync(client, THOR, {"saves/mgba/Minish Cap.srm": b"thor v2"})

    canonical = mf.to_dict(mf.load_canonical(app.config.CANONICAL_MANIFEST))
    assert "saves/mgba/Minish Cap.srm" not in canonical
    assert canonical["saves/mGBA/Minish Cap.srm"] == hashlib.md5(b"thor v2").hexdigest()


@pytest.mark.asyncio
async def test_each_device_is_served_its_own_spelling(client):
    await _sync(client, IPHONE, {"saves/mGBA/Minish Cap.srm": b"v1"})
    await _sync(client, THOR, {"saves/mgba/Minish Cap.srm": b"v1"})
    # iPhone adds a new save after Thor's alias exists.
    await _sync(client, IPHONE, {"saves/mGBA/Minish Cap.srm": b"v1", "saves/mGBA/Boktai.srm": b"b1"})

    thor = await _served(client, THOR)
    assert set(thor) == {"saves/mgba/Minish Cap.srm", "saves/mgba/Boktai.srm"}
    iphone = await _served(client, IPHONE)
    assert set(iphone) == {"saves/mGBA/Minish Cap.srm", "saves/mGBA/Boktai.srm"}

    # Thor downloads the new file by its own spelling.
    r = await client.get(f"/sync/{THOR}/saves/mgba/Boktai.srm")
    assert r.status_code == 200 and r.content == b"b1"


@pytest.mark.asyncio
async def test_delete_from_aliased_device_hits_canonical(client):
    await _sync(client, IPHONE, {"saves/mGBA/Mr. Driller 2.srm": b"d1"})
    await _sync(client, THOR, {"saves/mgba/Mr. Driller 2.srm": b"d1"})

    await client.options(f"/sync/{THOR}/")
    r = await client.request("MOVE", f"/sync/{THOR}/saves/mgba/Mr. Driller 2.srm")
    assert r.status_code == 201
    await client.put(f"/sync/{THOR}/manifest.server", content=_manifest({"saves/mgba/Mr. Driller 2.srm": None}))

    canonical = mf.to_dict(mf.load_canonical(app.config.CANONICAL_MANIFEST))
    assert canonical == {"saves/mGBA/Mr. Driller 2.srm": ""}


@pytest.mark.asyncio
async def test_copy_resolves_other_case(client):
    await _sync(client, IPHONE, {"saves/mGBA/Astro Boy.srm": b"a1"})
    await client.options(f"/sync/{THOR}/")
    r = await client.request("COPY", f"/sync/{THOR}/saves/mgba/Astro Boy.srm")
    assert r.status_code == 204


@pytest.mark.asyncio
async def test_same_case_devices_get_no_aliases(client):
    await _sync(client, IPHONE, {"saves/mGBA/a.srm": b"1"})
    await _sync(client, "framework", {"saves/mGBA/a.srm": b"1"})
    r = await client.get("/devices")
    assert "Spelled differently on this device" not in r.text


# ─── Dashboard ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_devices_page_lists_aliases(client):
    await _sync(client, IPHONE, {"saves/mGBA/a.srm": b"1"})
    await _sync(client, THOR, {"saves/mgba/a.srm": b"1"})
    r = await client.get("/devices")
    assert "Spelled differently on this device" in r.text
    assert "saves/mgba → saves/mGBA" in r.text


@pytest.mark.asyncio
async def test_files_page_warns_about_existing_collisions(client):
    # Collisions stored before aliasing existed: write canonical directly.
    mf.save_canonical(app.config.CANONICAL_MANIFEST, [
        {"path": "saves/mGBA/a.srm", "hash": "abc"},
        {"path": "saves/mgba/b.srm", "hash": "def"},
    ])
    r = await client.get("/files")
    assert r.status_code == 200
    assert "Paths that differ only in capitalization" in r.text
    assert "saves/mGBA  ·  saves/mgba" in r.text


@pytest.mark.asyncio
async def test_files_page_no_warning_without_collisions(client):
    await _sync(client, IPHONE, {"saves/mGBA/a.srm": b"1"})
    r = await client.get("/files")
    assert "Paths that differ only in capitalization" not in r.text
