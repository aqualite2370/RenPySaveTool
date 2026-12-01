"""Local core. Static parsing by default; real-engine initialization is opt-in."""
from __future__ import annotations

import ast
import base64
import contextlib
import datetime as dt
import functools
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import pickle
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import traceback
import uuid
import zipfile
import zlib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "third_party" / "unrpyc"))
import storage
DATA = storage.initial_data()
PATCH_NAME = "zz_renpy_save_gallery.rpy"
MAX_SCRIPT = 24 * 1024 * 1024
MAX_INFLATED = 160 * 1024 * 1024
MAX_IMPORT = 3 * 1024**3
SCHEMA = 1


class SaveToolError(Exception):
    def __init__(self, message, code="operation-failed", details=None):
        super().__init__(message)
        self.code = code
        self.details = details


def now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def atomic_write(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temp.write_bytes(data)
        deadline = time.monotonic() + 3
        while True:
            try:
                os.replace(temp, path)
                break
            except PermissionError as error:
                # Windows readers and antivirus can briefly withhold delete sharing.
                # Retain the original until the atomic replacement succeeds.
                if os.name != "nt" or getattr(error, "winerror", None) not in (5, 32, 33) or time.monotonic() >= deadline:
                    raise
                time.sleep(.025)
    finally:
        temp.unlink(missing_ok=True)


def write_json(path, data):
    atomic_write(Path(path), json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text("utf-8-sig"))
    except FileNotFoundError:
        return default


@contextlib.contextmanager
def transaction_lock():
    DATA.mkdir(parents=True, exist_ok=True)
    with (DATA / "core.lock").open("a+b") as handle:
        handle.seek(0)
        handle.write(b"0")
        handle.flush()
        deadline = time.monotonic() + 25
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise SaveToolError("另一个存档任务仍在进行，请稍后再试。")
                time.sleep(0.1)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def registry():
    return read_json(DATA / "library.json", {"schema": SCHEMA, "games": [], "settings": {"adbPath": "", "backupRoot": "", "theme": "light", "reducedMotion": False}})


def save_registry(state):
    write_json(DATA / "library.json", state)


def get_game(game_id):
    for game in registry()["games"]:
        if game["id"] == game_id:
            return game
    raise SaveToolError("游戏不在资料库中，请重新导入。")


def put_game(game):
    state = registry()
    state["games"] = [game if g["id"] == game["id"] else g for g in state["games"]]
    if not any(g["id"] == game["id"] for g in state["games"]):
        state["games"].append(game)
    save_registry(state)
    return game


def game_work(game):
    return DATA / "games" / game["id"]


def backup_root():
    custom = registry()["settings"].get("backupRoot")
    return Path(custom).expanduser() if custom else DATA / "backups"


def digest(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def safe_child(root, relative):
    relative = str(relative).replace("\\", "/")
    pure = PurePosixPath(relative)
    if pure.is_absolute() or any(p in ("..", "") or ":" in p for p in pure.parts):
        raise SaveToolError("归档包含不安全的路径。")
    target = Path(root).joinpath(*pure.parts).resolve()
    if not target.is_relative_to(Path(root).resolve()):
        raise SaveToolError("归档路径超出目标目录。")
    return target


def bounded_decompress(data, limit=MAX_INFLATED):
    obj = zlib.decompressobj()
    result = obj.decompress(data, limit + 1)
    if len(result) > limit or obj.unconsumed_tail or not obj.eof:
        raise SaveToolError("压缩数据过大或不完整。")
    return result, obj.unused_data


class IndexUnpickler(pickle.Unpickler):
    def find_class(self, module, name):
        if module in ("__builtin__", "builtins") and name == "bytes":
            def empty_bytes():
                return b""
            return empty_bytes
        if module == "_codecs" and name == "encode":
            # Python 3 protocol-2 represents byte strings through this reducer.
            def safe_encode(value, encoding="latin1", errors="strict"):
                if not isinstance(value, str) or encoding.lower() not in ("latin1", "latin-1", "utf-8", "ascii") or errors != "strict":
                    raise SaveToolError("资源索引包含不支持的字节编码。")
                return value.encode(encoding, "strict")
            return safe_encode
        raise SaveToolError("资源索引包含不支持的对象。")


def rpa_scripts(path, resource_names=None):
    """Read only scripts, without unpacking media or touching the source archive."""
    result = []
    with Path(path).open("rb") as source:
        header = source.readline(128).decode("ascii", "replace").strip().split()
        if not header or header[0] not in ("RPA-2.0", "RPA-3.0"):
            raise SaveToolError(f"{Path(path).name} 使用了尚未支持的资源封装。")
        offset = int(header[1], 16)
        key = int(header[2], 16) if header[0] == "RPA-3.0" else 0
        source.seek(offset)
        packed = source.read(MAX_SCRIPT)
        raw, _ = bounded_decompress(packed)
        index = IndexUnpickler(io.BytesIO(raw), encoding="bytes").load()
        if not isinstance(index, dict):
            raise SaveToolError("资源索引不是字典。")
        for name, chunks in index.items():
            if isinstance(name, bytes):
                name = name.decode("utf-8", "replace")
            if resource_names is not None:
                if name.lower() not in resource_names:
                    continue
            elif not name.lower().endswith((".rpy", ".rpyc", ".rpym", ".rpymc")) or Path(name).name == PATCH_NAME:
                continue
            content = bytearray()
            for chunk in chunks:
                start, length = chunk[0] ^ key, chunk[1] ^ key
                prefix = chunk[2] if len(chunk) > 2 else b""
                if isinstance(prefix, str):
                    prefix = prefix.encode("latin1")
                if length < 0 or len(content) + length > (512 * 1024 if resource_names is not None else MAX_SCRIPT):
                    raise SaveToolError("资源中的脚本超过读取上限。")
                source.seek(start)
                content.extend(prefix)
                content.extend(source.read(length - len(prefix)))
            result.append((name, bytes(content)))
    return result


def decompile_script(name, data):
    if not name.endswith((".rpyc", ".rpymc")):
        return data.decode("utf-8-sig", "replace")
    import decompiler
    import unrpyc
    context = unrpyc.Context()
    statements = unrpyc.read_ast_from_file(io.BytesIO(data), context)
    target = io.StringIO()
    decompiler.pprint(target, statements, options=decompiler.Options())
    return target.getvalue()


def apk_package(archive):
    """Read the package attribute from Android's binary XML string pool."""
    try:
        data = archive.read("AndroidManifest.xml")
        if data.lstrip().startswith(b"<"):
            match = re.search(rb'package=["\']([^"\']+)', data)
            return match.group(1).decode() if match else None
        strings = []
        pos = 8
        while pos + 8 <= len(data):
            kind, header_size, size = struct.unpack_from("<HHI", data, pos)
            if size < 8 or pos + size > len(data):
                break
            if kind == 1:
                count, _, flags, strings_start, _ = struct.unpack_from("<IIIII", data, pos + 8)
                offsets = struct.unpack_from("<" + "I" * count, data, pos + header_size)
                for offset in offsets:
                    start = pos + strings_start + offset
                    if flags & 0x100:
                        def length8(at):
                            first = data[at]
                            return (((first & 127) << 8) | data[at + 1], at + 2) if first & 128 else (first, at + 1)
                        _, start = length8(start)
                        length, start = length8(start)
                        strings.append(data[start:start + length].decode("utf-8", "replace"))
                    else:
                        length = struct.unpack_from("<H", data, start)[0]
                        start += 2
                        if length & 0x8000:
                            length = ((length & 0x7fff) << 16) | struct.unpack_from("<H", data, start)[0]
                            start += 2
                        strings.append(data[start:start + length * 2].decode("utf-16-le", "replace"))
            elif kind == 0x102 and strings:
                _, name_idx, attr_start, attr_size, attr_count = struct.unpack_from("<IIHHH", data, pos + 16)
                if strings[name_idx] == "manifest":
                    base = pos + 16 + attr_start
                    for index in range(attr_count):
                        _, attr_name, raw_value, _, _, value_type, value = struct.unpack_from("<IIIHBBI", data, base + index * attr_size)
                        if strings[attr_name] == "package":
                            return strings[raw_value if raw_value != 0xffffffff else value]
            pos += size
    except (KeyError, ValueError, IndexError, struct.error):
        pass
    return None


def task_progress(stage, value):
    callback = globals().get("JOB_PROGRESS")
    if callback:
        callback(stage, value)


def collect_sources(game):
    warnings = []
    scripts = {}
    if game["platform"] == "android":
        root = game_work(game) / "extracted"
        root.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(game["sourcePath"]) as apk:
            total = 0
            entries = apk.infolist()
            for index, entry in enumerate(entries):
                task_progress("extract-resources", 2 + index / max(1, len(entries)) * 25)
                lower = entry.filename.lower()
                if not lower.startswith("assets/") or not lower.endswith((".rpa", ".rpy", ".rpyc", ".rpymc")):
                    continue
                total += entry.file_size
                if total > MAX_IMPORT:
                    raise SaveToolError("APK 脚本资源超过 3 GB 读取上限。")
                relative = "/".join(part.removeprefix("x-") for part in PurePosixPath(entry.filename).parts[1:])
                target = safe_child(root, relative)
                if not target.exists() or target.stat().st_size != entry.file_size:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    temp = target.with_name(target.name + ".rpsb-part")
                    try:
                        with apk.open(entry) as src, temp.open("wb") as dst:
                            while chunk := src.read(4 * 1024**2):
                                task_progress("extract-resources", 2 + index / max(1, len(entries)) * 25)
                                dst.write(chunk)
                        temp.replace(target)
                    finally:
                        temp.unlink(missing_ok=True)
            candidates = list(root.rglob("*"))
    else:
        root = Path(game["gameDir"])
        candidates = [p for p in root.rglob("*") if p.is_file() and not p.is_relative_to(root / "saves")]
    archives = [p for p in candidates if p.suffix.lower() == ".rpa"]
    plain = [p for p in candidates if p.suffix.lower() in (".rpy", ".rpyc", ".rpym", ".rpymc") and not p.name.startswith("zz_renpy_save_gallery")]
    for archive in archives:
        task_progress("read-archives", 28)
        try:
            for name, data in rpa_scripts(archive):
                scripts[name] = data
        except Exception as error:
            warnings.append(f"{archive.name}：{error}")
    for path in plain[:2000]:
        if path.stat().st_size <= MAX_SCRIPT:
            scripts[path.relative_to(root).as_posix()] = path.read_bytes()
    # Prefer supplied source to its compiled sibling.
    for name in list(scripts):
        if name.endswith(".rpyc") and name[:-1] in scripts:
            del scripts[name]
    texts = []
    for index, (name, data) in enumerate(scripts.items()):
        task_progress("parse-scripts", 30 + index / max(1, len(scripts)) * 60)
        try:
            text = decompile_script(name, data)
            texts.append((name, text))
        except Exception as error:
            warnings.append(f"{name}：反编译失败（{str(error)[:180]}）")
    return texts, warnings, len(archives)


GALLERY_WORDS = re.compile(r"gallery|unlock|replay|reminisc|cg_|_cg|cg$|scene.*seen|seen.*scene|ending|album|memory|memories|回想|画廊", re.I)


def analyze_sources(texts):
    fields = {}
    labels, images = set(), set()
    title, save_directory = None, None
    condition_count = 0
    for filename, text in texts:
        lines = text.splitlines()
        for option, current in (("name", "title"), ("save_directory", "save_directory")):
            found = re.search(r"config\." + option + r"\s*=\s*(?:_\()?\s*([\"'])(.*?)\1", text)
            if found:
                if current == "title":
                    title = re.sub(r"\{[^}]*\}", "", found.group(2))
                else:
                    save_directory = found.group(2)
        labels.update(re.findall(r"^\s*label\s+([A-Za-z_]\w*)\s*(?:\([^\n]*\))?\s*:", text, re.M))
        images.update(re.findall(r"^\s*image\s+([\w ]+?)\s*(?:=|:)", text, re.M))
        for number, line in enumerate(lines):
            for match in re.finditer(r"persistent\.([A-Za-z_]\w*)(?:\s*\[\s*(['\"])(.*?)\2\s*\]|\s*\[\s*(\d+)\s*\])?", line):
                name, _, dictionary_key, list_index = match.groups()
                if name.startswith("_"):
                    continue
                nearby = "\n".join(lines[max(0, number - 2):number + 3])
                explicit_condition = bool(re.search(r"\.condition\s*\(|unlock.*condition|replay.*condition", nearby, re.I)) or (bool(GALLERY_WORDS.search(filename)) and bool(re.search(r"^\s*(?:if|elif)\s+.*persistent\.", line)))
                if not GALLERY_WORDS.search(name) and not (explicit_condition and GALLERY_WORDS.search(filename + nearby)):
                    continue
                condition_count += 1
                field = fields.setdefault(name, {"key": name, "kind": "bool", "value": True, "keys": [], "indices": [], "source": filename, "line": number + 1, "evidence": line.strip()[:220], "confidence": "high" if explicit_condition else "medium", "selected": True})
                if explicit_condition:
                    field["confidence"] = "high"
                    field.update({"source": filename, "line": number + 1, "evidence": line.strip()[:220]})
                if dictionary_key is not None:
                    field["kind"] = "dict"
                    if dictionary_key not in field["keys"]:
                        field["keys"].append(dictionary_key)
                elif list_index is not None:
                    field["kind"] = "list"
                    if int(list_index) not in field["indices"]:
                        field["indices"].append(int(list_index))
                assignment = re.search(r"persistent\." + re.escape(name) + r"\s*=\s*(.+?)(?:\s*#.*)?$", line)
                if assignment:
                    try:
                        literal = ast.literal_eval(assignment.group(1).strip())
                        if isinstance(literal, dict):
                            field["kind"] = "dict"
                            field["keys"] = list(dict.fromkeys(field["keys"] + [str(k) for k in literal if isinstance(k, str)]))
                        elif isinstance(literal, (list, tuple)):
                            field["kind"] = "list"
                            field["indices"] = list(range(len(literal)))
                        elif isinstance(literal, int) and not isinstance(literal, bool):
                            field["kind"] = "number"
                            field["value"] = max(literal, field["value"] if isinstance(field["value"], int) else 1, 1)
                        elif isinstance(literal, str):
                            field.update({"kind": "string", "value": literal, "selected": False, "supported": False})
                    except (ValueError, SyntaxError):
                        pass
                compare = re.search(r"persistent\." + re.escape(name) + r"\s*(>=|>|==)\s*(\d+)", line)
                if compare:
                    field["kind"] = "number"
                    field["value"] = max(int(compare.group(2)) + (compare.group(1) == ">"), field["value"] if isinstance(field["value"], int) else 1)
                    if compare.group(1) == "==":
                        equality_values = field.setdefault("equalityValues", [])
                        if int(compare.group(2)) not in equality_values:
                            equality_values.append(int(compare.group(2)))
                        if len(equality_values) > 1:
                            field.update({"supported": False, "selected": False})
    import sync_support
    import bonus_support
    import slot_layout
    import gallery_support
    return {"fields": sorted(fields.values(), key=lambda f: (f["confidence"] != "high", f["key"])), "labels": sorted(labels), "images": sorted(images), "title": title, "saveDirectory": save_directory, "conditionCount": condition_count, "syncSupport": sync_support.detect(texts, save_directory), "bonusSupport": bonus_support.detect(texts), "slotLayout": slot_layout.detect(texts), "gallerySupport": gallery_support.detect(texts)}


def save_files(path):
    path = Path(path)
    if not path.is_dir():
        return []
    return [p for p in path.rglob("*") if p.is_file() and not p.is_symlink() and (p.name in ("persistent", "security_keys.txt") or p.suffix.lower() in (".save", ".persistent", ".bak") or p.name.startswith("persistent."))]


def scan_saves(game):
    roots = []
    if game["platform"] == "windows":
        roots.append(Path(game["gameDir"]) / "saves")
        name = game.get("saveDirectory")
        appdata = Path(os.environ.get("APPDATA", str(Path.home() / "AppData/Roaming"))) / "RenPy"
        if name:
            candidate = safe_child(appdata, name)
            roots.append(candidate)
        else:
            # Match only a recognizable game name; never import all Ren'Py saves.
            needle = re.sub(r"[^\w]", "", game["name"]).lower()
            if appdata.exists() and len(needle) >= 3:
                roots.extend(p for p in appdata.iterdir() if p.is_dir() and re.sub(r"[^\w]", "", p.name).lower().startswith(needle))
    else:
        roots.append(game_work(game) / "device-saves")
    if game.get("customSaveDir"):
        roots.append(Path(game["customSaveDir"]))
    roots.extend(Path(path) for path in game.get("knownSaveRoots", []))
    found, seen = [], set()
    for root in roots:
        resolved = str(root.resolve())
        if resolved.lower() in seen:
            continue
        seen.add(resolved.lower())
        files = save_files(root)
        if files:
            found.append({"path": resolved, "count": len(files), "size": sum(p.stat().st_size for p in files), "persistent": any(p.name == "persistent" for p in files)})
    game["saveLocations"] = found
    game["knownSaveRoots"] = list(dict.fromkeys(game.get("knownSaveRoots", []) + [loc["path"] for loc in found]))
    game["saveCount"] = sum(s["count"] for s in found)
    game["lastScanned"] = now()
    return found


def analyze_game(game_id):
    game = get_game(game_id)
    texts, warnings, archive_count = collect_sources(game)
    analysis = analyze_sources(texts)
    task_progress("analyze-fields", 93)
    analysis.update({"warnings": warnings, "scriptCount": len(texts), "archiveCount": archive_count, "analyzedAt": now()})
    if not texts:
        analysis["warnings"].append("没有读取到可分析脚本。可以管理存档，但暂不能生成该游戏专用的解锁字段。")
    if analysis["title"]:
        game["name"] = analysis["title"]
    if analysis["saveDirectory"]:
        game["saveDirectory"] = analysis["saveDirectory"]
    game["analysis"] = analysis
    game["engine"] = "Ren'Py" if texts or archive_count else "待识别"
    scan_saves(game)
    task_progress("save-analysis", 96)
    return put_game(game)


def import_game(path):
    source = Path(path.strip().strip('"')).expanduser().resolve()
    if not source.exists():
        raise SaveToolError("路径不存在，请选择 APK、EXE 或游戏安装目录。")
    platform = "android" if source.suffix.lower() == ".apk" else "windows"
    identity = hashlib.sha256(str(source).lower().encode()).hexdigest()[:16]
    existing = next((g for g in registry()["games"] if g["id"] == identity), None)
    if existing:
        return analyze_game(identity)
    game = {"id": identity, "name": source.stem, "platform": platform, "sourcePath": str(source), "importedAt": now(), "lastAction": "已导入", "saveLocations": [], "saveCount": 0, "engine": "待识别", "packageName": "", "deviceSerial": "", "patchInstalled": False}
    if platform == "android":
        if not zipfile.is_zipfile(source):
            raise SaveToolError("这个 APK 不是有效的 ZIP 归档。")
        with zipfile.ZipFile(source) as apk:
            game["packageName"] = apk_package(apk) or ""
        game["gameDir"] = str(game_work(game) / "extracted" / "game")
    else:
        root = source if source.is_dir() else source.parent
        candidates = [root / "game", root]
        candidates.extend(p / "game" for p in root.iterdir() if p.is_dir() and p.name not in ("renpy", "lib"))
        game_dir = next((p for p in candidates if p.is_dir() and (list(p.glob("*.rpa")) or list(p.glob("*.rpy")) or list(p.glob("*.rpyc")))), None)
        if not game_dir:
            raise SaveToolError("没有找到 Ren’Py 的 game 目录或脚本资源。请选择游戏完整安装目录，而不是单独复制的 EXE。")
        game["gameDir"] = str(game_dir)
        if source.is_dir():
            executable = next((p for p in root.glob("*.exe") if not p.name.lower().startswith(("unins", "python"))), None)
            if executable:
                game["executable"] = str(executable)
        else:
            game["executable"] = str(source)
    put_game(game)
    try:
        game = analyze_game(identity)
        if game["saveCount"]:
            task_progress("backup-originals", 98)
            backup_game(identity, "首次导入 · 原始存档")
            game = get_game(identity)
        return game
    except Exception:
        # Keep an imported game available for diagnosis when script analysis fails.
        raise


def list_backups(game_id=None):
    manifests = []
    roots = list(dict.fromkeys([str(backup_root())] + registry().get("previousBackupRoots", [])))
    for root_string in roots:
        root = Path(root_string)
        for file in root.glob("*/*/manifest.json") if root.exists() else []:
            try:
                manifest = read_json(file)
                if not game_id or manifest["gameId"] == game_id:
                    manifests.append({k: v for k, v in manifest.items() if k != "files"} | {"path": str(file.parent), "fileCount": len(manifest["files"]), "manifestHash": digest(file)})
            except (OSError, ValueError, KeyError):
                continue
    return sorted(manifests, key=lambda m: m["createdAt"], reverse=True)


def backup_game(game_id, reason="手动备份", include_patch=True):
    game = get_game(game_id)
    scan_saves(game)
    if reason == "手动备份" and not any(save_files(loc["path"]) for loc in game["saveLocations"]):
        if not (include_patch and game["platform"] == "windows" and any((Path(game["gameDir"]) / n).is_file() for n in (PATCH_NAME, PATCH_NAME + "c"))):
            raise SaveToolError("没有可备份的文件。 / No files to back up.", code="no-backup-files")
    backup_id = dt.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    target = backup_root() / game_id / backup_id
    target.mkdir(parents=True, exist_ok=False)
    records = []
    try:
        for index, location in enumerate(game["saveLocations"]):
            root = Path(location["path"])
            for source in save_files(root):
                relative = Path("saves") / str(index) / source.relative_to(root)
                dest = safe_child(target, relative)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, dest)
                if digest(source) != digest(dest):
                    raise SaveToolError("备份期间存档发生变化，请退出游戏后重试。")
                records.append({"relative": relative.as_posix(), "original": str(source), "sha256": digest(dest), "size": dest.stat().st_size, "kind": "save"})
        if include_patch and game["platform"] == "windows":
            for name in (PATCH_NAME, PATCH_NAME + "c"):
                source = Path(game["gameDir"]) / name
                if source.is_file():
                    relative = Path("patch") / name
                    dest = target / relative
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, dest)
                    records.append({"relative": relative.as_posix(), "original": str(source), "sha256": digest(dest), "size": dest.stat().st_size, "kind": "patch"})
        manifest = {"schema": SCHEMA, "id": backup_id, "gameId": game_id, "gameName": game["name"], "createdAt": now(), "reason": reason, "size": sum(f["size"] for f in records), "files": records, "patchWasInstalled": game.get("patchInstalled", False)}
        write_json(target / "manifest.json", manifest)
        game["lastBackup"] = manifest["createdAt"]
        put_game(game)
        return {k: v for k, v in manifest.items() if k != "files"} | {"fileCount": len(records), "path": str(target)}
    except Exception:
        # A failed backup is retained for diagnosis and never advertised as complete.
        atomic_write(target / "INCOMPLETE.txt", b"Backup did not complete. No changes were applied by this backup operation.")
        raise


