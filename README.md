<p align="center"><img src="docs/images/logo.png" width="88" height="88" alt=""></p>
<h1 align="center">Ren’Py 存档工具</h1>
<p align="center">打多分支时不想复刷剧情，才做了这个工具 TvT</p>

![Ren’Py 存档工具 0.3.2 安装版的游戏资料库](docs/images/installed-library.jpg)

兼容性问题、功能建议，或者只是想聊天，都欢迎加入 QQ 群 **135397938**。

<img src="public/agentvn-qq-qrcode.jpg" width="168" alt="扫码加入 QQ 群">

[下载与使用教程](https://agentvn.space/RenPySaveTool/) · [GitHub Releases](https://github.com/aqualite2370/RenPySaveTool/releases/latest)

## 功能

- **自定义读档位置**。一键设置读档点，可选剧情节点或对白。生成并回写存档后，从游戏的对应槽位接着玩。
- **修改存档数值**。编辑能识别的角色属性、状态、好感度、道具数量等存档变量。
- **一键解锁画廊 / CG**。为受支持的游戏生成全画廊解锁记录，可同时解锁已识别的回想。
- **导入与同步**。Windows 可直接回写，安卓可通过 USB / ADB 回写，支持官方 Ren’Py Sync 的游戏也可使用同步码。

![画廊解锁界面](docs/images/gallery.webp)

| 本地文件 | Ren’Py Sync | ADB |
| :---: | :---: | :---: |
| ![本地文件传输面板](docs/images/transfer-local.webp) | ![同步码面板](docs/images/transfer-sync.webp) | ![ADB 传输面板](docs/images/transfer-adb.webp) |

剧情位置仍依赖游戏脚本的前置状态。覆盖原槽位前请退出游戏并确认备份。ADB 需要安装 [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools)，并将 `platform-tools` 加入 `PATH`。创建起始存档时可按提示下载匹配的 Ren’Py 运行时。

## 从源码运行

Windows x64、Node.js 22+、Python 3.11+。桌面构建另需 Rust MSVC 工具链、Visual Studio C++ Build Tools 和 WebView2。

```powershell
npm ci
python -m pip install -r core/requirements.txt
npm run dev
```

访问 `http://127.0.0.1:1428/` 打开开发预览。运行 `npm run package` 构建 Windows 安装包，产物在 `output/release/`。

## 第三方许可

脚本解析使用 unrpyc（MIT）。第三方组件和原始许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
