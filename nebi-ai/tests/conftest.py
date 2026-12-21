"""nebi-ai's tests leave the developer's cache folder alone, whatever the developer has set.

`nebi_cli.settings.CACHE_DIR` is read from `NEBI_CACHE_DIR` once, when that module is first imported, and a `look` that is given
no path saves its picture in `CACHE_DIR / "snapshots"`, where `nebi look` keeps the real robot's. Several nebi_cli modules bind
`CACHE_DIR` by value when they are imported (`from nebi_cli.errors import CACHE_DIR`), so patching it later would not reach them.
So the variable points to a folder of the run's own before any test module is collected (a `tmp_path` exists too late for that),
and the folder is removed when the run ends.
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile

os.environ["NEBI_CACHE_DIR"] = tempfile.mkdtemp(prefix="nebi-ai-tests-")
atexit.register(shutil.rmtree, os.environ["NEBI_CACHE_DIR"], ignore_errors=True)
