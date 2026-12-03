# Engineered by uncoalesced
"""Wheel build hook: compile rust/ and ship cordon-hook (and, on Windows, cordon-sampler) in the
wheel's scripts, beside `cordon`.

Not maturin: its `bindings = "bin"` refuses `[project.scripts]` ("Defining scripts and working
with a binary doesn't mix well"), and `cordon` must stay a console script.

The binary does not link Python, so the wheel is tagged py3-none-<platform>. With no cargo (or
CORDON_PURE_WHEEL set) the wheel comes out pure and every hook runs the Python one, as before.
Editable installs skip it: CI test jobs should not compile Rust.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class NativeHookBuild(BuildHookInterface):
    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if self.target_name != "wheel" or version == "editable" or os.environ.get("CORDON_PURE_WHEEL"):
            return
        workspace = Path(self.root) / "rust"
        cargo = shutil.which("cargo")
        if cargo is None or not (workspace / "Cargo.toml").is_file():
            self.app.display_warning("cargo or rust/ missing: building a pure wheel without cordon-hook")
            return
        target_dir = workspace / "target"
        # cwd=rust so rust/.cargo/config.toml applies (static CRT on Windows).
        subprocess.run(
            [cargo, "build", "--release", "--locked", "--target-dir", str(target_dir)],
            cwd=workspace,
            check=True,
        )
        names = ["cordon-hook.exe", "cordon-sampler.exe"] if sys.platform == "win32" else ["cordon-hook"]
        # cordon-sampler only reads Windows process tables so far (gates/L4-rust-sampler.md).
        for name in names:
            build_data["shared_scripts"][str(target_dir / "release" / name)] = name
        build_data["pure_python"] = False
        from packaging.tags import sys_tags

        build_data["tag"] = f"py3-none-{next(iter(sys_tags())).platform}"
