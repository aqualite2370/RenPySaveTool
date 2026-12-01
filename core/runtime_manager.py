"""Pinned official runtime downloads, installed without exposing SDK paths."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import urllib.request
import uuid
import zipfile


def official_download_url(version):
    match = re.fullmatch(r"(8\.\d+\.\d+)\.\d+", version or "")
    return "https://www.renpy.org/release/" + match[1] if match else ""


def open_download(core, game_id):
    from runtime_initialization import engine_version
    url = official_download_url(engine_version(core.get_game(game_id)))
    if not url:
        raise core.SaveToolError("未识别到引擎版本。 / Engine version is unknown.", code="runtime-version-unknown")
    if os.name == "nt":
        os.startfile(url)
    else:
        import webbrowser
        if not webbrowser.open(url):
            raise core.SaveToolError("无法打开浏览器。 / Could not open the browser.")
    return {"url": url}


def catalog(core):
    source = Path(core.storage.APP_DIR) / "tools/runtimes/catalog.json"
    if not source.is_file():
        source = Path(core.__file__).resolve().parent.parent / "tools/runtimes/catalog.json"
    return core.read_json(source, {"versions": {}}).get("versions", {})


def runtime_folder(core, version):
    for base in (Path(core.storage.APP_DIR) / "tools/runtimes", core.DATA / "runtimes"):
        folder = base / version
        if (folder / "manifest.json").is_file():
            return folder
    pointer = core.read_json(core.DATA / "runtimes" / (version + ".json"), {})
    if pointer.get("version") == version:
        parts = PurePosixPath(pointer.get("directory", "")).parts
        if len(parts) == 2 and parts[0].startswith("runtime-") and parts[1] == "runtime":
            folder = core.safe_child(core.DATA / "runtimes", pointer["directory"])
            if (folder / "manifest.json").is_file():
                return folder
    return None


def verify(core, folder, version):
    from runtime_initialization import sdk_version
    manifest = core.read_json(folder / "manifest.json", {})
    if manifest.get("version") != version or sdk_version(folder) != version:
        raise core.SaveToolError("运行时版本校验失败。 / Runtime version mismatch.", code="runtime-invalid")
    for relative, expected in manifest.get("files", {}).items():
        file = core.safe_child(folder, relative)
        if not file.is_file() or core.digest(file) != expected:
            raise core.SaveToolError("运行时文件校验失败。 / Runtime integrity check failed.", code="runtime-invalid")
    if not manifest.get("files") or not (folder / "renpy.exe").is_file():
        raise core.SaveToolError("运行时不完整。 / Incomplete runtime.", code="runtime-invalid")


def included(relative):
    path = PurePosixPath(relative)
    return relative in ("renpy.exe", "renpy.py", "LICENSE.txt") or (
        path.parts and path.parts[0] == "renpy" and "__pycache__" not in path.parts
    ) or relative.startswith(("lib/py3-windows-x86_64/", "lib/python3.9/", "lib/python3.12/", "sdk-fonts/"))


def prepare(core, game_id, progress=lambda *a: None):
    from runtime_initialization import engine_version, sdk_version
    version = engine_version(core.get_game(game_id))
    existing = runtime_folder(core, version)
    if existing:
        progress("runtime-verify", 1)
        verify(core, existing, version)
        return {"version": version, "path": str(existing), "downloaded": False}
    entry = catalog(core).get(version)
    if not entry:
        raise core.SaveToolError("暂不支持此引擎版本：" + (version or "未知") + " / Unsupported engine version.", code="runtime-unsupported")
    url = entry["url"]
    if not url.startswith("https://www.renpy.org/dl/"):
        raise core.SaveToolError("运行时下载来源无效。 / Invalid runtime source.")
    root = core.DATA / "runtimes"
    root.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(root).free < 1024**3:
        raise core.SaveToolError("运行时需要至少 1 GiB 可用空间。 / Runtime preparation needs 1 GiB free.", code="disk-space")
    stage = root / ("runtime-" + uuid.uuid4().hex)
    stage.mkdir()
    archive_path = stage / "download.zip"
    published = False
    try:
        progress("runtime-download", 1)
        request = urllib.request.Request(url, headers={"User-Agent": "RenPySaveTool/0.3.1"})
        with urllib.request.urlopen(request, timeout=25) as response, archive_path.open("xb") as out:
            if not response.url.startswith("https://www.renpy.org/"):
                raise core.SaveToolError("运行时下载重定向来源无效。 / Invalid runtime redirect.")
            length = int(response.headers.get("Content-Length") or 0)
            downloaded = 0
            while block := response.read(1024**2):
                downloaded += len(block)
                if downloaded > 512 * 1024**2:
                    raise core.SaveToolError("运行时下载超过大小限制。 / Runtime download exceeds limit.")
                out.write(block)
                progress("runtime-download", 2 + 55 * downloaded / max(downloaded, length))
        progress("runtime-verify", 60)
        if core.digest(archive_path) != entry["sha256"]:
            raise core.SaveToolError("下载文件校验失败，请重试。 / Download checksum mismatch.", code="runtime-invalid")
        folder = stage / "runtime"
        folder.mkdir()
        files = {}
        with zipfile.ZipFile(archive_path) as archive:
            names = set()
            total = 0
            for item in archive.infolist():
                parts = PurePosixPath(item.filename).parts
                if not parts or parts[0] != entry["prefix"] or ".." in parts or "\\" in item.filename:
                    raise core.SaveToolError("运行时归档路径无效。 / Invalid runtime archive path.")
                relative = "/".join(parts[1:])
                if item.is_dir() or not included(relative):
                    continue
                if relative.casefold() in names or ((item.external_attr >> 16) & 0o170000) == 0o120000:
                    raise core.SaveToolError("运行时包含冲突或链接。 / Runtime contains aliases.")
                names.add(relative.casefold())
                total += item.file_size
                if total > 512 * 1024**2 or len(names) > 30000:
                    raise core.SaveToolError("运行时展开超过大小限制。 / Runtime extraction exceeds limit.")
                target = core.safe_child(folder, relative)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(item) as src, target.open("xb") as dst:
                    shutil.copyfileobj(src, dst, 1024**2)
                files[relative] = core.digest(target)
                progress("runtime-extract", 65 + min(20, len(names) / 300))
        if sdk_version(folder) != version:
            raise core.SaveToolError("下载运行时与游戏完整版本不同。 / Exact runtime version mismatch.")
        core.write_json(folder / "manifest.json", {"version": version, "files": files, "source": url})
        verify(core, folder, version)
        progress("runtime-publish", 99)
        # Publishing one small locator is atomic even when Windows scanners hold
        # handles to DLL/source directories without delete sharing.
        archive_path.unlink()
        core.write_json(root / (version + ".json"), {"version": version, "directory": folder.relative_to(root).as_posix()})
        published = True
        return {"version": version, "path": str(folder), "downloaded": True}
    finally:
        if not published:
            shutil.rmtree(stage, ignore_errors=True)
