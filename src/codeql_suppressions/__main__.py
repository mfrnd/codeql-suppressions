"""Runs the command without installing the package, as the actions do."""

import sys

from .cli import main

sys.exit(main())
