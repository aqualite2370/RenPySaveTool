"""Observe Android installations and deploy reviewed saves using bundled ADB."""
import os
from pathlib import Path
import re
import struct
import uuid
import zipfile
import xml.etree.ElementTree as ET


def apk_info(path):
    """Read version attributes without aapt or executing APK contents."""
    with zipfile.ZipFile(path) as archive:
        entry = archive.getinfo("AndroidManifest.xml")
        if entry.file_size > 8 * 1024**2:
            raise ValueError("Android manifest exceeds size limit")
        data = archive.read(entry)
    values = {}
    if data.lstrip().startswith(b"<"):
        root = ET.fromstring(data)
        values = {key.rsplit("}", 1)[-1]: value for key, value in root.attrib.items()}
    else:
        from android_builder import manifest_strings
        _, _, strings = manifest_strings(data)
        offset = 8
        while offset + 8 <= len(data):
            kind, header, size = struct.unpack_from("<HHI", data, offset)
            if size < header or offset + size > len(data):
                raise ValueError("Invalid Android manifest")
            if kind == 0x102 and strings[struct.unpack_from("<I", data, offset + 20)[0]] == "manifest":
                start, stride, count = struct.unpack_from("<HHH", data, offset + 24)
                for index in range(count):
                    position = offset + 16 + start + index * stride
                    _, name, raw, _, _, value_type, value = struct.unpack_from("<IIIHBBI", data, position)
                    if value_type == 3:
                        values[strings[name]] = strings[raw if raw != 0xffffffff else value]
                    elif value_type in (0x10, 0x11):
                        values[strings[name]] = str(value)
                break
            offset += size
    return {"package": values.get("package", ""), "versionName": values.get("versionName", ""),
            "versionCode": values.get("versionCode", ""), "versionCodeMajor": values.get("versionCodeMajor", "0"),
            "split": bool(values.get("split"))}


def require_device(core, serial):
    if not serial or not any(device["serial"] == serial and device["status"] == "device" for device in core.adb_devices()["devices"]):
        raise core.SaveToolError("设备未连接或尚未授权。 / Device is offline or unauthorized.")


def installed_info(core, serial, package):
    output = core.adb(["shell", "dumpsys", "package", core.valid_package(package)], serial)
    code = re.search(r"^\s*versionCode=(\d+)", output, re.M)
    name = re.search(r"^\s*versionName=(.*)$", output, re.M)
    major = re.search(r"\bversionCodeMajor=(\d+)", output)
    return {"versionCode": code.group(1) if code else "", "versionName": name.group(1).strip() if name else "",
            "versionCodeMajor": major.group(1) if major else "0"}


def same_version(local, remote):
    if not local.get("versionCode") or not remote.get("versionCode"):
        return "unknown"
    return "same" if all(str(local.get(key, "0")) == str(remote.get(key, "0")) for key in ("versionCode", "versionCodeMajor")) else "different"


def inventory(core, serial, progress=lambda *a: None):
    require_device(core, serial)
    packages = set(core.adb_packages(serial, all_packages=True))
    games = [game for game in core.registry()["games"] if game["platform"] == "android"]
    result = []
    for index, game in enumerate(games):
        progress("inspect-games", index / max(len(games), 1) * 95)
        local = {}
        error = ""
        try:
            local = apk_info(game["sourcePath"])
        except (OSError, ValueError, KeyError, zipfile.BadZipFile, struct.error, ET.ParseError) as exception:
            error = str(exception)
        original = local.get("package") or game.get("packageName", "")
        variants = []
        for package in (original, original + ".rpsb"):
            if not original or package not in packages:
                continue
            remote = installed_info(core, serial, package)
            variants.append({"package": package, **remote, "versionState": same_version(local, remote), "parallel": package != original})
        result.append({"gameId": game["id"], "name": game["name"], "package": original,
                       "local": local, "installed": variants, "error": error})
    return {"serial": serial, "games": result, "packages": sorted(packages), "checkedAt": core.now()}


