"""Capabilities are observations, not promises of game acceptance."""
import os
import re
import uuid
import base64
from pathlib import Path, PurePosixPath


def device_targets(core, serial, package):
    package = core.valid_package(package)
    rows = []
    for remote, private in [(f"/sdcard/Android/data/{package}/files/saves", False), (f"/sdcard/Android/data/{package}/files", False), ("files/saves", True), ("files", True)]:
        prefix = ["shell"] + (["run-as", package] if private else [])
        # Test exit codes are unavailable via the string API, so use an explicit marker.
        readable = core.adb(prefix + ["sh", "-c", f"'test -d {remote} && test -r {remote} && echo FOLIO_OK'"], serial, check=False)
        if "FOLIO_OK" not in readable:
            continue
        probe = remote + "/.renpy-save-probe-" + uuid.uuid4().hex
        writable = core.adb(prefix + ["sh", "-c", f"'(umask 077; echo probe > {probe}) && cat {probe}'"], serial, check=False).strip() == "probe"
        cleanup = core.adb(prefix + ["sh", "-c", f"'rm -f {probe}; test ! -e {probe} && echo FOLIO_CLEAN'"], serial, check=False)
        rows.append({"id": ("private:" if private else "shared:") + remote, "remote": remote, "private": private, "readable": True, "writable": writable, "cleanup": "FOLIO_CLEAN" in cleanup})
    return rows


def detect(core, game_id, path="", serial="", package=""):
    game = core.get_game(game_id)
    rows = []
    def row(key, state, reason):
        rows.append({"key": key, "state": state, "reason": reason})
    row("format", "available" if game.get("analysis", {}).get("scriptCount") else "unverified", "Parsed scripts" if game.get("analysis", {}).get("scriptCount") else "No parsed scripts")
    inspected = None
    if path:
        try:
            inspected = core.workbench.inspect_slot(game_id, path)
            row("fields", "available", f'{len(inspected["variables"])} fields; game constraints remain unverified')
            file = Path(path)
            if inspected["signed"]:
                _, _, parts = core.workbench.read_slot(file)
                try:
                    core.sign_persistent(b"capability-probe", parts["signatures"], file.parent / "security_keys.txt")
                    row("signature", "available", "A compatible signing key is available")
                except core.SaveToolError as e:
                    row("signature", "unavailable", str(e))
            else:
                row("signature", "available", "Unsigned source slot")
        except Exception as e:
            row("fields", "unavailable", str(e))
            row("signature", "unverified", "No valid source slot")
    else:
        row("fields", "unverified", "Select a source .save")
        row("signature", "unverified", "Select a source .save")
    targets = []
    if game["platform"] == "android":
        if serial:
            package = core.valid_package(package or game["packageName"])
            installed = core.adb(["shell", "pm", "path", package], serial, check=False).startswith("package:")
            root = core.adb(["shell", "id", "-u"], serial, check=False).strip() == "0"
            running = bool(core.adb(["shell", "pidof", package], serial, check=False).strip())
            targets = device_targets(core, serial, package)
            row("read", "available" if targets and installed else "unavailable", f'{"Installed" if installed else "Package not installed"}; {"root" if root else "no root"}; {len(targets)} accessible targets; run-as checked')
            writable = [t for t in targets if t["writable"] and t["cleanup"]]
            row("write", "limited" if running else "available" if writable else "unavailable", "Close the game before writing" if running else "Probe verified" if writable else "No writable target")
            if any(not t["cleanup"] for t in targets):
                row("cleanup", "unavailable", "Probe cleanup failed; inspect the reported target")
        else:
            row("read", "unverified", "Select an ADB device")
            row("write", "unverified", "Select an ADB device")
    else:
        locations = [Path(loc["path"]) for loc in game["saveLocations"]]
        readable, read_errors = [], []
        for directory in locations:
            try:
                next(directory.iterdir(), None)
                readable.append(str(directory))
            except OSError as error:
                read_errors.append(str(error))
        row("read", "available" if readable else "unavailable" if locations else "unverified",
            "; ".join(readable or read_errors) or "No save folder")
        writable = False
        cleanup_failed = []
        for directory in locations:
            probe = directory / (".renpy-save-probe-" + uuid.uuid4().hex)
            try:
                with probe.open("xb") as file:
                    file.write(b"probe")
                writable = (probe.read_bytes() == b"probe") or writable
            except OSError:
                continue
            finally:
                if probe.exists():
                    try:
                        probe.unlink()
                    except OSError:
                        cleanup_failed.append(str(probe))
        row("write", "available" if writable else "unavailable", "Temporary write probe" if writable else "Save folder not writable")
        if cleanup_failed:
            row("cleanup", "unavailable", "Probe cleanup failed: " + "; ".join(cleanup_failed))
    row("newSlot", "available" if inspected and any(r["key"] == "signature" and r["state"] == "available" for r in rows) else "unverified", "Local new-slot generation; device destination checked separately")
    from android_builder import tools
    toolset = tools(core)
    row("apk", "limited" if game["platform"] == "android" and toolset["ready"] else "unavailable", "Standard single APK only; manifest and output still require validation" if toolset["ready"] else "Configure Android Build Tools and JDK")
    row("runtime", "unverified", "Only a real in-game load can verify game acceptance")
    return {"items": rows, "targets": targets, "tools": toolset, "checkedAt": core.now()}


