"""Work around Tauri NSIS COM argument quoting for apostrophes in product names.

Only the generated build helper is changed. Passing the shortcut through a
register prevents its apostrophe from ending NSIS's single-quoted COM arguments.
"""
from pathlib import Path
import sys
import re

helper = Path(sys.argv[1])
source = helper.read_text("utf-8")
lines, patched = [], 0
for line in source.splitlines():
    variables = [name for name in ("shortcut", "target") if "'(" in line and '"${' + name + '}"' in line]
    if not variables:
        lines.append(line)
        continue
    indent = re.match(r"\s*", line)[0]
    for index, name in enumerate(variables):
        register = f"$R{9-index}"
        lines.extend([indent + f"Push {register}", indent + f'StrCpy {register} "${{{name}}}"'])
        line = line.replace('"${' + name + '}"', f"rR{9-index}")
    lines.append(line)
    lines.extend(indent + f"Pop $R{9-index}" for index in reversed(range(len(variables))))
    patched += 1
if not patched:
    raise SystemExit("Unexpected NSIS helper; refusing to patch an unrelated failure.")
helper.write_text("\n".join(lines) + "\n", "utf-8")
