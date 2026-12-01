"""Standard single-APK repacking, without executing imported game code on PC."""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import struct
import subprocess
import time
import uuid
import zipfile
import zlib


def tools(core):
    settings = core.registry()["settings"]
    candidates = [Path(settings["androidBuildTools"])] if settings.get("androidBuildTools") else []
    local_app_data = os.environ.get("LOCALAPPDATA")
    default_sdk = str(Path(local_app_data) / "Android/Sdk") if local_app_data else ""
    for sdk in (os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"), default_sdk):
        if sdk:
            candidates.extend(sorted((Path(sdk) / "build-tools").glob("*"), reverse=True))
    build = next((p for p in candidates if (p / "zipalign.exe").is_file() and (p / "lib/apksigner.jar").is_file()), None)
    java = settings.get("javaPath") or shutil.which("java") or ""
    keytool = str(Path(java).parent / "keytool.exe") if java else ""
    return {"ready": bool(build and Path(java).is_file() and Path(keytool).is_file()), "buildTools": str(build or ""), "java": java, "keytool": keytool, "links": ["https://developer.android.com/studio", "https://developer.android.com/tools/apksigner", "https://adoptium.net/temurin/releases/"]}


def manifest_strings(data):
    if data[:2] != b"\x03\x00":
        raise ValueError("Unsupported Android manifest")
    offset = 8
    while offset < len(data):
        kind, header, size = struct.unpack_from("<HHI", data, offset)
        if size < header or offset + size > len(data):
            raise ValueError("Invalid manifest chunk")
        if kind == 1:
            count, styles, flags, start, _ = struct.unpack_from("<IIIII", data, offset + 8)
            if styles:
                raise ValueError("Styled manifest string pools are unsupported")
            strings = []
            def length(pos, utf8):
                if utf8:
                    n = data[pos]
                    return (((n & 127) << 8) | data[pos + 1], pos + 2) if n & 128 else (n, pos + 1)
                n = struct.unpack_from("<H", data, pos)[0]
                return (((n & 32767) << 16) | struct.unpack_from("<H", data, pos + 2)[0], pos + 4) if n & 32768 else (n, pos + 2)
            for i in range(count):
                rel = struct.unpack_from("<I", data, offset + header + i * 4)[0]
                pos = offset + start + rel
                n, pos = length(pos, bool(flags & 256))
                if flags & 256:
                    n, pos = length(pos, True)
                    strings.append(data[pos:pos+n].decode("utf-8"))
                else:
                    strings.append(data[pos:pos+2*n].decode("utf-16le"))
            return offset, size, strings
        offset += size
    raise ValueError("Missing manifest strings")


def rewrite_manifest(data, old, new):
    pool_offset, pool_size, strings = manifest_strings(data)
    result = bytearray(data)
    offset = 8
    def intern(value):
        if value not in strings:
            strings.append(value)
        return strings.index(value)
    while offset < len(data):
        kind, header, size = struct.unpack_from("<HHI", data, offset)
        if kind == 0x102:
            tag = strings[struct.unpack_from("<I", data, offset+20)[0]]
            attr_start, attr_size, count = struct.unpack_from("<HHH", data, offset+24)
            for i in range(count):
                pos = offset + 16 + attr_start + i*attr_size
                _, name_idx, raw, _, _, value_type, value = struct.unpack_from("<IIIHBBI", data, pos)
                name = strings[name_idx]
                if tag == "manifest" and name in ("split", "sharedUserId"):
                    raise ValueError("Split APKs and shared user identifiers are unsupported")
                if value_type != 3:
                    if old != new and name in ("authorities", "targetActivity", "appComponentFactory", "backupAgent", "permission", "readPermission", "writePermission") and value_type == 1:
                        raise ValueError("A component identifier references resources; cannot safely rename this APK")
                    continue
                text = strings[raw if raw != 0xffffffff else value]
                replacement = text
                if tag == "manifest" and name == "package":
                    replacement = new
                elif tag in ("application", "activity", "activity-alias", "service", "receiver", "provider", "instrumentation") and name in ("name", "targetActivity", "backupAgent", "appComponentFactory", "manageSpaceActivity"):
                    replacement = old + text if text.startswith(".") else old + "." + text if "." not in text else text
                elif name in ("authorities", "permission", "readPermission", "writePermission", "targetPackage") or tag.startswith("permission") and name == "name":
                    replacement = text.replace(old, new)
                if replacement != text:
                    index = intern(replacement)
                    struct.pack_into("<I", result, pos+8, index)
                    struct.pack_into("<I", result, pos+16, index)
        offset += size
    encoded, offsets = bytearray(), []
    for text in strings:
        raw = text.encode("utf-16le")
        units = len(raw)//2
        if units >= 32768:
            raise ValueError("Manifest string is too long")
        offsets.append(len(encoded))
        encoded.extend(struct.pack("<H", units) + raw + b"\x00\x00")
    encoded.extend(b"\x00" * (-len(encoded) % 4))
    start = 28+4*len(strings)
    pool = struct.pack("<HHIIIIII", 1, 28, start+len(encoded), len(strings), 0, 0, start, 0) + struct.pack("<"+"I"*len(offsets), *offsets) + encoded
    result = result[:pool_offset] + pool + result[pool_offset+pool_size:]
    struct.pack_into("<I", result, 4, len(result))
    return bytes(result)


def import_identity(saves):
    """Slot filenames are part of the import identity, including byte duplicates."""
    payload = [(name, hashlib.sha256(raw).hexdigest()) for name, raw in sorted(saves.items())]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()[:20]


def import_script(identity, names):
    # Runs inside the game's runtime only, after its save-token initialization.
    return '''# RenPy Save Tool one-time import
init 999 python:
    def _rpsb_import():
        import os, json, io, zipfile, hashlib
        destination = config.savedir
        if not destination:
            return
        os.makedirs(destination, exist_ok=True)
        marker = os.path.join(destination, ".rpsb-%s")
        if os.path.exists(marker):
            return
        receipt = []
        for name in %r:
            target = os.path.join(destination, name)
            if os.path.exists(target):
                receipt.append({"slot": name, "state": "exists"})
                continue
            with renpy.file("_rpsb/" + name) as source:
                raw = source.read()
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                parts = [(info.filename, archive.read(info)) for info in archive.infolist()]
            output = io.BytesIO()
            with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
                for key, data in parts:
                    if key != "signatures":
                        archive.writestr(key, data)
                log = next(data for key, data in parts if key == "log")
                archive.writestr("signatures", renpy.savetoken.sign_data(log))
            with open(target, "xb") as out:
                out.write(output.getvalue())
            receipt.append({"slot": name, "state": "imported", "sha256": hashlib.sha256(output.getvalue()).hexdigest()})
        with open(marker, "w") as out:
            json.dump(receipt, out)
    config.start_callbacks.append(_rpsb_import)
    _rpsb_import()
''' % (identity, names)

def compiled_import(core, game, source):
    """Serialize our own two inert AST nodes, using the source script format."""
    from decompiler.renpycompat import CLASS_FACTORY
    from save_workbench import safe_loads
    root = core.game_work(game) / "extracted"
    candidates = list(root.rglob("*.rpyc"))
    if not candidates:
        raise core.SaveToolError("No standard compiled script header")
    raw = candidates[0].read_bytes()
    if raw.startswith(b"RENPY RPC2"):
        slot, start, size = struct.unpack_from("<III", raw, 10)
        if slot != 1:
            raise core.SaveToolError("Unsupported script header")
        payload = core.bounded_decompress(raw[start:start+size])[0]
    else:
        payload = core.bounded_decompress(raw)[0]
    metadata, _ = safe_loads(payload)
    if not isinstance(metadata, dict) or not isinstance(metadata.get("version"), int) or metadata.get("key", "unlocked") != "unlocked":
        raise core.SaveToolError("Locked or unsupported compiled scripts")
    # The host never compiles or runs imported game Python. This source is ours.
    code_text = "\n".join(line[4:] for line in source.splitlines()[2:]) + "\n"
    compile(code_text, "<save-import>", "exec")
    pycode = CLASS_FACTORY("PyCode", "renpy.ast")()
    pycode.__setstate__((1, code_text, ("zz_rpsb_import.rpy", 1), "exec", 3, None, 0))
    python = CLASS_FACTORY("Python", "renpy.ast")()
    python.__dict__.update(filename="zz_rpsb_import.rpy", linenumber=1, col_offset=0, name_version=1900300, name_serial=1, code=pycode, store="store", hide=False)
    init = CLASS_FACTORY("Init", "renpy.ast")()
    init.__dict__.update(filename="zz_rpsb_import.rpy", linenumber=1, col_offset=0, name_version=1900300, name_serial=2, priority=999, block=[python])
    # PyCode has a tuple state in Ren'Py, not its analysis object's __dict__.
    klass = type(pycode)
    previous = klass.__dict__.get("__getstate__")
    klass.__getstate__ = lambda self: (1, self.source, self.location, self.mode, 3, None, 0)
    try:
        payload = core.persistent_dumps(({"version": metadata["version"], "key": "unlocked"}, [init]))
    finally:
        if previous is None:
            del klass.__getstate__
        else:
            klass.__getstate__ = previous
    compressed = zlib.compress(payload, 3)
    return b"RENPY RPC2" + struct.pack("<III", 1, 46, len(compressed)) + b"\0"*24 + compressed

def rewrite_resources(data, old, new):
    """Change only ResTable_package.name; resource IDs and all values stay intact."""
    kind, header, size = struct.unpack_from("<HHI", data)
    if kind != 2 or size != len(data):
        raise ValueError("Unsupported resource table")
    result, offset, matched = bytearray(data), header, 0
    encoded = new.encode("utf-16le")
    if len(encoded) >= 256:
        raise ValueError("Package name is too long")
    while offset < len(data):
        chunk, chunk_header, chunk_size = struct.unpack_from("<HHI", data, offset)
        if chunk_size < chunk_header or offset + chunk_size > len(data):
            raise ValueError("Invalid resource table chunk")
        if chunk == 0x200:
            if chunk_header < 284:
                raise ValueError("Unsupported resource package")
            name = data[offset+12:offset+268].decode("utf-16le").split("\0")[0]
            if name == old:
                result[offset+12:offset+268] = encoded + b"\0" * (256-len(encoded))
                matched += 1
        offset += chunk_size
    if matched != 1:
        raise ValueError("Resource package identifier cannot be safely adjusted")
    return bytes(result)


def build_apk(core, game_id, paths, mode="parallel", progress=lambda *a: None):
    game = core.get_game(game_id)
    if game["platform"] != "android" or mode not in ("parallel", "original") or not 1 <= len(paths) <= 12:
        raise core.SaveToolError("Select an Android game and 1–12 story saves.")
    tool = tools(core)
    if not tool["ready"]:
        raise core.SaveToolError("Configure JDK and Android Build Tools first.")
    source = Path(game["sourcePath"])
    source_hash = core.digest(source)
    old = core.valid_package(game["packageName"])
    new = old + ".rpsb" if mode == "parallel" else old
    folder = core.game_work(game) / "apk-builds" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    saves = {}
    for path in paths:
        file = core.workbench.slot_path(game, path)
        _, _, parts = core.workbench.read_slot(file)
        version = json.loads(parts.get("json", b"{}")).get("_renpy_version", [])
        if version and version[0] < 8:
            raise core.SaveToolError("此 APK 导入适配器需要 Ren'Py 8 / Python 3。旧引擎仍可解析及编辑存档。 / APK import currently requires Ren'Py 8 / Python 3.")
        if file.name in saves:
            raise core.SaveToolError("Duplicate slot names")
        saves[file.name] = file.read_bytes()
    def run(args, stage, percent, timeout=240):
        progress(stage, percent)
        with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=0x08000000 if os.name == "nt" else 0) as process:
            deadline = time.monotonic() + timeout
            try:
                while True:
                    try:
                        out, err = process.communicate(timeout=.5)
                        break
                    except subprocess.TimeoutExpired:
                        progress(stage, percent)
                        if time.monotonic() > deadline:
                            raise core.SaveToolError("Android tool timed out")
            except BaseException:
                process.kill()
                process.communicate()
                raise
        if process.returncode:
            raise core.SaveToolError((err + out).decode("utf-8", "replace")[-2500:])
        return out.decode("utf-8", "replace")
    unsigned = folder / "unsigned.apk"
    with zipfile.ZipFile(source) as original:
        if any(n.startswith(("assets/split_", "splits/")) for n in original.namelist()):
            raise core.SaveToolError("Split APK is unsupported")
        if len(original.namelist()) != len(set(original.namelist())):
            raise core.SaveToolError("APK has duplicate entries")
        manifest = rewrite_manifest(original.read("AndroidManifest.xml"), old, new)
        resources = rewrite_resources(original.read("resources.arsc"), old, new) if mode == "parallel" else original.read("resources.arsc")
        prefix = "assets/x-game/" if any(n.startswith("assets/x-game/") for n in original.namelist()) else "assets/game/"
        if not any(n.startswith(prefix) for n in original.namelist()):
            raise core.SaveToolError("No standard Ren'Py assets")
        def asset(name):
            return prefix + ("/".join("x-"+p for p in name.split("/")) if prefix.endswith("x-game/") else name)
        script_name = asset("zz_rpsb_import.rpyc")
        if script_name in original.namelist() or asset("zz_rpsb_import.rpy") in original.namelist():
            raise core.SaveToolError("Source already contains an import patch")
        total = max(1, sum(e.file_size for e in original.infolist()))
        copied = 0
        with zipfile.ZipFile(unsigned, "w", allowZip64=True) as output:
            for entry in original.infolist():
                progress("copy-assets", 5+copied/total*55)
                if entry.filename.upper().startswith("META-INF/") and entry.filename.upper().endswith((".SF", ".RSA", ".DSA", ".EC", "MANIFEST.MF")):
                    continue
                if entry.filename == "AndroidManifest.xml":
                    output.writestr(entry, manifest)
                elif entry.filename == "resources.arsc":
                    output.writestr(entry, resources)
                else:
                    with original.open(entry) as src, output.open(entry, "w") as dst:
                        while chunk := src.read(4*1024**2):
                            progress("copy-assets", 5+copied/total*55)
                            dst.write(chunk)
                            copied += len(chunk)
                if entry.filename != "AndroidManifest.xml":
                    continue
            identity = import_identity(saves)
            output.writestr(script_name, compiled_import(core, game, import_script(identity, list(saves))))
            for name, raw in saves.items():
                output.writestr(asset("_rpsb/"+name), raw)
    aligned, signed = folder / "aligned.apk", folder / ("RenPySaveTool-" + mode + ".apk")
    build = Path(tool["buildTools"])
    run([str(build/"zipalign.exe"), "-P", "16", "-f", "4", str(unsigned), str(aligned)], "align", 66)
    key_dir = core.DATA / "keys"
    key_dir.mkdir(parents=True, exist_ok=True)
    key, password_file = key_dir/"apk-signing.p12", key_dir/"apk-signing-password.txt"
    if not password_file.exists():
        core.atomic_write(password_file, secrets.token_urlsafe(36).encode())
    if not key.exists():
        run([tool["keytool"], "-genkeypair", "-keystore", str(key), "-storetype", "PKCS12", "-storepass:file", str(password_file), "-keypass:file", str(password_file), "-alias", "rpsb", "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000", "-dname", "CN=RenPy Save Tool"], "signing-key", 72)
    signer = [tool["java"], "-jar", str(build/"lib/apksigner.jar")]
    run(signer + ["sign", "--ks", str(key), "--ks-pass", "file:"+str(password_file), "--ks-key-alias", "rpsb", "--out", str(signed), str(aligned)], "sign", 78)
    verification = run(signer + ["verify", "--verbose", "--print-certs", str(signed)], "verify-signature", 90)
    run([str(build/"zipalign.exe"), "-c", "-P", "16", "4", str(signed)], "verify-alignment", 94)
    with zipfile.ZipFile(signed) as check, zipfile.ZipFile(source) as original:
        for entry in original.infolist():
            if entry.filename in ("AndroidManifest.xml", "resources.arsc") or entry.filename.upper().startswith("META-INF/"):
                continue
            if check.getinfo(entry.filename).CRC != entry.CRC or check.getinfo(entry.filename).file_size != entry.file_size:
                raise core.SaveToolError("APK resource verification failed")
        if check.read("AndroidManifest.xml") != manifest or check.read("resources.arsc") != resources:
            raise core.SaveToolError("APK identifiers failed readback verification")
    if core.digest(source) != source_hash:
        raise core.SaveToolError("Source APK changed during build")
    progress("complete", 99)
    receipt = {"path": str(signed), "original": str(source), "sourceHash": source_hash, "package": new, "mode": mode, "slots": list(saves), "sha256": core.digest(signed), "verification": verification, "importMarker": ".rpsb-"+identity, "createdAt": core.now(), "installed": False, "launched": False}
    core.write_json(folder/"receipt.json", receipt)
    # Verified final output and receipt remain; release only this build's
    # regenerable intermediate APKs.
    unsigned.unlink(missing_ok=True)
    aligned.unlink(missing_ok=True)
    return receipt


