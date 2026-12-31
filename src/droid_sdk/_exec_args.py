"""Default ``droid exec`` arguments shared by every SDK launch path."""

from __future__ import annotations

# Paired stream-jsonrpc mode. ``ProcessTransport(exec_args=...)`` replaces this
# entirely; the high-level ``Runtime.args`` are appended after it.
DEFAULT_EXEC_ARGS: tuple[str, ...] = (
    "exec",
    "--input-format",
    "stream-jsonrpc",
    "--output-format",
    "stream-jsonrpc",
)

__all__ = ["DEFAULT_EXEC_ARGS"]
