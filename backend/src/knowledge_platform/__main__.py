"""`python -m knowledge_platform` delegates to the CLI."""

from __future__ import annotations

import sys

from knowledge_platform.cli import main

if __name__ == "__main__":
    sys.exit(main())
