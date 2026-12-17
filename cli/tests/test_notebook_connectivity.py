from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from inspire.accounts import storage
from inspire.cli.commands.notebook import connectivity as connectivity_module
from multiprocess_workers import adopt_home, run_workers, worker_context


class _Result:
    def __init__(self, *, returncode: int, output: str, completed: bool = True) -> None:
        self.returncode = returncode
        self.output = output
        self.completed = completed


@pytest.fixture(autouse=True)
def _isolated_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        connectivity_module,
        "CACHE_FILE",
        tmp_path / ".inspire" / "notebook-network.json",
    )


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("PUBLIC www.baidu.com 443 ok\nPUBLIC www.qq.com 443 fail\n", True),
        ("PUBLIC www.baidu.com 443 fail\nPUBLIC www.qq.com 443 fail\n", False),
        # A terminal wraps the answer in cursor and title escapes.
        ("\x1b[?2004l\r\x1b]0;user@host\x07PUBLIC www.baidu.com 443 ok\r\n", True),
        ("\x1b[?2004l\rPUBLIC www.baidu.com 443 fail\r\n", False),
        ("", None),
        ("unrelated output\n", None),
    ],
)
def test_parse_connectivity_probe(output: str, expected: bool | None) -> None:
    assert connectivity_module.parse_connectivity_probe(output) is expected


def test_probe_detects_outbound_connectivity(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict] = []

    def fake_run(**kwargs):  # noqa: ANN202
        calls.append(kwargs)
        return _Result(returncode=0, output="PUBLIC www.baidu.com 443 ok\n")

    monkeypatch.setattr(
        connectivity_module.browser_api_module,
        "run_command_capture_in_notebook",
        fake_run,
    )

    assert connectivity_module.notebook_has_public_internet(notebook_id="nb-1", session=None) is True
    assert calls[0]["command"] == connectivity_module.CONNECTIVITY_PROBE_COMMAND


def test_probe_reports_offline_when_all_endpoints_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        connectivity_module.browser_api_module,
        "run_command_capture_in_notebook",
        lambda **_k: _Result(
            returncode=0,
            output="PUBLIC www.baidu.com 443 fail\nPUBLIC www.qq.com 443 fail\n",
        ),
    )

    assert connectivity_module.notebook_has_public_internet(notebook_id="nb-offline", session=None) is False


@pytest.mark.parametrize(
    "result",
    [
        _Result(returncode=124, output="", completed=False),
        _Result(returncode=0, output="", completed=True),
        None,  # the call itself blew up
    ],
)
def test_probe_returns_none_when_the_machine_does_not_answer(
    monkeypatch: pytest.MonkeyPatch,
    result: _Result | None,
) -> None:
    def fake_run(**_kwargs):  # noqa: ANN202
        if result is None:
            raise RuntimeError("no terminal")
        return result

    monkeypatch.setattr(
        connectivity_module.browser_api_module,
        "run_command_capture_in_notebook",
        fake_run,
    )

    assert connectivity_module.notebook_has_public_internet(notebook_id="nb-stopped", session=None) is None


