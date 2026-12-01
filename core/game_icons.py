"""Bounded, static game artwork extraction. Imported executables are never loaded."""
import base64
from pathlib import Path
import struct
import zipfile

MAX_ICON = 512 * 1024
VERSION = 1
NAMES = ("gui/window_icon.png", "gui/window_icon.webp", "window_icon.png", "icon.png", "icon.ico")


def image_url(raw):
    if len(raw) > MAX_ICON:
        return ""
    if raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw) >= 24:
        width, height = struct.unpack_from(">II", raw, 16)
        mime = "image/png"
    elif raw.startswith(b"\0\0\1\0") and len(raw) >= 22:
        count = struct.unpack_from("<H", raw, 4)[0]
        if not 0 < count <= 256 or 6 + count * 16 > len(raw):
            return ""
        width = height = 256
        mime = "image/x-icon"
    elif raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        if raw[12:16] == b"VP8X" and len(raw) >= 30:
            width = 1 + int.from_bytes(raw[24:27], "little")
            height = 1 + int.from_bytes(raw[27:30], "little")
        elif raw[12:16] == b"VP8L" and len(raw) >= 25 and raw[20] == 0x2f:
            bits = int.from_bytes(raw[21:25], "little")
            width, height = 1 + (bits & 0x3fff), 1 + ((bits >> 14) & 0x3fff)
        elif raw[12:16] == b"VP8 " and len(raw) >= 30 and raw[23:26] == b"\x9d\x01\x2a":
            width, height = (value & 0x3fff for value in struct.unpack_from("<HH", raw, 26))
        else:
            return ""
        mime = "image/webp"
    else:
        return ""
    if not 0 < width <= 2048 or not 0 < height <= 2048:
        return ""
    return "data:" + mime + ";base64," + base64.b64encode(raw).decode("ascii")


def pe_icon(file):
    """Read PE RT_GROUP_ICON / RT_ICON without LoadLibrary or running any code."""
    with file.open("rb") as stream:
        if stream.read(2) != b"MZ":
            return b""
        stream.seek(60)
        pe = struct.unpack("<I", stream.read(4))[0]
        stream.seek(pe)
        if stream.read(4) != b"PE\0\0":
            return b""
        header = stream.read(20)
        sections, optional_size = struct.unpack_from("<H", header, 2)[0], struct.unpack_from("<H", header, 16)[0]
        if sections > 96 or optional_size > 4096:
            return b""
        optional = stream.read(optional_size)
        magic = struct.unpack_from("<H", optional)[0]
        directory = 112 if magic == 0x20b else 96 if magic == 0x10b else 0
        if not directory or len(optional) < directory + 24:
            return b""
        resource_rva, resource_size = struct.unpack_from("<II", optional, directory + 16)
        if not resource_rva or resource_size > 32 * 1024**2:
            return b""
        table = [stream.read(40) for _ in range(sections)]

        def offset(rva):
            for section in table:
                virtual_size, address, raw_size, raw_offset = struct.unpack_from("<IIII", section, 8)
                if address <= rva < address + max(virtual_size, raw_size):
                    return raw_offset + rva - address
            raise ValueError("Invalid resource address")

        stream.seek(offset(resource_rva))
        resources = stream.read(resource_size)

        def children(at):
            named, ids = struct.unpack_from("<HH", resources, at + 12)
            if named + ids > 4096:
                raise ValueError("Resource directory too large")
            return [struct.unpack_from("<II", resources, at + 16 + i * 8) for i in range(named + ids)]

        types = dict(children(0))

        def resource(kind, identity=None):
            directory_offset = types[kind] & 0x7fffffff
            choices = children(directory_offset)
            choice = next((pair for pair in choices if pair[0] == identity), None) if identity is not None else next(iter(choices), None)
            if not choice:
                return b""
            entry = choice[1]
            for _ in range(3):
                if not entry & 0x80000000:
                    break
                entries = children(entry & 0x7fffffff)
                if not entries:
                    return b""
                entry = entries[0][1]
            address, size = struct.unpack_from("<II", resources, entry)
            if size > MAX_ICON:
                return b""
            stream.seek(offset(address))
            return stream.read(size)

        group = resource(14)
        if group[:4] != b"\0\0\1\0":
            return b""
        count = struct.unpack_from("<H", group, 4)[0]
        candidates = [group[6+i*14:20+i*14] for i in range(min(count, 256))]
        candidates = [item for item in candidates if len(item) == 14]
        for item in sorted(candidates, key=lambda item: ((item[0] or 256) * (item[1] or 256), struct.unpack_from("<H", item, 6)[0]), reverse=True):
            raw = resource(3, struct.unpack_from("<H", item, 12)[0])
            if raw:
                return struct.pack("<HHH", 0, 1, 1) + item[:8] + struct.pack("<II", len(raw), 22) + raw
    return b""


def extract(core, game_id):
    game = core.get_game(game_id)
    source = Path(game["sourcePath"])
    roots = [Path(game.get("gameDir", source.parent)), source if source.is_dir() else source.parent]
    files = [root / name for root in roots for name in NAMES]
    executable = Path(game.get("executable") or source)
    watched = [source, executable, *files, *roots[0].glob("*.rpa")]
    fingerprint = [(str(path), path.stat().st_size, path.stat().st_mtime_ns) for path in watched if path.exists()]
    stamp = core.hashlib.sha256(repr(fingerprint).encode()).hexdigest()
    cache = core.game_work(game) / "icon.json"
    old = core.read_json(cache, {})
    if old.get("version") == VERSION and old.get("stamp") == stamp:
        return old
    result = {"version": VERSION, "stamp": stamp, "dataUrl": "", "source": ""}
    try:
        if game["platform"] == "android":
            with zipfile.ZipFile(source) as archive:
                entries = archive.infolist()
                normalized = {"/".join(part.removeprefix("x-") for part in entry.filename.split("/")): entry for entry in entries}
                candidates = [normalized["assets/game/" + name] for name in NAMES if "assets/game/" + name in normalized]
                candidates.extend(sorted((entry for entry in entries if entry.filename.startswith(("res/mipmap", "res/drawable")) and Path(entry.filename).stem in ("icon", "ic_launcher", "launcher") and entry.filename.endswith((".png", ".webp"))), key=lambda entry: ("xxxhdpi" not in entry.filename, "xxhdpi" not in entry.filename)))
                for entry in candidates:
                    if entry.file_size <= MAX_ICON:
                        url = image_url(archive.read(entry))
                        if url:
                            result.update(dataUrl=url, source=entry.filename)
                            break
        else:
            for file in files:
                if file.is_file() and file.stat().st_size <= MAX_ICON:
                    url = image_url(file.read_bytes())
                    if url:
                        result.update(dataUrl=url, source=str(file))
                        break
            if not result["dataUrl"] and executable.is_file() and executable.suffix.lower() == ".exe":
                url = image_url(pe_icon(executable))
                if url:
                    result.update(dataUrl=url, source=executable.name + ":RT_GROUP_ICON")
            if not result["dataUrl"]:
                for archive in roots[0].glob("*.rpa"):
                    for name, raw in core.rpa_scripts(archive, resource_names=set(NAMES)):
                        url = image_url(raw)
                        if url:
                            result.update(dataUrl=url, source=archive.name + ":" + name)
                            break
                    if result["dataUrl"]:
                        break
    except (OSError, ValueError, KeyError, struct.error, zipfile.BadZipFile, RuntimeError):
        pass
    core.write_json(cache, result)
    return result
