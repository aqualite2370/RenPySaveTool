# Third-party notices

Ren’Py Save Tool includes unrpyc by Yuri K. Schlesner, CensoredUsername, and Jackmcbarn, under the MIT license. The complete upstream license and notices are preserved in `core/third_party/unrpyc/LICENSE`. The pinned upstream source is documented in `core/third_party/unrpyc/UPSTREAM.txt`. The installer and portable package include this license as `unrpyc-LICENSE.txt`.

Source: https://github.com/CensoredUsername/unrpyc

Desktop dependencies include Tauri (MIT OR Apache-2.0), React (MIT), @xyflow/react (MIT), Vite (MIT), Lucide (ISC), Python (PSF), ecdsa (MIT), and PyInstaller (GPL with a bundling exception). React Flow attribution is displayed in the graph.

The runtime catalog points to exact official Ren’Py SDK archives with SHA-256 verification. The application downloads the selected runtime when needed and preserves its license alongside the runtime. SDK releases: https://www.renpy.org/release/ . Ren’Py includes MIT, LGPL and other components. Ren’Py persistent compression and signing compatibility is implemented against the public Ren’Py format (`renpy/persistent.py` and `renpy/savetoken.py`).

Android Debug Bridge is installed separately using Android SDK Platform-Tools. The application searches its own tool directory, the standard Android SDK locations, and `PATH`. Platform-Tools: https://developer.android.com/tools/releases/platform-tools .