def restore_backup(game_id, backup_id):
    game = get_game(game_id)
    if not re.fullmatch(r"[\w-]+", backup_id):
        raise SaveToolError("备份编号无效。")
    backup = next((b for b in list_backups(game_id) if b["id"] == backup_id), None)
    root = Path(backup["path"]) if backup else backup_root() / game_id / backup_id
    manifest = read_json(root / "manifest.json")
    if not manifest or manifest.get("gameId") != game_id:
        raise SaveToolError("未找到这份备份。")
    import save_manager
    allowed_roots = save_manager.roots(sys.modules[__name__], game)
    allowed_roots.append(Path(game["gameDir"]).resolve())
    if game.get("customSaveDir"):
        allowed_roots.append(Path(game["customSaveDir"]).resolve())
    # Verify every file before touching any destination.
    for entry in manifest["files"]:
        file = safe_child(root, entry["relative"])
        target = storage.remap(sys.modules[__name__], entry["original"])
        if not any(target.is_relative_to(allowed) for allowed in allowed_roots):
            raise SaveToolError("备份中的目标不属于这个游戏的存档目录。")
        if not file.is_file() or digest(file) != entry["sha256"]:
            raise SaveToolError("备份校验未通过，已停止恢复。")
    safety = backup_game(game_id, "恢复前 · 自动快照")
    for entry in manifest["files"]:
        atomic_write(storage.remap(sys.modules[__name__], entry["original"]), safe_child(root, entry["relative"]).read_bytes())
    if game["platform"] == "windows" and not manifest.get("patchWasInstalled"):
        remove_owned_patch(game)
        game["patchInstalled"] = False
    game["lastAction"] = "已恢复备份"
    scan_saves(game)
    put_game(game)
    return {"game": game, "backup": safety, "message": "存档已恢复；恢复前的状态也已保留。"}


