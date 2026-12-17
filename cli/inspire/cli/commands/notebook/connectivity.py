"""Whether a notebook's compute group has public outbound internet access.

SSH/rtunnel is unavailable on restricted (offline) machines, so every command
that has to pick between SSH and JupyterTerminal first needs to know whether
the machine can reach public outbound endpoints. A compute group's name is a
label someone typed: it can be renamed, abbreviated, or disagree with the
network policy behind it. Probe the machine directly over JupyterTerminal, the
one channel every running notebook has regardless of network policy.

Opening a remote terminal costs a few seconds and the answer is needed before
almost every notebook command, so it is remembered on disk, keyed by account,
platform, and compute group: a group is one pool of machines sharing a network
policy, so its first probe answers for every notebook that lands there
afterwards. Entries expire only to keep the file from growing without bound. A
notebook whose group the platform did not report falls back to its own id as
the key.
"""

from __future__ import annotations

import json
import logging
import re
import shlex
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from inspire.accounts import current_account
from inspire.accounts.cache_lock import exclusive_cache_lock
from inspire.cli.utils.notebook_cli import get_base_url
from inspire.platform.web import browser_api as browser_api_module

if TYPE_CHECKING:
    from inspire.platform.web.session import WebSession

logger = logging.getLogger(__name__)

PUBLIC_PROBE_ENDPOINTS: tuple[tuple[str, int], ...] = (
    ("www.baidu.com", 443),
    ("www.qq.com", 443),
    ("www.163.com", 443),
    ("mirrors.tuna.tsinghua.edu.cn", 443),
)

PROBE_TIMEOUT_SECONDS = 60

CACHE_FILE = Path.home() / ".inspire" / "notebook-network.json"
CACHE_TTL_SECONDS = 30 * 24 * 3600

# A terminal writes cursor and title escapes around the command output; neither
# is part of a probe result line.
_TERMINAL_ESCAPE_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
)


def build_connectivity_probe_command(
    *,
    endpoints: tuple[tuple[str, int], ...] = PUBLIC_PROBE_ENDPOINTS,
    connect_timeout_seconds: int = 3,
) -> str:
    """Build a short bash script that tests public TCP egress in parallel."""
    timeout_s = max(1, int(connect_timeout_seconds))
    lines = [
        "probe_one() {",
        '  host="$1"; port="$2"',
        f'  if timeout {timeout_s} bash -c "</dev/tcp/${{host}}/${{port}}" >/dev/null 2>&1; then',
        '    echo "PUBLIC $host $port ok"',
        "  else",
        '    echo "PUBLIC $host $port fail"',
        "  fi",
        "}",
    ]
    for host, port in endpoints:
        lines.append(f"probe_one {shlex.quote(host)} {int(port)} &")
    lines.append("wait")
    return "\n".join(lines)


CONNECTIVITY_PROBE_COMMAND = build_connectivity_probe_command()


def parse_connectivity_probe(output: str) -> bool | None:
    """Parse ``PUBLIC <host> <port> ok|fail`` lines into a connectivity boolean.

    Returns ``True`` if at least one public endpoint connected, ``False`` if
    every reported endpoint failed, or ``None`` if no recognized probe output
    was observed.
    """
    saw_result = False
    for raw_line in _TERMINAL_ESCAPE_RE.sub("", output).splitlines():
        parts = raw_line.strip().split()
        if len(parts) != 4:
            continue
        group, _host, port_raw, status = parts
        if group != "PUBLIC" or not port_raw.isdigit():
            continue
        if status == "ok":
            return True
        if status == "fail":
            saw_result = True
    return False if saw_result else None


