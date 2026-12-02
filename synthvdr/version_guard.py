"""Runtime plugin-vs-package version parity guard.

synth-vdr ships in two halves that must stay on the same version: the Claude
Code plugin (`.claude-plugin/plugin.json` + skills/agents) and the `synthvdr`
Python package. When a skill runs against an older or newer installed package,
it used to fail partway through a build on a missing subcommand or import.

`check_plugin_version()` checks every authoritative version source available
at runtime:
  1. An explicit `expected_version` (or `SYNTHVDR_EXPECTED_VERSION` env var).
  2. The plugin manifest under `plugin_root` (or `CLAUDE_PLUGIN_ROOT`, which
     Claude Code sets when invoking plugin skills/hooks).
  3. In an editable checkout, the sibling `.claude-plugin/plugin.json` beside
     `synthvdr/`.

Raises `VersionMismatchError` with both versions and the exact upgrade command
when any present source disagrees with `synthvdr.__version__`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from . import __version__


class VersionMismatchError(Exception):
    """Installed `synthvdr` Python package and Claude Code plugin versions differ."""


def _read_manifest_version(manifest: Path) -> Optional[str]:
    if not manifest.is_file():
        return None
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    version = data.get("version") if isinstance(data, dict) else None
    return str(version) if version else None


def check_plugin_version(
    *,
    expected_version: Optional[str] = None,
    plugin_root: Optional[Path] = None,
) -> str:
    """Verify `synthvdr.__version__` matches the active plugin version.

    Returns the verified version string on success; raises
    `VersionMismatchError` on mismatch.
    """
    pkg = __version__

    expected = expected_version or os.environ.get("SYNTHVDR_EXPECTED_VERSION", "").strip()
    if expected and expected != pkg:
        raise VersionMismatchError(
            f"synthvdr package is {pkg}, but expected {expected} "
            f"(SYNTHVDR_EXPECTED_VERSION) — align both halves: "
            f'pip install "git+https://github.com/gblegal/gb_synth_vdr@synth-vdr--v{expected}"'
        )

    roots = []
    if plugin_root is not None:
        roots.append(("plugin manifest", Path(plugin_root)))
    else:
        env_root = os.environ.get("CLAUDE_PLUGIN_ROOT", "").strip()
        if env_root:
            roots.append(("CLAUDE_PLUGIN_ROOT", Path(env_root)))
        checkout_root = Path(__file__).resolve().parent.parent
        if (checkout_root / ".claude-plugin" / "plugin.json").is_file():
            roots.append(("checkout plugin.json", checkout_root))

    for source, root in roots:
        manifest = root / ".claude-plugin" / "plugin.json"
        plugin_version = _read_manifest_version(manifest)
        if plugin_version and plugin_version != pkg:
            raise VersionMismatchError(
                f"version mismatch: synthvdr Python package is {pkg}, but "
                f"{source} ({manifest}) declares {plugin_version} — "
                f"update the package to match: "
                f'pip install "git+https://github.com/gblegal/gb_synth_vdr@synth-vdr--v{plugin_version}" '
                "or run `claude plugin update synth-vdr@synth-vdr`"
            )

    return pkg