def selected_fields(game, keys=None):
    fields = game.get("analysis", {}).get("fields", [])
    return [f for f in fields if f.get("supported", True) and (keys is None or f["key"] in keys)]


def generate_patch(game, keys=None, unlock_seen=True, unlock_replays=False):
    fields = selected_fields(game, keys)
    payload = json.dumps(fields, ensure_ascii=True)
    # No arbitrary source expressions are evaluated. Only reviewed literal keys and values.
    source = '''# RenPy Save Tool generated gallery seed — v1
# Remove this file and its .rpyc sibling after the first successful launch.
init 999 python:
    import json as _renpy_save_json
    def _renpy_save_seed_gallery():
        _fields = _renpy_save_json.loads(PAYLOAD)
        _changed = False
        for _field in _fields:
            _key = _field["key"]
            _old = getattr(persistent, _key, None)
            if _field["kind"] == "dict":
                _value = dict(_old) if isinstance(_old, dict) else {}
                for _k in list(_value.keys()) + _field["keys"]:
                    _value[_k] = True
            elif _field["kind"] == "list":
                _value = list(_old) if isinstance(_old, (list, tuple)) else []
                _count = max(_field["indices"] + [-1]) + 1
                _value += [False] * max(0, _count - len(_value))
                _value = [True for _item in _value]
            else:
                _value = _field["value"]
            setattr(persistent, _key, _value)
            if hasattr(persistent, "_changed"):
                persistent._changed[_key] = __import__("time").time()
            _changed = True
        if SEEN:
            for _image in renpy.list_images():
                _name = tuple(_image.split()) if isinstance(_image, str) else tuple(_image)
                persistent._seen_images[_name] = True
            if hasattr(persistent, "_changed"):
                persistent._changed["_seen_images"] = __import__("time").time()
            _changed = True
        if REPLAYS:
            for _label in renpy.get_all_labels():
                if not _label.startswith("_"):
                    persistent._seen_ever[_label] = True
            if hasattr(persistent, "_changed"):
                persistent._changed["_seen_ever"] = __import__("time").time()
            _changed = True
        if _changed:
            renpy.save_persistent()
    _renpy_save_seed_gallery()
'''
    return source.replace("PAYLOAD", repr(payload)).replace("SEEN", "True" if unlock_seen else "False").replace("REPLAYS", "True" if unlock_replays else "False")


