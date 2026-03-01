"""Compatibility shim for python -m leviathan.daemon.leviathan_daemon."""
from __future__ import annotations

from leviathan.daemon.leviathan_daemon import main


if __name__ == "__main__":
    raise SystemExit(main())