def check_game(core, game_id, serial, package=""):
    require_device(core, serial)
    game = core.get_game(game_id)
    local = apk_info(game["sourcePath"])
    package = core.valid_package(package or local["package"])
    allowed = {local["package"], local["package"] + ".rpsb"}
    if package not in allowed:
        raise core.SaveToolError("设备目标与游戏包名不匹配。 / Device package does not match this game.")
    installed = package in core.adb_packages(serial, all_packages=True)
    if not installed:
        raise core.SaveToolError("设备尚未安装此游戏。 / Game is not installed on this device.")
    remote = installed_info(core, serial, package)
    running = bool(core.adb(["shell", "pidof", package], serial, check=False).strip())
    import compatibility
    targets = compatibility.device_targets(core, serial, package)
    slots = core.workbench.list_slots(game_id)
    signatures = []
    for slot in slots:
        target = next((target for target in targets if target["writable"] and target["cleanup"]), None)
        if not target:
            signatures.append({"path": slot["path"], "state": "unverified", "reason": "No writable target"})
            continue
        try:
            compatibility.verify_device_signature(core, Path(slot["path"]), {"private": target["private"], "remote": target["remote"] + "/" + Path(slot["path"]).name}, serial, package)
            signatures.append({"path": slot["path"], "state": "available", "reason": ""})
        except Exception as exception:
            signatures.append({"path": slot["path"], "state": "unavailable", "reason": str(exception)})
    version = same_version(local, remote)
    return {"package": package, "local": local, "remote": remote, "versionState": version,
            "running": running, "targets": targets, "signatures": signatures,
            "canWrite": not running and any(target["writable"] and target["cleanup"] for target in targets) and any(row["state"] == "available" for row in signatures),
            "runtime": "unverified"}


def write_selected(core, game_id, serial, package, target_id, paths, acknowledge_version=False):
    if not paths or len(paths) > 12:
        raise core.SaveToolError("请选择 1–12 个槽位。 / Select 1–12 slots.")
    report = check_game(core, game_id, serial, package)
    if report["running"]:
        raise core.SaveToolError("请先退出设备上的游戏。 / Close the game on the device first.")
    if report["versionState"] != "same" and not acknowledge_version:
        raise core.SaveToolError("版本不同或未知，请确认跨版本风险。 / Acknowledge the different or unknown game version.")
    import compatibility
    compatibility.associate(core, game_id, serial, target_id, paths, package)
    mapping = core.read_json(core.game_work(core.get_game(game_id)) / "device-map.json")
    names = {Path(path).name for path in paths}
    selected = [str(core.game_work(core.get_game(game_id)) / "device-saves" / entry["local"]) for entry in mapping["files"] if entry["name"] in names]
    return core.adb_push_saves(game_id, serial, paths=selected)


def import_device(core, serial, package, progress=lambda *a: None):
    require_device(core, serial)
    package = core.valid_package(package)
    response = core.adb(["shell", "pm", "path", package], serial)
    apks = [line.removeprefix("package:").strip() for line in response.splitlines() if line.startswith("package:")]
    from android_discovery import apk_path
    try:
        valid_path = len(apks) == 1 and bool(apk_path(apks[0]))
    except ValueError:
        valid_path = False
    if not valid_path:
        raise core.SaveToolError("仅支持可读取的单 APK；分包应用请导入完整安装包。 / A readable single APK is required; split APKs are unsupported.")
    folder = core.DATA / "device-apks" / package / uuid.uuid4().hex
    folder.mkdir(parents=True)
    target = folder / "game.apk"
    try:
        progress("read-device-apk", 5)
        core.adb(["pull", apks[0], str(target)], serial, timeout=300)
        progress("verify-device-apk", 20)
        info = apk_info(target)
        if info["package"] != package or info["split"]:
            raise core.SaveToolError("设备 APK 标识校验失败。 / Device APK identity check failed.")
        core.JOB_PROGRESS = lambda stage, value: progress(stage, 20 + value * .78)
        return core.import_game(str(target))
    except BaseException:
        # Keep an APK if import already registered it for diagnostics.
        if not any(game["sourcePath"] == str(target) for game in core.registry()["games"]):
            target.unlink(missing_ok=True)
            folder.rmdir()
        raise


def deploy(core, game_id, serial, paths, mode="parallel", progress=lambda *a: None, job_id=""):
    require_device(core, serial)
    from android_builder import build_apk, install
    receipt = build_apk(core, game_id, paths, mode, progress=lambda stage, value: progress(stage, value * .87))
    # Cancellation is accepted until installation starts. The atomic package-manager
    # install then completes before a cancellation can be reported.
    progress("installing-device", 88)
    receipt = install(core, game_id, receipt["path"], serial)
    from save_transfer import write_receipt
    game = core.get_game(game_id)
    write_receipt(core, game, job_id, {**receipt, "importStatus": "awaiting-main-menu", "runtimeLoad": "unverified"})
    core.write_json(core.game_work(game) / "last-deployment.json", receipt)
    try:
        receipt = install(core, game_id, receipt["path"], serial, launch=True)
    finally:
        core.write_json(core.game_work(core.get_game(game_id)) / "last-deployment.json", receipt)
    return write_receipt(core, core.get_game(game_id), job_id, {**receipt, "importStatus": "awaiting-main-menu", "runtimeLoad": "unverified"})