def load_persistent(path):
    from save_workbench import safe_loads, DeferredReduction
    raw, signatures = bounded_decompress(Path(path).read_bytes())
    value = safe_loads(raw)
    if isinstance(value, DeferredReduction) or not hasattr(value, "__dict__"):
        raise SaveToolError("这个 persistent 不含可编辑的 Ren’Py 持久化对象。")
    return value, signatures


def persistent_dumps(value):
    from decompiler.magic import SafePickler, FakeClassType

    class PersistentPickler(SafePickler):
        def reducer_override(self, obj):
            if (isinstance(obj, set) and type(obj).__name__ == "RevertableSet"
                    and type(obj).__module__ in ("renpy.revertable", "renpy.python")):
                # Ren'Py constructs an empty set with NEWOBJ, then restores a
                # legacy dictionary state. Python's set reducer instead calls
                # RevertableSet(items), incompatible with its zero-arg __new__.
                import copyreg
                return copyreg.__newobj__, (type(obj),), (dict.fromkeys(obj),)
            return NotImplemented

        def save_global(self, obj, name=None, pack=None):
            if isinstance(obj, FakeClassType) and self.proto < 4:
                # Upstream's legacy branch calls .decode on a str under Python 3.
                # Keep the fix local so the vendored source remains unchanged.
                self.write(pickle.GLOBAL + (obj.__module__ + "\n" + obj.__name__ + "\n").encode("utf-8"))
                self.memoize(obj)
            else:
                super().save_global(obj, name)

    stream = io.BytesIO()
    PersistentPickler(stream, protocol=2).dump(value)
    return stream.getvalue()


def sign_persistent(raw, original_signatures, adjacent_keys=None, editor_key=False):
    if not original_signatures.strip() and not editor_key:
        return zlib.compress(raw, 3)
    try:
        import ecdsa
    except ImportError:
        raise SaveToolError("缺少 ecdsa，无法为新版 Ren’Py 存档签名。请使用完整安装包。")
    token_dir = Path(os.environ.get("APPDATA", str(Path.home() / "AppData/Roaming"))) / "RenPy" / "tokens"
    signing = []
    if editor_key:
        # Separate identity for explicit Sync transfers. Never copy this key to
        # a device or replace a device key. The engine asks the player to trust it.
        keys_file = DATA / 'keys' / 'editor-security-keys.txt'
        if not keys_file.exists():
            key = ecdsa.SigningKey.generate(curve=ecdsa.NIST256p)
            atomic_write(keys_file, b'signing-key ' + base64.b64encode(key.to_der()) + b'\n')
        key_paths = [keys_file]
    else:
        key_paths = [adjacent_keys, token_dir / "security_keys.txt"]
    for keys in key_paths:
        if keys and keys.is_file():
            for line in keys.read_text("utf-8").splitlines():
                if line.startswith("signing-key "):
                    try:
                        signing.append(ecdsa.SigningKey.from_der(base64.b64decode(line.split()[1])))
                    except Exception:
                        continue
    if not signing:
        raise SaveToolError("该存档带有 Ren’Py 签名，但本机没有可用的签名密钥。请使用「生成启动补丁」，让游戏自行写入有效存档。")
    signatures = b""
    for key in signing:
        verify = base64.b64encode(key.get_verifying_key().to_der())
        signature = base64.b64encode(key.sign(raw))
        signatures += b"signature " + verify + b" " + signature + b"\n"
    return zlib.compress(raw, 3) + signatures


