"""Compatibility module for imports that use the original schema path."""

import sys

from harness import schemas

sys.modules[__name__] = schemas
