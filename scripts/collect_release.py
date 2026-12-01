"""Collect built Windows binaries and verify the portable archive."""
import hashlib
import json
import shutil
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
version = json.loads((root / "package.json").read_text("utf-8"))["version"]
release = root / "output" / "release"
release.mkdir(parents=True, exist_ok=True)
sources = {
    "RenPySaveTool.exe": root / "src-tauri/target/release/renpy-save-tool.exe",
    "renpy-save-core.exe": root / "src-tauri/binaries/renpy-save-core.exe",
    "使用说明.md": root / "README.md",
    "THIRD_PARTY_NOTICES.md": root / "THIRD_PARTY_NOTICES.md",
    "CHANGELOG.md": root / "CHANGELOG.md",
    "unrpyc-LICENSE.txt": root / "core/third_party/unrpyc/LICENSE",
}
sources["tools/runtimes/catalog.json"] = root / "tools/runtimes/catalog.json"
for name, source in sources.items():
    if not source.is_file() or not source.stat().st_size and not name.startswith("tools/runtimes/"):
        raise SystemExit(f"Missing release input: {source}")
    destination = release / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Documentation and checksums can be refreshed while the unchanged desktop
    # executable is open, without replacing a running Windows image.
    if not destination.is_file() or hashlib.sha256(source.read_bytes()).digest() != hashlib.sha256(destination.read_bytes()).digest():
        shutil.copy2(source, destination)

setup = f"RenPySaveTool_{version}_x64-setup.exe"
installer = root / "src-tauri/target/release/bundle/nsis" / f"Ren'Py 存档工具_{version}_x64-setup.exe"
if not installer.is_file() or not installer.stat().st_size:
    raise SystemExit(f"Missing installer: {installer}")
shutil.copy2(installer, release / setup)
for name in ("RenPySaveTool.exe", "renpy-save-core.exe", setup):
    with (release / name).open("rb") as file:
        if file.read(2) != b"MZ":
            raise SystemExit(f"Invalid Windows executable: {name}")

portable = f"RenPySaveTool_{version}_portable.zip"
with zipfile.ZipFile(release / portable, "w", zipfile.ZIP_DEFLATED) as archive:
    for name in sources:
        archive.write(release / name, name)
with zipfile.ZipFile(release / portable) as archive:
    if set(archive.namelist()) != set(sources) or archive.testzip():
        raise SystemExit("Portable archive verification failed")
    for name in sources:
        if archive.read(name) != (release / name).read_bytes():
            raise SystemExit(f"Portable archive differs: {name}")

names = [*sources, setup, portable]
checksums = [
    f"{hashlib.sha256((release / name).read_bytes()).hexdigest()}  {name}"
    for name in names
]
(release / "SHA256SUMS.txt").write_text("\n".join(checksums) + "\n", "utf-8")
print(f"Verified Windows releases: {release}")