def modify_persistent(game, file, fields, unlock_seen, unlock_replays, editor_key=False):
    value, signatures = load_persistent(file)
    changed = []
    for field in fields:
        key = field["key"]
        old = getattr(value, key, None)
        if field["kind"] == "dict":
            new = dict(old) if isinstance(old, dict) else {}
            for k in list(new) + field["keys"]:
                new[k] = True
        elif field["kind"] == "list":
            new = list(old) if isinstance(old, (list, tuple)) else []
            count = max(field["indices"] + [-1]) + 1
            if count > 100000:
                raise SaveToolError("解锁列表长度异常。")
            new = [True] * max(len(new), count)
        else:
            new = field["value"]
        setattr(value, key, new)
        changed.append(key)
    if unlock_seen:
        import gallery_support
        seen = getattr(value, "_seen_images", {})
        if not isinstance(seen, dict):
            seen = {}
        for image in gallery_support.image_names(sys.modules[__name__], game):
            seen[tuple(image.split())] = True
        value._seen_images = seen
        changed.append("_seen_images")
    if unlock_replays:
        seen = getattr(value, "_seen_ever", {})
        if not isinstance(seen, dict):
            seen = {}
        seen.update({label: True for label in game.get("analysis", {}).get("labels", []) if not label.startswith("_")})
        value._seen_ever = seen
        changed.append("_seen_ever")
    change_times = getattr(value, "_changed", {})
    if not isinstance(change_times, dict):
        change_times = {}
    change_times.update({key: time.time() for key in changed})
    value._changed = change_times
    return sign_persistent(persistent_dumps(value), signatures, Path(file).parent / "security_keys.txt", editor_key=editor_key)


def preview_unlock(game_id, keys=None, unlock_seen=True, unlock_replays=False):
    import gallery_support
    game = get_game(game_id)
    return {"script": generate_patch(game, keys, unlock_seen, unlock_replays), "fields": selected_fields(game, keys), "persistentFiles": [str(p) for loc in game["saveLocations"] for p in save_files(loc["path"]) if p.name == "persistent"], "imageCount": len(gallery_support.image_names(sys.modules[__name__], game)), "labelCount": len(game.get("analysis", {}).get("labels", []))}


def apply_unlock(game_id, keys=None, unlock_seen=True, unlock_replays=False, mode="persistent", editor_key=False):
    game = get_game(game_id)
    if not game.get("analysis", {}).get("scriptCount"):
        raise SaveToolError("尚未读取到脚本，无法生成该游戏专用的解锁方案。")
    if mode not in ("persistent", "patch"):
        raise SaveToolError("未知的解锁方式。")
    if mode == "patch" and game["platform"] != "windows":
        raise SaveToolError("APK 不能直接注入启动脚本。请导出脚本，或通过 ADB 读取存档后直接写入。")
    if not selected_fields(game, keys) and not unlock_seen and not unlock_replays:
        raise SaveToolError("请至少选择一个解锁项目。")
    scan_saves(game)
    put_game(game)
    writes = []
    if mode == "persistent":
        files = [p for loc in game["saveLocations"] for p in save_files(loc["path"]) if p.name == "persistent"]
        if not files:
            raise SaveToolError("没有找到 persistent。请先运行游戏一次，或导入现有存档；Windows 也可以使用启动补丁。")
        # Prepare and validate all output before creating a verified snapshot and writing.
        for file in files:
            writes.append((file, modify_persistent(game, file, selected_fields(game, keys), unlock_seen, unlock_replays, editor_key=editor_key)))
    else:
        file = Path(game["gameDir"]) / PATCH_NAME
        if file.exists() and not file.read_text("utf-8", errors="replace").startswith("# RenPy Save Tool generated"):
            raise SaveToolError("同名补丁已经存在且不属于本工具，已停止覆盖。")
        writes.append((file, generate_patch(game, keys, unlock_seen, unlock_replays).encode("utf-8")))
    backup = backup_game(game_id, "解锁前 · 自动快照")
    originals = [(file, file.read_bytes() if file.exists() else None) for file, _ in writes]
    try:
        for file, data in writes:
            atomic_write(file, data)
        if mode == "patch":
            game["patchInstalled"] = True
        game["lastAction"] = "已写入解锁存档" if mode == "persistent" else "启动补丁已安装"
        game["lastUnlocked"] = now()
        scan_saves(game)
        put_game(game)
    except Exception:
        for file, original in originals:
            if original is None:
                file.unlink(missing_ok=True)
            else:
                atomic_write(file, original)
        raise
    return {"game": game, "backup": backup, "written": [str(f) for f, _ in writes],
            "signing": "editor" if mode == "persistent" and editor_key else "local",
            "trustConfirmation": "load-editor-signed-slot-first" if mode == "persistent" and editor_key else "unverified",
            "message": "解锁存档已写入，原始文件已备份。" if mode == "persistent" else "补丁已安装。启动游戏一次即可生成解锁存档，之后可移除补丁。"}


def remove_owned_patch(game):
    source = Path(game["gameDir"]) / PATCH_NAME
    if source.exists():
        if not source.read_text("utf-8", errors="replace").startswith("# RenPy Save Tool generated"):
            raise SaveToolError("该文件不属于本工具，已停止删除。")
        source.unlink()
        source.with_suffix(".rpyc").unlink(missing_ok=True)


def remove_patch(game_id):
    game = get_game(game_id)
    backup_game(game_id, "移除补丁前 · 自动快照")
    remove_owned_patch(game)
    game["patchInstalled"] = False
    game["lastAction"] = "启动补丁已移除"
    return put_game(game)


def export_unlock(game_id, destination, keys=None, unlock_seen=True, unlock_replays=False):
    game = get_game(game_id)
    target = Path(destination).expanduser().resolve()
    if target.suffix.lower() != ".rpy":
        target = target / PATCH_NAME
    atomic_write(target, generate_patch(game, keys, unlock_seen, unlock_replays).encode("utf-8"))
    return {"path": str(target), "message": "游戏专用启动脚本已导出。"}


def configure_save(game_id, path):
    game = get_game(game_id)
    directory = Path(path.strip().strip('"')).expanduser().resolve()
    if not directory.is_dir():
        raise SaveToolError("请选择已存在的存档目录。")
    game["customSaveDir"] = str(directory)
    scan_saves(game)
    put_game(game)
    if game["saveCount"]:
        backup_game(game_id, "关联目录 · 原始存档")
    return get_game(game_id)


def import_save(game_id, path, overwrite=True, acknowledge=None, report_skipped=False):
    game = get_game(game_id)
    source = Path(path).resolve()
    if not source.is_dir() and (not source.is_file() or not (source.name == "persistent" or source.suffix.lower() in (".save", ".zip"))):
        raise SaveToolError("请选择 persistent、.save 或本工具导出的 ZIP。")
    scan_saves(game)
    if game["platform"] == "android":
        target = game_work(game) / "device-saves"
    else:
        target = Path(game["saveLocations"][0]["path"]) if game["saveLocations"] else Path(game["gameDir"]) / "saves"
    staged = []
    if source.is_dir():
        for file in save_files(source):
            if file.name != "security_keys.txt":
                staged.append((safe_child(target, file.relative_to(source).as_posix()), file.read_bytes()))
    elif source.suffix.lower() == ".zip":
        with zipfile.ZipFile(source) as archive:
            if "manifest.json" in archive.namelist():
                manifest = json.loads(archive.read("manifest.json"))
                if manifest.get("format") == "renpy-save-package/1":
                    import save_transfer
                    result = save_transfer.import_package(sys.modules[__name__], game_id, source, overwrite, acknowledge)
                    return {"paths": result["imported"], "skipped": result["skipped"]}
            total = 0
            for entry in archive.infolist():
                if entry.is_dir():
                    continue
                dest = safe_child(target, entry.filename)
                if dest.name == "security_keys.txt":
                    continue
                if dest.name not in ("persistent",) and dest.suffix.lower() not in (".save", ".bak"):
                    continue
                total += entry.file_size
                if total > MAX_IMPORT:
                    raise SaveToolError("存档归档超过读取上限。")
                staged.append((dest, archive.read(entry)))
    else:
        staged.append((target / source.name, source.read_bytes()))
    if not staged:
        raise SaveToolError("归档内没有找到存档。")
    skipped = []
    if not overwrite:
        skipped = [{"name": dest.name, "reason": "slot exists"} for dest, _ in staged if dest.exists()]
        staged = [(dest, data) for dest, data in staged if not dest.exists()]
    elif acknowledge is False and any(dest.exists() for dest, _ in staged):
        raise SaveToolError("请确认覆盖现有存档。 / Confirm overwriting existing saves.", code="confirmation-required")
    if not staged:
        if report_skipped:
            return {"paths": [], "skipped": skipped, "count": 0}
        raise SaveToolError("同名存档已存在，请确认覆盖或选择其他来源。 / Saves already exist.", code="slot-conflict")
    backup = backup_game(game_id, "导入前 · 自动快照")
    for dest, data in staged:
        atomic_write(dest, data)
    scan_saves(game)
    put_game(game)
    return {"game": game, "backup": backup, "paths": [str(dest) for dest, _ in staged if dest.suffix == ".save"], "message": f"已导入 {len(staged)} 个存档文件。", "skipped": skipped, "count": len(staged)}


