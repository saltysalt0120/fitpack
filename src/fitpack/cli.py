"""Command line: `fitpack run PATH` and `fitpack watch INBOX`."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from . import __version__, pipeline


def _report(batch) -> None:
    print(f"Done: {batch.source_name}")
    print(f"  ready to read: {len(batch.readable)}   could not read: {len(batch.unreadable)}")
    for p in batch.bundles:
        print(f"  give the AI: {p}")
    print(f"  details: {batch.folder / 'INVENTORY.md'}")


def _notify(title: str, message: str) -> None:
    if sys.platform != "darwin":
        return
    script = f'display notification {json.dumps(message)} with title {json.dumps(title)}'
    try:
        subprocess.run(["osascript", "-e", script], check=False, timeout=5,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _reveal(path: Path) -> None:
    """Show the result in Finder, so the user sees right away that it is done."""
    if sys.platform != "darwin":
        return
    try:
        subprocess.run(["open", "-R", str(path)], check=False, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass


def cmd_run(args) -> int:
    source = Path(args.path).expanduser()
    if not source.exists():
        print(f"Not found: {source}", file=sys.stderr)
        return 2
    batch = pipeline.process(source, Path(args.out).expanduser(), keep_metadata=args.keep_metadata)
    _report(batch)
    return 0


def _stable(path: Path, wait: float) -> bool:
    """True when a file or folder has stopped changing (still being copied or downloaded otherwise)."""
    def snapshot():
        if path.is_file():
            st = path.stat()
            return (st.st_size, st.st_mtime)
        return tuple(sorted((str(p), p.stat().st_size) for p in path.rglob("*") if p.is_file()))
    try:
        first = snapshot()
        time.sleep(wait)
        return snapshot() == first
    except FileNotFoundError:
        return False


def cmd_watch(args) -> int:
    inbox = Path(args.inbox).expanduser()
    out = Path(args.out).expanduser() if args.out else inbox.parent / "fitpack-out"
    inbox.mkdir(parents=True, exist_ok=True)
    state_file = out / ".fitpack-processed.json"
    out.mkdir(parents=True, exist_ok=True)
    try:
        done = set(json.loads(state_file.read_text(encoding="utf-8")))
    except (FileNotFoundError, ValueError):
        done = set()

    print(f"Watching {inbox}\nResults go to {out}\nPress Ctrl+C to stop.")
    try:
        while True:
            for item in sorted(inbox.iterdir()):
                if item.name.startswith(".") or item.name in ("Thumbs.db", "desktop.ini"):
                    continue
                key = f"{item.name}|{item.stat().st_mtime_ns}"
                if key in done or not _stable(item, args.settle):
                    continue
                try:
                    batch = pipeline.process(item, out, keep_metadata=args.keep_metadata)
                    _report(batch)
                    _notify("FitPack 完成", f"{item.name}：{len(batch.readable)} 個可讀，{len(batch.unreadable)} 個讀不了")
                    if not args.no_open:
                        _reveal(batch.bundles[0] if batch.bundles else batch.folder / "INVENTORY.md")
                except Exception as exc:  # keep watching even if one batch fails
                    print(f"Failed: {item.name} ({type(exc).__name__}: {exc})", file=sys.stderr)
                done.add(key)
                state_file.write_text(json.dumps(sorted(done), ensure_ascii=False), encoding="utf-8")
            if args.once:
                return 0
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="fitpack",
        description="Turn any pile of files into something every AI can read. Runs fully on this computer.")
    parser.add_argument("--version", action="version", version=f"fitpack {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="process one file, archive or folder now")
    run.add_argument("path")
    run.add_argument("--out", default="fitpack-out", help="output folder (default: ./fitpack-out)")
    run.add_argument("--keep-metadata", action="store_true", help="keep photo metadata such as GPS location")
    run.set_defaults(func=cmd_run)

    watch = sub.add_parser("watch", help="process anything dropped into an inbox folder")
    watch.add_argument("inbox")
    watch.add_argument("--out", help="output folder (default: fitpack-out next to the inbox)")
    watch.add_argument("--keep-metadata", action="store_true")
    watch.add_argument("--interval", type=float, default=3.0, help="seconds between checks")
    watch.add_argument("--settle", type=float, default=2.0, help="seconds a new item must stay unchanged")
    watch.add_argument("--once", action="store_true", help="check once and exit (for testing or scheduled use)")
    watch.add_argument("--no-open", action="store_true", help="do not open the result in Finder when done")
    watch.set_defaults(func=cmd_watch)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