def notebook_has_public_internet(
    *,
    notebook_id: str,
    compute_group: str = "",
    session: Optional["WebSession"] = None,
    timeout: int = PROBE_TIMEOUT_SECONDS,
) -> bool | None:
    """Return whether the notebook's compute group has public outbound access.

    ``None`` means the machine could not be probed — a stopped notebook, or a
    Jupyter server that did not answer — which is distinct from being offline,
    so callers decide for themselves what an unread answer implies.
    """
    handle = str(notebook_id or "").strip()
    if not handle:
        return None
    account = getattr(session, "account", None) or current_account()
    base_url = str(getattr(session, "base_url", None) or get_base_url(account=account)).rstrip("/")
    group = str(compute_group or "").strip()
    key = json.dumps([account, base_url, "group" if group else "notebook", group or handle])

    cached = _cached_connectivity(key)
    if cached is not None:
        return cached

    reachable = _probe_connectivity(notebook_id=handle, session=session, timeout=timeout)
    if reachable is not None:
        _remember_connectivity(key, reachable, account=account)
    return reachable


def _probe_connectivity(
    *,
    notebook_id: str,
    session: Optional["WebSession"],
    timeout: int,
) -> bool | None:
    try:
        result = browser_api_module.run_command_capture_in_notebook(
            notebook_id=notebook_id,
            command=CONNECTIVITY_PROBE_COMMAND,
            session=session,
            timeout=timeout,
        )
    except Exception:  # noqa: BLE001 - an unreachable probe is an answer of its own
        logger.debug("Notebook connectivity probe failed", exc_info=True)
        return None

    if not result.completed:
        logger.debug("Notebook connectivity probe produced no terminal output")
        return None
    return parse_connectivity_probe(result.output)


def _fresh(entry: dict[str, Any], *, now: float) -> bool:
    observed_at = entry.get("observed_at")
    if not isinstance(observed_at, (int, float)):
        return False
    return now - float(observed_at) < CACHE_TTL_SECONDS


def _read_cache() -> dict[str, Any]:
    try:
        with CACHE_FILE.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _cached_connectivity(key: str) -> bool | None:
    entry = _read_cache().get(key)
    if not isinstance(entry, dict) or not _fresh(entry, now=time.time()):
        return None
    reachable = entry.get("public_internet")
    return reachable if isinstance(reachable, bool) else None


def _write_cache(cache: dict[str, Any]) -> None:
    temporary = CACHE_FILE.with_suffix(".json.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(cache, handle, indent=2, sort_keys=True)
    temporary.replace(CACHE_FILE)


def _remember_connectivity(key: str, public_internet: bool, *, account: str | None) -> None:
    try:
        with exclusive_cache_lock(CACHE_FILE):
            now = time.time()
            cache = {
                cached_key: entry
                for cached_key, entry in _read_cache().items()
                if isinstance(entry, dict) and _fresh(entry, now=now)
            }
            cache[key] = {
                "public_internet": public_internet,
                "observed_at": now,
                "account": account,
            }
            _write_cache(cache)
    except OSError:
        logger.debug("Notebook connectivity cache write failed", exc_info=True)


def connectivity_cache_status() -> tuple[int, float]:
    """Return ``(entry count, newest observation)`` for ``inspire cache status``."""
    account = current_account()
    entries = [
        entry for entry in _read_cache().values()
        if isinstance(entry, dict) and entry.get("account") == account
    ]
    observations = [
        float(observed_at)
        for entry in entries
        if isinstance((observed_at := entry.get("observed_at")), (int, float))
    ]
    return len(entries), max(observations, default=0.0)


def clear_connectivity_cache() -> int:
    """Drop only the selected account's cached connectivity probes."""
    account = current_account()
    try:
        with exclusive_cache_lock(CACHE_FILE):
            cache = _read_cache()
            kept = {
                key: entry for key, entry in cache.items()
                if not isinstance(entry, dict) or entry.get("account") != account
            }
            count = len(cache) - len(kept)
            if count:
                if kept:
                    _write_cache(kept)
                else:
                    CACHE_FILE.unlink(missing_ok=True)
    except OSError:
        logger.debug("Notebook connectivity cache removal failed", exc_info=True)
        return 0
    return count