def export_saves(game_id, destination):
    game = get_game(game_id)
    scan_saves(game)
    files = [(index, Path(loc["path"]), p) for index, loc in enumerate(game["saveLocations"]) for p in save_files(loc["path"])]
    if not files:
        raise SaveToolError("没有可导出的存档。")
    target = Path(destination).resolve()
    if target.suffix.lower() != ".zip":
        target = target / (re.sub(r'[<>:"/\\|?*]', "_", game["name"]) + "-saves.zip")
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        # A single selected source is directly importable; mirrors are in separate folders.
        for index, root, file in files:
            relative = file.relative_to(root).as_posix()
            archive.write(file, relative if index == 0 else f"mirror-{index}/{relative}")
    return {"path": str(target), "message": f"已导出 {len(files)} 个存档文件。"}


def adb_executable():
    bundled = storage.APP_DIR / "tools/platform-tools/adb.exe"
    candidates = [bundled]
    for variable in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if sdk := os.environ.get(variable):
            candidates.append(Path(sdk) / "platform-tools/adb.exe")
    if local_app_data := os.environ.get("LOCALAPPDATA"):
        candidates.append(Path(local_app_data) / "Android/Sdk/platform-tools/adb.exe")
    return next((str(path) for path in candidates if path.is_file()), None) or shutil.which("adb.exe")


def adb(args, serial=None, timeout=30, binary=False, check=True):
    executable = adb_executable()
    if not executable:
        raise SaveToolError("未找到 ADB。请安装 Android SDK Platform-Tools，并将 platform-tools 加入 PATH。 / Install Android SDK Platform-Tools and add platform-tools to PATH.")
    command = [executable] + (["-s", serial] if serial else []) + list(args)
    options = {"creationflags": 0x08000000} if os.name == "nt" else {}
    try:
        result = subprocess.run(command, capture_output=True, timeout=timeout, **options)
    except subprocess.TimeoutExpired:
        raise SaveToolError("ADB 操作超时，请检查设备连接。")
    if check and result.returncode:
        message = result.stderr.decode("utf-8", "replace").strip() or result.stdout.decode("utf-8", "replace").strip() or "ADB 操作失败。"
        if "Permission denied" in message or "remote open failed" in message:
            raise SaveToolError("设备存档受 Android 应用隔离保护，无法直接读取。请在游戏内导出，或使用可访问的共享目录。 / The app's private save is protected by Android; export it in-game or use an accessible shared folder.")
        raise SaveToolError(message)
    return result.stdout if binary else result.stdout.decode("utf-8", "replace").strip()


def adb_devices():
    executable = adb_executable()
    if not executable:
        return {"available": False, "path": "", "devices": []}
    output = adb(["devices", "-l"])
    devices = []
    for line in output.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2:
            continue
        details = dict(p.split(":", 1) for p in parts[2:] if ":" in p)
        devices.append({"serial": parts[0], "status": parts[1], "model": details.get("model", parts[0]).replace("_", " ")})
    return {"available": True, "path": executable, "devices": devices}


def valid_package(package):
    if not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+", package or ""):
        raise SaveToolError("请输入有效的 Android 应用包名。")
    return package


def adb_packages(serial, all_packages=False):
    output = adb(["shell", "pm", "list", "packages"] + ([] if all_packages else ["-3"]), serial)
    return sorted(line.removeprefix("package:") for line in output.splitlines() if line.startswith("package:"))


def adb_root(serial):
    message = adb(["root"], serial)
    if "cannot run as root" in message:
        raise SaveToolError("此设备不支持 adb root。正式版手机通常只能读取共享存档，或使用游戏提供的导出功能。")
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        try:
            if adb(["shell", "id", "-u"], serial, timeout=3) == "0":
                return {"message": "模拟器调试权限已启用，可以重新读取存档。"}
        except SaveToolError:
            pass
        time.sleep(.3)
    raise SaveToolError("ADB 正在重新连接，请稍后刷新设备。")


def remote_files(serial, package):
    package = valid_package(package)
    locations = [f"/sdcard/Android/data/{package}/files/saves", f"/sdcard/Android/data/{package}/files", "files/saves", "files"]
    found = []
    for location in locations:
        private = not location.startswith("/")
        command = ["shell"] + (["run-as", package] if private else []) + ["find", location, "-maxdepth", "3", "-type", "f"]
        try:
            output = adb(command, serial, check=False)
        except SaveToolError:
            continue
        for line in output.splitlines():
            remote = line.strip()
            if "/sync/" in remote or remote.startswith("sync/"):
                continue
            if private == remote.startswith("/") or not remote.startswith(location.rstrip("/") + "/"):
                continue
            if "Permission denied" in remote or not re.fullmatch(r"[\w./@+ -]+", remote):
                continue
            name = PurePosixPath(remote).name
            if name in ("persistent", "security_keys.txt") or name.endswith(".save"):
                entry = {"remote": remote, "private": private, "name": name}
                if entry not in found:
                    found.append(entry)
    return found


def adb_pull_saves(game_id, serial, package=None):
    game = get_game(game_id)
    if game["platform"] != "android":
        raise SaveToolError("请选择 Android 游戏。")
    package = valid_package(package or game.get("packageName"))
    entries = remote_files(serial, package)
    if not entries:
        raise SaveToolError("未能读取存档。请先运行游戏并在手机上允许 USB 调试；Android 私有目录需要游戏支持 run-as。仅连接 ADB 无法越过系统的应用隔离。")
    stage = game_work(game) / ("pull-" + uuid.uuid4().hex[:8])
    stage.mkdir(parents=True, exist_ok=True)
    mappings = []
    skipped = []
    names = {}
    try:
        for entry in entries:
            local_name = entry["name"]
            if local_name in names and names[local_name] != entry["remote"]:
                local_name = hashlib.sha256(entry["remote"].encode()).hexdigest()[:8] + "/" + local_name
            names[local_name] = entry["remote"]
            try:
                if entry["private"]:
                    content = adb(["exec-out", "run-as", package, "cat", entry["remote"]], serial, binary=True)
                    if not content.strip():
                        raise SaveToolError("empty private save")
                    atomic_write(safe_child(stage, local_name), content)
                else:
                    local = safe_child(stage, local_name)
                    local.parent.mkdir(parents=True, exist_ok=True)
                    adb(["pull", entry["remote"], str(local)], serial)
                mappings.append(entry | {"local": local_name})
            except SaveToolError as error:
                # Android can expose a listing but deny reads for app-owned files.
                # Keep the readable slots instead of aborting the whole pull.
                skipped.append({"name": entry["name"], "remote": entry["remote"], "reason": str(error)})
        if not mappings:
            reasons = "；".join(f"{item['name']}: {item['reason']}" for item in skipped[:3])
            raise SaveToolError("设备存档均受 Android 应用隔离保护，未写入任何文件。" + (f" {reasons}" if reasons else " 请在游戏内导出，或使用可访问的共享目录。"))
        # Backup the previous workspace before replacing it, then keep a snapshot of the device originals.
        backup_game(game_id, "设备读取前 · 本地快照")
        target = game_work(game) / "device-saves"
        for entry in mappings:
            atomic_write(safe_child(target, entry["local"]), safe_child(stage, entry["local"]).read_bytes())
    finally:
        # The staged copy is now atomic in device-saves, or never committed.
        if stage.is_dir():
            import shutil
            shutil.rmtree(stage, ignore_errors=True)
    write_json(game_work(game) / "device-map.json", {"serial": serial, "package": package, "files": mappings})
    game.update({"deviceSerial": serial, "packageName": package, "lastAction": "设备存档已读取"})
    scan_saves(game)
    put_game(game)
    backup = backup_game(game_id, "设备原始存档 · 自动备份")
    slots = sum(1 for item in mappings if item["name"].endswith(".save"))
    message = f"已读取 {len(mappings)} 个文件，其中 {slots} 个剧情槽位。"
    if slots == 0:
        message += " 未发现可读的故事存档。"
    if skipped:
        message += f" 跳过 {len(skipped)} 个受 Android 保护的文件：{', '.join(item['name'] for item in skipped[:5])}。"
    return {"game": get_game(game_id), "backup": backup, "skipped": skipped, "message": message}


