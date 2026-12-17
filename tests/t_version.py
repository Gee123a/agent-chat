"""The version on the website is the newest one in the patch notes."""
import re
from pathlib import Path
root = Path(__file__).resolve().parent.parent
notes = re.search(r"^## (\d+\.\d+\.\d+)", (root / "CHANGELOG.md").read_text(encoding="utf-8"), re.M).group(1)
page = re.search(r"Version (\d+\.\d+\.\d+)", (root / "static" / "index.html").read_text(encoding="utf-8")).group(1)
assert notes == page, f"CHANGELOG.md says {notes}, the website says {page}"
print("1 passed, 0 failed")
