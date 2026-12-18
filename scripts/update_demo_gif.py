"""Publish a new README demo GIF under a name no browser has cached.

The file name contains a hash of the content, so a new recording always gets
a new URL. Replaces the old GIF in docs/ and updates the README link.

    uv run scripts/update_demo_gif.py path/to/recording.gif
"""

import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"

if len(sys.argv) != 2:
    sys.exit(__doc__)

content = Path(sys.argv[1]).read_bytes()
name = f"demo-{hashlib.sha256(content).hexdigest()[:8]}.gif"
readme, count = re.subn(r"docs/demo[\w-]*\.gif", f"docs/{name}", README.read_text(encoding="utf-8"))
if not count:
    sys.exit("No docs/demo*.gif link found in README.md")

for old in (ROOT / "docs").glob("demo*.gif"):
    old.unlink()
(ROOT / "docs" / name).write_bytes(content)
README.write_text(readme, encoding="utf-8")
print(f"README now shows docs/{name}")
