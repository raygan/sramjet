"""Case-insensitive path handling between devices.

RetroArch names per-core folders after the core (`saves/mGBA/`), but a
folder that already exists with another case (`saves/mgba/`) is reused on
case-insensitive storage (Android shared storage, macOS, Windows), and
Cloud Sync then reports the folder's real on-disk spelling. If the server
keeps both spellings as separate paths, a case-insensitive device maps
them onto one file: downloads collide, and RetroArch ends up reporting
files as deleted.

SRAMjet keeps one canonical spelling per path. When a device uses another
case, the device's spelling is recorded as an alias on that device:

  - Incoming paths (GET, PUT, DELETE, MOVE, COPY) are mapped to the
    canonical spelling before they touch the store.
  - The manifest served to the device is mapped back to the device's own
    spelling, so its disk walk matches what the server reports.

Aliases are prefixes: a folder alias (`saves/mgba` -> `saves/mGBA`) covers
every file in it, including files other devices add later. A file-only
alias covers a filename that differs only in case.
"""

import json
import logging

from app import manifest as mf
from app.models import Device

log = logging.getLogger(__name__)

Aliases = dict[str, str]  # device prefix -> canonical prefix


def load_aliases(device: Device) -> Aliases:
    if not device.path_aliases_json:
        return {}
    return json.loads(device.path_aliases_json)


def save_aliases(device: Device, aliases: Aliases) -> None:
    """Persist aliases on the device. Caller must commit the session."""
    device.path_aliases_json = json.dumps(dict(sorted(aliases.items()))) if aliases else None


def _replace_prefix(path: str, mapping: Aliases) -> str:
    """Replace the longest component-wise prefix of path found in mapping."""
    parts = path.split("/")
    for i in range(len(parts), 0, -1):
        prefix = "/".join(parts[:i])
        if prefix in mapping:
            return "/".join([mapping[prefix], *parts[i:]])
    return path


def _live_index(manifest: mf.Manifest) -> tuple[set[str], dict[str, str], set[str], dict[str, str]]:
    """Exact and casefolded indexes of live files and their folders."""
    files: set[str] = set()
    files_cf: dict[str, str] = {}
    dirs: set[str] = set()
    dirs_cf: dict[str, str] = {}
    for entry in manifest:
        if mf.is_deleted(entry["hash"]):
            continue
        path = entry["path"]
        files.add(path)
        files_cf.setdefault(path.casefold(), path)
        parts = path.split("/")
        for i in range(1, len(parts)):
            d = "/".join(parts[:i])
            dirs.add(d)
            dirs_cf.setdefault(d.casefold(), d)
    return files, files_cf, dirs, dirs_cf


def to_canonical(path: str, aliases: Aliases, manifest: mf.Manifest) -> tuple[str, Aliases]:
    """Map a device path to its canonical spelling.

    Returns the canonical path and the (possibly extended) aliases. A new
    alias is added only when the device's spelling does not exist on the
    server but a live path with the same letters in another case does.
    Folders are matched first, so one alias covers every file in a folder,
    including files other devices add later.
    """
    mapped = _replace_prefix(path, aliases)
    files, files_cf, dirs, dirs_cf = _live_index(manifest)
    if mapped in files:
        return mapped, aliases

    # Shallowest folder that exists only in another case.
    parts = mapped.split("/")
    for i in range(1, len(parts)):
        d = "/".join(parts[:i])
        if d in dirs:
            continue
        match = dirs_cf.get(d.casefold())
        if match is not None:
            aliases = _with_alias(aliases, "/".join(path.split("/")[:i]), match)
            mapped = "/".join([match, *parts[i:]])
            parts = mapped.split("/")
            continue
        break  # a new folder: nothing deeper can exist on the server

    # Filename that exists only in another case.
    match = files_cf.get(mapped.casefold())
    if match is not None and match != mapped:
        aliases = _with_alias(aliases, path, match)
        mapped = match

    return mapped, aliases


def _with_alias(aliases: Aliases, device_prefix: str, canonical_prefix: str) -> Aliases:
    if aliases.get(device_prefix) == canonical_prefix:
        return aliases
    log.info("path alias: %s -> %s", device_prefix, canonical_prefix)
    return {**aliases, device_prefix: canonical_prefix}


def to_device_manifest(manifest: mf.Manifest, aliases: Aliases) -> mf.Manifest:
    """Rewrite a canonical manifest into one device's spelling.

    Also drops deleted entries whose path equals a live entry's in another
    case: on case-insensitive storage that "deletion" names the live file,
    and RetroArch would delete it locally.
    """
    reverse = {canonical: device for device, canonical in aliases.items()}
    live_cf = {
        _replace_prefix(e["path"], reverse).casefold()
        for e in manifest
        if not mf.is_deleted(e["hash"])
    }

    out: dict[str, str] = {}
    for entry in manifest:
        path = _replace_prefix(entry["path"], reverse)
        if mf.is_deleted(entry["hash"]) and path.casefold() in live_cf:
            continue
        if path in out and mf.is_deleted(entry["hash"]):
            continue
        out[path] = entry["hash"]
    return mf.from_dict(out)


def find_case_collisions(manifest: mf.Manifest) -> list[list[str]]:
    """Groups of live paths or folders that differ only in case.

    A folder collision (`saves/mgba` and `saves/mGBA`) is reported once,
    not once per file inside it.
    """
    groups: dict[str, set[str]] = {}
    for entry in manifest:
        if mf.is_deleted(entry["hash"]):
            continue
        parts = entry["path"].split("/")
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            groups.setdefault(prefix.casefold(), set()).add(prefix)

    collisions = sorted(sorted(g) for g in groups.values() if len(g) > 1)
    # Drop groups nested inside a colliding folder already reported.
    reported: list[str] = []
    result = []
    for group in collisions:
        if any(p.casefold().startswith(r + "/") for p in group for r in reported):
            continue
        result.append(group)
        reported.append(group[0].casefold())
    return result
