"""Allow ``python -m leadforge`` to behave like the installed console script."""

from __future__ import annotations

from leadforge.cli import app

if __name__ == "__main__":
    app()