def install(core, game_id, path, serial, launch=False):
    game = core.get_game(game_id)
    file = core.storage.remap(core, path)
    root = (core.game_work(game)/"apk-builds").resolve()
    if not file.is_relative_to(root):
        raise core.SaveToolError("Select a verified APK built for this game")
    receipt_file = file.parent/"receipt.json"
    receipt = core.read_json(receipt_file)
    if not receipt or core.digest(file) != receipt["sha256"]:
        raise core.SaveToolError("APK verification receipt mismatch")
    receipt["path"] = str(file)
    if launch:
        if not receipt["installed"] or receipt.get("serial") != serial:
            raise core.SaveToolError("Install this APK on the selected device first")
        core.adb(["shell", "monkey", "-p", receipt["package"], "-c", "android.intent.category.LAUNCHER", "1"], serial)
        receipt["launchRequestedAt"] = core.now()
        receipt["launched"] = False
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            resumed = core.adb(["shell", "dumpsys", "activity", "activities"], serial, check=False)
            if any(receipt["package"] + "/" in line and ("mResumedActivity" in line or "topResumedActivity" in line) for line in resumed.splitlines()):
                receipt["launched"] = True
                break
            time.sleep(.3)
        receipt["runtimeLoad"] = "unverified"
    else:
        core.adb(["install", "-r", str(file)], serial, timeout=300)
        receipt.update(installed=True, serial=serial)
    core.write_json(receipt_file, receipt)
    return receipt