def adb_push_saves(game_id, serial=None, paths=None):
    game = get_game(game_id)
    mapping = read_json(game_work(game) / "device-map.json")
    if not mapping:
        raise SaveToolError("请先从设备读取原始存档，再写回同一应用。")
    serial = serial or mapping["serial"]
    if serial != mapping["serial"]:
        raise SaveToolError("写回设备与读取时不同，请先重新读取该设备的存档。")
    package = valid_package(mapping["package"])
    if paths is not None:
        requested = {str(Path(path).resolve()) for path in paths}
        matching = [entry for entry in mapping["files"] if str(safe_child(game_work(game) / "device-saves", entry["local"]).resolve()) in requested]
        if not requested or len(matching) != len(requested):
            raise SaveToolError("所选存档缺少设备映射。 / Selected saves have no device mapping.")
    else:
        matching = mapping["files"]
    if adb(["shell", "pidof", package], serial, check=False).strip():
        raise SaveToolError("游戏仍在设备上运行，请先退出游戏，再写回存档。")
    import compatibility
    existing_remotes = {e["remote"] for e in remote_files(serial, package)}
    pending = []
    for entry in matching:
        if entry["name"] == "security_keys.txt":
            continue
        if not re.fullmatch(r"[\w./@+-]+", entry["remote"]) or ".." in PurePosixPath(entry["remote"]).parts:
            raise SaveToolError("Unsafe device destination")
        local = safe_child(game_work(game) / "device-saves", entry["local"])
        if not local.is_file():
            raise SaveToolError("本地存档文件缺失。")
        if entry.get("generated") and entry["remote"] in existing_remotes:
            raise SaveToolError("设备槽位已存在，已停止写回；请选择新槽位。 / Device slot conflict; choose a new slot.")
        try:
            compatibility.verify_device_signature(sys.modules[__name__], local, entry, serial, package)
        except SaveToolError:
            # A local slot may have been signed by another install. Re-sign the
            # exact logged state with this device's readable key before upload.
            atomic_write(local, compatibility.resign_for_device(sys.modules[__name__], local, entry, serial, package))
            compatibility.verify_device_signature(sys.modules[__name__], local, entry, serial, package)
        pending.append((entry, local, digest(local)))
    # Pull a fresh device snapshot into an independent immutable backup before every push.
    backup_id = dt.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    snapshot = backup_root() / game_id / backup_id
    snapshot.mkdir(parents=True, exist_ok=False)
    records = []
    for index, entry in enumerate(matching):
        if entry.get("generated") and entry["remote"] not in existing_remotes:
            continue
        file = snapshot / "device" / str(index) / entry["name"]
        file.parent.mkdir(parents=True, exist_ok=True)
        if entry["private"]:
            atomic_write(file, adb(["exec-out", "run-as", package, "cat", entry["remote"]], serial, binary=True))
        else:
            adb(["pull", entry["remote"], str(file)], serial)
        records.append({"relative": file.relative_to(snapshot).as_posix(), "original": str(safe_child(game_work(game) / "device-saves", entry["local"])), "sha256": digest(file), "size": file.stat().st_size, "kind": "save", "remote": entry["remote"]})
    write_json(snapshot / "manifest.json", {"schema": SCHEMA, "id": backup_id, "gameId": game_id, "gameName": game["name"], "createdAt": now(), "reason": "写回前 · 设备原始存档", "size": sum(r["size"] for r in records), "files": records, "patchWasInstalled": False})
    for entry, local, expected in pending:
        if digest(local) != expected:
            raise SaveToolError("本地存档在写回前变化，已停止。")
        if entry["private"]:
            remote_temp = f"/data/local/tmp/renpy-save-{uuid.uuid4().hex}.tmp"
            adb(["push", str(local), remote_temp], serial)
            try:
                # All interpolated tokens are validated above; no user shell expressions enter here.
                adb(["shell", "run-as", package, "sh", "-c", f"'cat {remote_temp} > {entry['remote']}'"], serial)
            finally:
                adb(["shell", "rm", "-f", remote_temp], serial, check=False)
        else:
            adb(["push", str(local), entry["remote"]], serial)
        readback = adb((["exec-out", "run-as", package, "cat", entry["remote"]] if entry["private"] else ["exec-out", "cat", entry["remote"]]), serial, binary=True)
        if hashlib.sha256(readback).hexdigest() != expected:
            raise SaveToolError("设备回读哈希不符，原件备份位于 " + str(snapshot))
    for entry, _, _ in pending:
        entry["generated"] = False
    write_json(game_work(game) / "device-map.json", mapping)
    game["lastAction"] = "存档已写回设备"
    put_game(game)
    return {"game": game, "message": "存档已写回设备；写回前的设备原件已备份。"}


def update_settings(**settings):
    state = registry()
    if "backupRoot" in settings and settings["backupRoot"] != state["settings"].get("backupRoot"):
        previous = str(backup_root())
        state["previousBackupRoots"] = list(dict.fromkeys(state.get("previousBackupRoots", []) + [previous]))
    allowed = ("adbPath", "backupRoot", "theme", "reducedMotion", "locale", "androidBuildTools", "javaPath", "renpySdk")
    state["settings"].update({k: v for k, v in settings.items() if k in allowed})
    save_registry(state)
    return state["settings"]


def open_path(path=None, game_id=None, kind="game"):
    if game_id:
        game = get_game(game_id)
        path = game["gameDir"] if kind == "game" else (game["saveLocations"][0]["path"] if game["saveLocations"] else str(game_work(game)))
    target = Path(path or DATA).resolve()
    if not target.exists():
        raise SaveToolError("目录还不存在。")
    if os.name == "nt":
        os.startfile(str(target if target.is_dir() else target.parent))
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(target)])
    return {"path": str(target)}


def bootstrap():
    state = registry()
    return state | {"backups": list_backups(), "dataDir": str(DATA), "storage": storage.describe(sys.modules[__name__]), "version": "0.3.2", "adbAvailable": bool(adb_executable())}

def start_job(operation, args, identity=None):
    import jobs
    return jobs.start(sys.modules[__name__], operation, args, identity)

def job_status(identity, cancel=False):
    import jobs
    return jobs.status(sys.modules[__name__], identity, cancel)

def detect_compatibility(game_id, path="", serial="", package=""):
    import compatibility
    return compatibility.detect(sys.modules[__name__], game_id, path, serial, package)

def associate_device_target(game_id, serial, target_id, paths, package=""):
    import compatibility
    return compatibility.associate(sys.modules[__name__], game_id, serial, target_id, paths, package)

