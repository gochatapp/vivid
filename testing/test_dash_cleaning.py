#!/usr/bin/env python3
"""Test that --- cleaning works in all save paths."""
import tempfile
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from system.web_server import _install_role_from_store, _install_persona_from_store
from system.handlers import _install_role_from_gist
import asyncio