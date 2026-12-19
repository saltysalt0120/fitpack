"""Small desktop helpers that differ per operating system."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def reveal(path: Path) -> None:
    """Show a file selected in Finder (Mac) or File Explorer (Windows)."""
    try:
        if sys.platform == "darwin":
            subprocess.run(["open", "-R", str(path)], check=False, timeout=5)
        elif sys.platform == "win32":
            subprocess.run(["explorer", "/select,", str(path)], check=False, timeout=5)
        else:
            subprocess.run(["xdg-open", str(Path(path).parent)], check=False, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass


def notify(title: str, message: str) -> None:
    """Best-effort system notification (Mac only for now)."""
    if sys.platform != "darwin":
        return
    script = f"display notification {json.dumps(message)} with title {json.dumps(title)}"
    try:
        subprocess.run(["osascript", "-e", script], check=False, timeout=5,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        pass