def associate(core, game_id, serial, target_id, paths, package=""):
    game = core.get_game(game_id)
    package = core.valid_package(package or game["packageName"])
    targets = device_targets(core, serial, package)
    target = next((t for t in targets if t["id"] == target_id and t["writable"] and t["cleanup"]), None)
    if not target:
        raise core.SaveToolError("目标目录当前不可写。 / Target is not writable.")
    mapping_file = core.game_work(game) / "device-map.json"
    old = core.read_json(mapping_file, {})
    if old and (old["serial"] != serial or old["package"] != package):
        raise core.SaveToolError("设备映射属于其他设备或应用，请先重新读取。 / Device mapping mismatch.")
    mapping = old or {"serial": serial, "package": package, "files": []}
    stage = core.game_work(game) / "device-saves"
    core.backup_game(game_id, "关联设备前 · 本地快照")
    staged = []
    for path in paths:
        source = core.workbench.slot_path(game, path)
        if not re.fullmatch(r"[\w-]+\.save", source.name):
            raise core.SaveToolError("Unsupported slot name")
        core.workbench.read_slot(source)
        local = stage / source.name
        if source.resolve() != local.resolve():
            if local.exists():
                raise core.SaveToolError("本地槽位同名，请选择新槽位。 / Local slot conflict.")
        remote = target["remote"] + "/" + source.name
        if any(f["remote"] == remote and f["local"] != source.name for f in mapping["files"]):
            raise core.SaveToolError("Device mapping conflict")
        staged.append((local, source.read_bytes()))
        mapping["files"] = [f for f in mapping["files"] if f["remote"] != remote and f["local"] != source.name]
        mapping["files"].append({"remote": remote, "private": target["private"], "local": source.name, "name": source.name, "generated": True})
    for local, raw in staged:
        core.atomic_write(local, raw)
    core.write_json(mapping_file, mapping)
    return mapping


def verify_device_signature(core, local, entry, serial, package):
    """Check signatures against the target's existing keys, without changing them."""
    _, _, parts = core.workbench.read_slot(local) if local.suffix == ".save" else (None, None, {})
    if local.name == "persistent":
        raw, signature = core.bounded_decompress(local.read_bytes())
    else:
        raw, signature = parts["log"], parts.get("signatures", b"")
    remote = str(PurePosixPath(entry["remote"]).parent / "security_keys.txt")
    keys = core.adb((["exec-out", "run-as", package, "cat", remote] if entry["private"] else ["exec-out", "cat", remote]), serial, binary=True, check=False)
    trusted = set()
    import ecdsa
    for line in keys.decode("utf-8", "replace").splitlines():
        try:
            values = line.split()
            if values[0] == "signing-key":
                trusted.add(ecdsa.SigningKey.from_der(base64.b64decode(values[1])).verifying_key.to_der())
            elif values[0] == "verifying-key":
                trusted.add(base64.b64decode(values[1]))
        except (ValueError, IndexError):
            continue
    if not signature.strip() and not trusted:
        return
    for line in signature.splitlines():
        try:
            kind, public, signed = line.split()
            der = base64.b64decode(public)
            if kind == b"signature" and der in trusted and ecdsa.VerifyingKey.from_der(der).verify(base64.b64decode(signed), raw):
                return
        except Exception:
            continue
    raise core.SaveToolError("存档签名未被目标设备现有密钥认可，请读取同一设备的基础存档，或使用独立 APK。 / Target device does not trust this save signature. Read a source save from this device or build an independent APK.")


def resign_for_device(core, local, entry, serial, package):
    """Return a copy signed by the device's own key.

    The key file is world-readable for this game, while its persistent file is
    not. Re-signing a reviewed slot lets the game trust it without touching the
    device's private data. Missing or unreadable keys remain an explicit error.
    """
    import base64
    import io
    import zipfile
    import ecdsa
    remote_keys = str(PurePosixPath(entry["remote"]).parent / "security_keys.txt")
    keys = core.adb((["exec-out", "run-as", package, "cat", remote_keys] if entry.get("private") else ["exec-out", "cat", remote_keys]), serial, binary=True, check=False)
    if not keys.strip():
        raise core.SaveToolError("设备未提供签名密钥；请使用独立 APK。 / The device did not expose its signing key; use an independent APK.")
    _, _, parts = core.workbench.read_slot(local)
    signature = b""
    for line in keys.decode("utf-8", "replace").splitlines():
        try:
            values = line.split()
            if values[0] != "signing-key":
                continue
            key = ecdsa.SigningKey.from_der(base64.b64decode(values[1]))
            signature += b"signature " + base64.b64encode(key.get_verifying_key().to_der()) + b" " + base64.b64encode(key.sign(parts["log"])) + b"\n"
        except (ValueError, IndexError, ecdsa.BadSignatureError):
            continue
    if not signature:
        raise core.SaveToolError("设备签名密钥格式不可用。 / The device signing key is not usable.")
    parts["signatures"] = signature
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, value in parts.items():
            archive.writestr(name, value)
    return stream.getvalue()