def test_one_probe_answers_for_the_whole_compute_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A group shares one network policy, so it is the cache key."""
    calls: list[str] = []

    def fake_run(**kwargs):  # noqa: ANN202
        calls.append(str(kwargs["notebook_id"]))
        return _Result(returncode=0, output="PUBLIC www.baidu.com 443 fail\n")

    monkeypatch.setattr(
        connectivity_module.browser_api_module,
        "run_command_capture_in_notebook",
        fake_run,
    )
    probe = connectivity_module.notebook_has_public_internet

    assert probe(notebook_id="nb-1", compute_group="训练区-GPU组-A") is False
    assert probe(notebook_id="nb-2", compute_group="训练区-GPU组-A") is False
    assert probe(notebook_id="nb-3", compute_group="开发区-GPU组-B") is False

    # Only the first notebook in each group reached the machine.
    assert calls == ["nb-1", "nb-3"]


def test_a_notebook_without_a_group_falls_back_to_its_own_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake_run(**kwargs):  # noqa: ANN202
        calls.append(str(kwargs["notebook_id"]))
        return _Result(returncode=0, output="PUBLIC www.baidu.com 443 ok\n")

    monkeypatch.setattr(
        connectivity_module.browser_api_module,
        "run_command_capture_in_notebook",
        fake_run,
    )

    assert connectivity_module.notebook_has_public_internet(notebook_id="nb-1") is True
    assert connectivity_module.notebook_has_public_internet(notebook_id="nb-1") is True
    assert connectivity_module.notebook_has_public_internet(notebook_id="nb-2") is True

    assert calls == ["nb-1", "nb-2"]


def test_an_offline_result_is_cached_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """`offline` is an answer; re-probing it on every command is the whole cost."""
    calls: list[str] = []

    def fake_run(**kwargs):  # noqa: ANN202
        calls.append(str(kwargs["notebook_id"]))
        return _Result(returncode=0, output="PUBLIC www.baidu.com 443 fail\n")

    monkeypatch.setattr(
        connectivity_module.browser_api_module,
        "run_command_capture_in_notebook",
        fake_run,
    )

    assert connectivity_module.notebook_has_public_internet(notebook_id="nb-offline", session=None) is False
    assert connectivity_module.notebook_has_public_internet(notebook_id="nb-offline", session=None) is False

    assert calls == ["nb-offline"]


def test_an_unread_probe_is_not_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = [
        _Result(returncode=124, output="", completed=False),
        _Result(returncode=0, output="PUBLIC www.baidu.com 443 fail\n"),
    ]
    monkeypatch.setattr(
        connectivity_module.browser_api_module,
        "run_command_capture_in_notebook",
        lambda **_k: answers.pop(0),
    )

    assert connectivity_module.notebook_has_public_internet(notebook_id="nb-1", session=None) is None
    assert connectivity_module.notebook_has_public_internet(notebook_id="nb-1", session=None) is False


def test_expired_entries_are_reprobed_and_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    stale = time.time() - connectivity_module.CACHE_TTL_SECONDS - 1
    connectivity_module.CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    connectivity_module.CACHE_FILE.write_text(
        json.dumps(
            {
                "nb-1": {"public_internet": False, "observed_at": stale},
                "nb-gone": {"public_internet": True, "observed_at": stale},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        connectivity_module.browser_api_module,
        "run_command_capture_in_notebook",
        lambda **_k: _Result(returncode=0, output="PUBLIC www.baidu.com 443 ok\n"),
    )

    assert connectivity_module.notebook_has_public_internet(notebook_id="nb-1", session=None) is True

    cached = json.loads(connectivity_module.CACHE_FILE.read_text(encoding="utf-8"))
    assert len(cached) == 1
    assert next(iter(cached.values()))["public_internet"] is True
    assert "nb-gone" not in cached


def test_an_unreadable_cache_file_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    connectivity_module.CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    connectivity_module.CACHE_FILE.write_text("{ not json", encoding="utf-8")
    monkeypatch.setattr(
        connectivity_module.browser_api_module,
        "run_command_capture_in_notebook",
        lambda **_k: _Result(returncode=0, output="PUBLIC www.baidu.com 443 fail\n"),
    )

    assert connectivity_module.notebook_has_public_internet(notebook_id="nb-1", session=None) is False


def test_cache_status_and_clear_report_what_is_stored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        connectivity_module.browser_api_module,
        "run_command_capture_in_notebook",
        lambda **_k: _Result(returncode=0, output="PUBLIC www.baidu.com 443 fail\n"),
    )
    assert connectivity_module.connectivity_cache_status() == (0, 0.0)

    connectivity_module.notebook_has_public_internet(notebook_id="nb-1", compute_group="训练区")
    connectivity_module.notebook_has_public_internet(notebook_id="nb-2", compute_group="开发区")

    count, observed_at = connectivity_module.connectivity_cache_status()
    assert count == 2
    assert observed_at > 0

    assert connectivity_module.clear_connectivity_cache() == 2
    assert connectivity_module.connectivity_cache_status() == (0, 0.0)
    assert connectivity_module.clear_connectivity_cache() == 0


def test_connectivity_cache_is_scoped_by_account_and_platform(monkeypatch):
    calls = []

    def probe(**kwargs):
        calls.append((kwargs["session"].account, kwargs["session"].base_url))
        return False if kwargs["session"].account == "alice" else True

    monkeypatch.setattr(connectivity_module, "_probe_connectivity", probe)
    alice = SimpleNamespace(account="alice", base_url="https://platform.example")
    bob = SimpleNamespace(account="bob", base_url="https://platform.example")
    staging = SimpleNamespace(account="bob", base_url="https://staging.example")
    read = connectivity_module.notebook_has_public_internet
    assert read(notebook_id="nb-1", compute_group="same-group", session=alice) is False
    assert read(notebook_id="nb-1", compute_group="same-group", session=bob) is True
    assert read(notebook_id="nb-1", compute_group="same-group", session=staging) is True
    assert len(calls) == 3
    with storage.account_scope("alice"):
        assert connectivity_module.connectivity_cache_status()[0] == 1
        assert connectivity_module.clear_connectivity_cache() == 1
    with storage.account_scope("bob"):
        assert connectivity_module.connectivity_cache_status()[0] == 2
    assert read(notebook_id="nb-1", compute_group="same-group", session=bob) is True
    assert len(calls) == 3


def test_unscoped_connectivity_cache_does_not_choose_a_named_accounts_transport(monkeypatch):
    path = connectivity_module.CACHE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    legacy = {"public_internet": False, "observed_at": time.time()}
    path.write_text(json.dumps({"same-group": legacy}))
    monkeypatch.setattr(connectivity_module, "_probe_connectivity", lambda **_k: True)
    assert connectivity_module.notebook_has_public_internet(
        notebook_id="nb-1", compute_group="same-group",
        session=SimpleNamespace(account="bob", base_url="https://platform.example"),
    ) is True
    # Existing entries remain until their normal expiry; they are not assigned
    # to another account merely because that account ran the next command.
    assert json.loads(path.read_text())["same-group"] == legacy


def _write_connectivity(index, home, barrier):
    adopt_home(home)
    connectivity_module.CACHE_FILE = Path(home) / "notebook-network.json"
    barrier.wait(timeout=15)
    connectivity_module._remember_connectivity(f"group-{index}", False, account=f"account-{index}")


def test_concurrent_accounts_preserve_all_connectivity_cache_entries(tmp_path):
    context = worker_context()
    count = 8
    barrier = context.Barrier(count)
    codes = run_workers(
        context, _write_connectivity, count=count,
        args_for=lambda index: (index, str(tmp_path), barrier),
    )
    assert codes == [0] * count
    entries = json.loads((tmp_path / "notebook-network.json").read_text())
    assert set(entries) == {f"group-{index}" for index in range(count)}