def install_apk(game_id, path, serial, launch=False):
    import android_builder
    return android_builder.install(sys.modules[__name__], game_id, path, serial, launch)

def game_icon(game_id):
    import game_icons
    return game_icons.extract(sys.modules[__name__], game_id)

def list_save_files(game_id):
    import save_manager
    return save_manager.list_files(sys.modules[__name__], game_id)

def save_file_details(game_id, path):
    import save_manager
    return save_manager.details(sys.modules[__name__], game_id, path)

def manage_save_files(game_id, operation, entries, name="", acknowledge_persistent=False):
    import save_manager
    return save_manager.change(sys.modules[__name__], game_id, operation, entries, name, acknowledge_persistent)

def undo_save_change(game_id, backup_id):
    import save_manager
    return save_manager.undo(sys.modules[__name__], game_id, backup_id)

def export_save_selection(game_id, entries, destination):
    import save_manager
    return save_manager.export_selected(sys.modules[__name__], game_id, entries, destination)


def android_inventory(serial):
    import android_devices
    return android_devices.inventory(sys.modules[__name__], serial)


def android_check(game_id, serial, package=""):
    import android_devices
    return android_devices.check_game(sys.modules[__name__], game_id, serial, package)


def android_write(game_id, serial, package, target_id, paths, acknowledge_version=False):
    import android_devices
    return android_devices.write_selected(sys.modules[__name__], game_id, serial, package, target_id, paths, acknowledge_version)


def android_transfer(game_id, source_serial, source_package, target_serial, target_package, names=None, overwrite=False, acknowledge=False, paths=None, persistent_path="", acknowledge_persistent=False, job_id=""):
    import save_transfer
    return save_transfer.device_to_device(sys.modules[__name__], game_id, source_serial, source_package, target_serial, target_package, names, overwrite, acknowledge, paths, persistent_path, acknowledge_persistent, job_id)


def export_save_package(game_id, paths, destination, include_keys=False, persistent_path="", acknowledge_persistent=False, expected_hashes=None):
    import save_transfer
    return save_transfer.export_package(sys.modules[__name__], game_id, paths, destination, include_keys, persistent_path, acknowledge_persistent, expected_hashes)


def import_save_package(game_id, path, overwrite=False, acknowledge=False):
    import save_transfer
    return save_transfer.import_package(sys.modules[__name__], game_id, path, overwrite, acknowledge)

def write_local_saves(**args):
    import save_transfer
    return save_transfer.write_local(sys.modules[__name__], **args)

def sync_upload(game_id, paths, acknowledge=False, persistent_path="", acknowledge_persistent=False, batch=False, job_id=""):
    import renpy_sync
    return renpy_sync.upload(sys.modules[__name__], game_id, paths, acknowledge,
                             progress=lambda *args: task_progress(*args),
                             persistent_path=persistent_path, acknowledge_persistent=acknowledge_persistent, batch=batch, job_id=job_id)


def sync_download(game_id, sync_id, acknowledge=False, overwrite=False):
    import renpy_sync
    return renpy_sync.download(sys.modules[__name__], game_id, sync_id, acknowledge, overwrite, progress=lambda *args: task_progress(*args))


def runtime_capability(game_id, sdk_path=""):
    import runtime_initialization
    return runtime_initialization.capability(sys.modules[__name__], game_id, sdk_path)


def initialize_save(game_id, slot="", description="", target="", sdk_path="", acknowledge_runtime=False, editor_key=True):
    import runtime_initialization
    return runtime_initialization.create(sys.modules[__name__], game_id, slot, description, target, sdk_path,
                                         acknowledge_runtime, editor_key, progress=task_progress)


def delete_backup(game_id, backup_id, manifest_sha256, acknowledge=False):
    import backup_management
    return backup_management.delete(sys.modules[__name__], game_id, backup_id, manifest_sha256, acknowledge)


def slot_layout(game_id):
    import slot_layout as slots
    return slots.layout(sys.modules[__name__], game_id)


def confirm_slot_layout(game_id, count):
    import slot_layout as slots
    return slots.confirm(sys.modules[__name__], game_id, count)

def allocate_slot(game_id, source="", page=None, position=None):
    import slot_layout as slots
    game = get_game(game_id)
    if source:
        source = workbench.slot_path(game, source)
    return {"name": slots.allocate(sys.modules[__name__], game_id, source, page, position)}


def prepare_runtime(game_id):
    import runtime_manager
    return runtime_manager.prepare(sys.modules[__name__], game_id, task_progress)


def open_runtime_download(game_id):
    import runtime_manager
    return runtime_manager.open_download(sys.modules[__name__], game_id)


def build_save_group(**args):
    import save_groups
    return save_groups.build(sys.modules[__name__], progress=task_progress, **args)


def gallery_status(game_id):
    import save_groups
    return save_groups.status(sys.modules[__name__], game_id)

COMMANDS = {f.__name__: f for f in [bootstrap, import_game, analyze_game, backup_game, list_backups, restore_backup, preview_unlock, apply_unlock, remove_patch, export_unlock, configure_save, import_save, export_saves, adb_devices, adb_packages, adb_root, adb_pull_saves, adb_push_saves, update_settings, open_path]}
COMMANDS.update({f.__name__: f for f in [start_job, job_status, detect_compatibility, associate_device_target, install_apk, game_icon, list_save_files, save_file_details, manage_save_files, undo_save_change, export_save_selection]})
COMMANDS.update({f.__name__: f for f in [android_inventory, android_check, android_write, android_transfer, export_save_package, import_save_package, write_local_saves]})
COMMANDS.update({f.__name__: f for f in [sync_upload, sync_download]})
COMMANDS.update({f.__name__: f for f in [runtime_capability, initialize_save]})
COMMANDS.update({f.__name__: f for f in [delete_backup, slot_layout, confirm_slot_layout, allocate_slot, prepare_runtime, open_runtime_download, build_save_group, gallery_status]})
from save_workbench import Workbench
workbench = Workbench(sys.modules[__name__])
COMMANDS.update({name: getattr(workbench, name) for name in ("list_slots", "inspect_slot", "story_graph", "story_positions", "story_position", "get_workspace", "save_workspace", "build_slot", "slot_history", "node_preview", "create_blank_slot")})
import edit_drafts
COMMANDS.update({name: functools.partial(handler, sys.modules[__name__]) for name, handler in {
    "list_edit_drafts": edit_drafts.list_drafts, "write_edit_draft": edit_drafts.write,
    "delete_edit_draft": edit_drafts.delete,
}.items()})
READ_ONLY = {"bootstrap", "list_backups", "preview_unlock", "adb_devices", "adb_packages", "open_path", "open_runtime_download", "list_slots", "inspect_slot", "get_workspace", "job_status", "start_job", "list_save_files", "save_file_details", "runtime_capability", "slot_layout", "gallery_status"}
READ_ONLY.add("list_edit_drafts")


def dispatch(request):
    command = request.get("command", "")
    args = request.get("args", {})
    if command not in COMMANDS or not isinstance(args, dict):
        raise SaveToolError("未知的本地命令。")
    if command in READ_ONLY:
        return COMMANDS[command](**args)
    if not storage.describe(sys.modules[__name__])["writable"]:
        raise SaveToolError("数据目录不可写，请在偏好设置中选择可写目录。 / Select a writable data directory in Settings.")
    with transaction_lock():
        return COMMANDS[command](**args)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--job":
        import jobs
        jobs.worker(sys.modules[__name__], sys.argv[2])
        return
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        request = json.loads(sys.stdin.read())
        result = {"ok": True, "data": dispatch(request)}
    except Exception as error:
        if not isinstance(error, SaveToolError):
            traceback.print_exc(file=sys.stderr)
        result = {"ok": False, "error": str(error) or type(error).__name__, "code": getattr(error, "code", "operation-failed"), "details": getattr(error, "details", None)}
    sys.stdout.write(json.dumps(result, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
