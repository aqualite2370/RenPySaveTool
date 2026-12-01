"""Read installed APK directory metadata without accessing private app data."""
import re
import struct

from android_devices import require_device

MAX_DIRECTORY = 8 * 1024**2
MAX_ENTRIES = 100000
APK_PATH = re.compile(r"/[A-Za-z0-9_./=+@~-]+\.apk")


def apk_path(value):
    if not APK_PATH.fullmatch(value) or ".." in value.split("/"):
        raise ValueError("Unsupported APK path / APK 路径不受支持")
    return value


def zip_names(size, read):
    """Read only EOCD and central directory, never game resource payloads."""
    if size < 22:
        raise ValueError("Invalid APK ZIP / APK ZIP 无效")
    start = max(0, size - 65557)
    tail = read(start, size - start)
    position = len(tail)
    while True:
        position = tail.rfind(b"PK\x05\x06", 0, position)
        if position < 0:
            raise ValueError("APK directory unavailable / 无法读取 APK 目录")
        if position + 22 <= len(tail):
            fields = struct.unpack_from("<4s4H2IH", tail, position)
            if position + 22 + fields[-1] == len(tail):
                break
    _, disk, directory_disk, disk_count, count, length, offset, _ = fields
    if disk or directory_disk or disk_count != count or count == 65535 or offset == 0xffffffff or length == 0xffffffff:
        raise ValueError("ZIP64 or multi-volume APK unsupported / 暂不支持 ZIP64 或多卷 APK")
    if count > MAX_ENTRIES or length > MAX_DIRECTORY or offset + length != start + position:
        raise ValueError("APK directory exceeds limits or is invalid / APK 目录超限或无效")
    data = read(offset, length)
    names, cursor = [], 0
    for _ in range(count):
        if cursor + 46 > len(data) or data[cursor:cursor + 4] != b"PK\x01\x02":
            raise ValueError("Invalid APK directory entry / APK 目录项无效")
        flags = struct.unpack_from("<H", data, cursor + 8)[0]
        name_size, extra_size, comment_size, disk_start = struct.unpack_from("<4H", data, cursor + 28)
        end = cursor + 46 + name_size + extra_size + comment_size
        if end > len(data) or disk_start:
            raise ValueError("Truncated APK directory / APK 目录不完整")
        names.append(data[cursor + 46:cursor + 46 + name_size].decode("utf-8" if flags & 0x800 else "cp437"))
        cursor = end
    if cursor != len(data):
        raise ValueError("Unexpected APK directory data / APK 目录包含异常数据")
    return names


def remote_names(core, serial, path, progress):
    path = apk_path(path)
    size = int(core.adb(["shell", "stat", "-c", "%s", path], serial, timeout=15))
    if size < 22:
        raise ValueError("Empty or unreadable APK / APK 为空或不可读")
    def read(offset, length):
        progress()
        if not length:
            return b""
        block = 4096
        skip, remainder = divmod(offset, block)
        count = (remainder + length + block - 1) // block
        raw = core.adb(["exec-out", "dd", "if=" + path, "bs=4096",
                        "skip=" + str(skip), "count=" + str(count)], serial, timeout=30, binary=True)
        result = raw[remainder:remainder + length]
        if len(result) != length:
            raise ValueError("Incomplete APK read / APK 读取不完整")
        return result
    return zip_names(size, read)


def features(names):
    native = sorted({name for name in names if re.fullmatch(r"lib/[^/]+/librenpython\.so", name)})
    common = sorted({name for name in names if re.match(r"assets/(?:x-)?renpy/(?:x-)?common/", name) and name.endswith((".rpy", ".rpyc", ".rpym", ".rpymc"))})
    scripts = sorted({name for name in names if re.match(r"assets/(?:x-)?game/", name) and name.endswith((".rpy", ".rpyc", ".rpa"))})
    evidence = [items[0] for items in (native, common, scripts) if items]
    state = "confirmed" if (native and (common or scripts)) or (common and scripts) else "probable" if native or common else "no-features"
    return {"state": state, "evidence": evidence}


def scan(core, serial, progress=lambda *a: None):
    require_device(core, serial)
    output = core.adb(["shell", "pm", "list", "packages", "-3"], serial)
    packages = sorted({core.valid_package(line[8:].strip()) for line in output.splitlines() if line.startswith("package:")})
    rows = []
    for index, package in enumerate(packages):
        value = index / max(len(packages), 1) * 99
        tick = lambda: progress("scan-installed-apps", value)
        tick()
        row = {"package": package, "state": "unknown", "evidence": [], "split": False, "importable": False, "reason": ""}
        try:
            output = core.adb(["shell", "pm", "path", package], serial, timeout=15)
            paths = [apk_path(line[8:].strip()) for line in output.splitlines() if line.startswith("package:")]
            row["split"] = len(paths) > 1
            if not paths or len(paths) > 16:
                raise ValueError("APK paths unavailable or too many splits / APK 路径不可用或分包过多")
            names = []
            # Split resource packs may contain the only engine evidence. Read all
            # supported parts; a partial scan must not claim no engine features.
            for path in paths:
                names.extend(remote_names(core, serial, path, tick))
            row.update(features(names))
            row["importable"] = not row["split"] and row["state"] in ("confirmed", "probable")
            if row["split"]:
                row["reason"] = "Split APK: import a complete package / 分包应用：请导入完整安装包"
        except InterruptedError:
            raise
        except (core.SaveToolError, OSError, ValueError, UnicodeError, struct.error) as error:
            row["reason"] = str(error)
        rows.append(row)
    progress("scan-installed-apps", 100)
    return {"serial": serial, "apps": rows, "checkedAt": core.now(), "scope": "user-apps"}
