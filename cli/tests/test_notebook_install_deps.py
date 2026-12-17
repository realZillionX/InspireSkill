from __future__ import annotations

from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from inspire.bridge.tunnel import BridgeProfile, TunnelConfig
from inspire.cli.commands.notebook import install_deps as install_deps_module
from inspire.cli.commands.notebook.transport import NotebookTransportPolicy
from inspire.cli.main import main as cli_main
from inspire.cli.commands.notebook.install_deps import (
    DEFAULT_RAY_VERSION,
    SUPPORTED_DISTROS,
    install_deps_cmd,
)


@pytest.fixture(autouse=True)
def _allow_install_deps_transport_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        install_deps_module,
        "preflight_notebook_transport_policy",
        lambda *_args, **_kwargs: NotebookTransportPolicy(
            notebook="cpu-box",
            notebook_id="nb-public",
            public_internet=True,
        ),
        raising=False,
    )


def _patch_tunnel(monkeypatch: pytest.MonkeyPatch, *, alias: str = "cpu-box") -> list[dict]:
    bridge = BridgeProfile(name=alias, proxy_url="https://proxy.example/")
    config = TunnelConfig(bridges={alias: bridge}, default_bridge=alias)

    monkeypatch.setattr(install_deps_module, "load_tunnel_config", lambda: config)

    calls: list[dict] = []

    def _fake_run(*, command, bridge_name, timeout, **kwargs):  # noqa: ANN001
        calls.append(
            {
                "command": command,
                "bridge_name": bridge_name,
                "timeout": timeout,
                "kwargs": kwargs,
            }
        )
        return 0

    monkeypatch.setattr(install_deps_module, "run_ssh_command_streaming", _fake_run)
    return calls


def test_install_deps_requires_at_least_one_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_tunnel(monkeypatch)
    result = CliRunner().invoke(install_deps_cmd, ["cpu-box"])
    assert result.exit_code != 0
    assert "at least one of --slurm / --ray" in result.output


def test_install_deps_unknown_notebook(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        install_deps_module,
        "load_tunnel_config",
        lambda: TunnelConfig(bridges={}, default_bridge=None),
    )
    result = CliRunner().invoke(install_deps_cmd, ["missing", "--slurm"])
    assert result.exit_code != 0
    assert "No cached notebook connection for 'missing'" in result.output


def test_slurm_step_includes_distro_preflight(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_tunnel(monkeypatch)
    result = CliRunner().invoke(install_deps_cmd, ["cpu-box", "--slurm"])
    assert result.exit_code == 0, result.output
    cmd = calls[0]["command"]
    # Distro preflight: must read /etc/os-release codename and reject anything
    # that isn't in SUPPORTED_DISTROS.
    assert "VERSION_CODENAME" in cmd
    for codename in SUPPORTED_DISTROS:
        assert codename in cmd
    assert "unsupported distro" in cmd


def test_slurm_step_skips_when_srun_present(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_tunnel(monkeypatch)
    result = CliRunner().invoke(install_deps_cmd, ["cpu-box", "--slurm"])
    assert result.exit_code == 0, result.output
    cmd = calls[0]["command"]
    # Should probe for srun + sbatch and short-circuit before apt.
    assert "command -v srun" in cmd
    assert "command -v sbatch" in cmd
    assert "skipping" in cmd
    # And still have the apt install line for the not-installed case.
    assert "apt-get install" in cmd
    for pkg in ("slurm-wlm", "slurm-client", "munge", "hwloc", "libpmix2"):
        assert pkg in cmd


def test_slurm_step_runs_apt_simulate_preflight(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_tunnel(monkeypatch)
    result = CliRunner().invoke(install_deps_cmd, ["cpu-box", "--slurm"])
    assert result.exit_code == 0, result.output
    cmd = calls[0]["command"]
    # The dry-run guard must run before the real install + grep for "Unmet
    # dependencies" so we abort early on lib-pinned images.
    assert "apt-get install -y --no-install-recommends -s" in cmd
    assert 'grep -q "Unmet dependencies"' in cmd
    # Failure message: short statement + manual command so the user knows
    # what to do without us explaining apt-graph internals.
    assert "auto-install not supported" in cmd
    assert "manual: apt-get install" in cmd
    # The alternative is stated as a requirement, not as one image's name: a
    # concrete image is somebody's mutable asset and goes stale in help text.
    assert "already ships a slurm client" in cmd
    assert "exit 3" in cmd


def test_ray_step_probes_both_tsinghua_and_pypi_with_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _patch_tunnel(monkeypatch)
    result = CliRunner().invoke(install_deps_cmd, ["cpu-box", "--ray"])
    assert result.exit_code == 0, result.output
    cmd = calls[0]["command"]
    # python/pip preflight
    assert "command -v python3" in cmd
    assert "command -v pip" in cmd
    # TCP-connect probes for BOTH mirrors so a videothinkbench-style image
    # (tsinghua unreachable, pypi.org reachable) auto-falls-back.
    assert "/dev/tcp/pypi.tuna.tsinghua.edu.cn/443" in cmd
    assert "/dev/tcp/pypi.org/443" in cmd
    # Final install uses the picked index, not the static default.
    assert '--index-url "$_chosen_index"' in cmd
    assert "exit 4" in cmd
    assert "exit 5" in cmd  # python/pip missing


def test_ray_step_with_only_pypi_org_when_explicit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _patch_tunnel(monkeypatch)
    result = CliRunner().invoke(
        install_deps_cmd, ["cpu-box", "--ray", "--pip-index-url", "https://pypi.org/simple"]
    )
    assert result.exit_code == 0, result.output
    cmd = calls[0]["command"]
    # User-supplied URL is the only probe; no fallback (already pypi.org).
    assert "/dev/tcp/pypi.org/443" in cmd
    assert "/dev/tcp/pypi.tuna.tsinghua.edu.cn/443" not in cmd


def test_ray_step_with_empty_index_falls_back_to_pypi_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _patch_tunnel(monkeypatch)
    result = CliRunner().invoke(
        install_deps_cmd, ["cpu-box", "--ray", "--pip-index-url", ""]
    )
    assert result.exit_code == 0, result.output
    cmd = calls[0]["command"]
    # Empty user input → only pypi.org candidate
    assert "/dev/tcp/pypi.org/443" in cmd
    assert "tsinghua" not in cmd


def test_ray_step_skips_when_version_matches(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_tunnel(monkeypatch)
    result = CliRunner().invoke(install_deps_cmd, ["cpu-box", "--ray"])
    assert result.exit_code == 0, result.output
    cmd = calls[0]["command"]
    # Probe via `pip show ray` -> Version field.
    assert "pip show ray" in cmd
    assert "/^Version:/" in cmd
    assert f'"$_have" = "{DEFAULT_RAY_VERSION}"' in cmd
    assert "skipping" in cmd
    # Real install command must still be present for the not-installed branch.
    assert f"ray=={DEFAULT_RAY_VERSION}" in cmd
    assert "--break-system-packages" in cmd


def test_ray_step_with_custom_version(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_tunnel(monkeypatch)
    result = CliRunner().invoke(
        install_deps_cmd, ["cpu-box", "--ray", "--ray-version", "2.40.0"]
    )
    assert result.exit_code == 0, result.output
    cmd = calls[0]["command"]
    assert 'ray==2.40.0' in cmd
    assert '"$_have" = "2.40.0"' in cmd


def test_ray_step_uses_tsinghua_mirror_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _patch_tunnel(monkeypatch)
    result = CliRunner().invoke(install_deps_cmd, ["cpu-box", "--ray"])
    assert result.exit_code == 0, result.output
    cmd = calls[0]["command"]
    assert "pypi.tuna.tsinghua.edu.cn" in cmd


def test_install_deps_runs_slurm_then_ray_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _patch_tunnel(monkeypatch)
    result = CliRunner().invoke(install_deps_cmd, ["cpu-box", "--slurm", "--ray"])
    assert result.exit_code == 0, result.output
    assert len(calls) == 2
    assert "apt-get install" in calls[0]["command"]
    assert f"ray=={DEFAULT_RAY_VERSION}" in calls[1]["command"]


def test_install_deps_stops_on_first_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    bridge = BridgeProfile(name="cpu-box", proxy_url="https://proxy.example/")
    config = TunnelConfig(bridges={"cpu-box": bridge}, default_bridge="cpu-box")
    monkeypatch.setattr(install_deps_module, "load_tunnel_config", lambda: config)

    calls: list[dict] = []

    def _fake_run(*, command, bridge_name, timeout, **kwargs):  # noqa: ANN001
        calls.append({"command": command})
        return 100

    monkeypatch.setattr(install_deps_module, "run_ssh_command_streaming", _fake_run)

    result = CliRunner().invoke(install_deps_cmd, ["cpu-box", "--slurm", "--ray"])
    assert result.exit_code != 0
    assert len(calls) == 1
    assert "apt-get install" in calls[0]["command"]


def test_install_deps_passes_timeout_to_ssh(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_tunnel(monkeypatch)
    result = CliRunner().invoke(
        install_deps_cmd, ["cpu-box", "--slurm", "--timeout", "1234"]
    )
    assert result.exit_code == 0, result.output
    assert calls[0]["timeout"] == 1234


def test_install_deps_forwards_pick_to_live_preflight_and_cached_bridge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("inspire.cli.utils.account_option.account_exists", lambda name: name == "alice")
    policy_calls: list[dict] = []
    ssh_calls: list[dict] = []
    config = TunnelConfig(account="alice")
    config.add_bridge(
        BridgeProfile(
            name="cpu-box-first",
            notebook_name="cpu-box",
            notebook_id="nb-first",
            workspace_name="CPU资源空间",
            proxy_url="https://proxy.example/first",
        )
    )
    config.add_bridge(
        BridgeProfile(
            name="cpu-box-second",
            notebook_name="cpu-box",
            notebook_id="nb-second",
            workspace_name="CPU资源空间",
            proxy_url="https://proxy.example/second",
        )
    )

    def fake_preflight(*_args, **kwargs):  # noqa: ANN001, ANN202
        policy_calls.append(kwargs)
        return NotebookTransportPolicy(
            notebook="cpu-box",
            notebook_id="nb-second",
            public_internet=True,
        )

    monkeypatch.setattr(install_deps_module, "preflight_notebook_transport_policy", fake_preflight)
    loaded_accounts: list[str | None] = []

    def fake_load_tunnel_config(account: str | None = None) -> TunnelConfig:
        loaded_accounts.append(account)
        return config

    monkeypatch.setattr(install_deps_module, "load_tunnel_config", fake_load_tunnel_config)
    monkeypatch.setattr(
        install_deps_module,
        "run_ssh_command_streaming",
        lambda **kwargs: ssh_calls.append(kwargs) or 0,
    )

    result = CliRunner().invoke(
        install_deps_cmd,
        [
            "cpu-box",
            "--workspace",
            "CPU资源空间",
            "--account",
            "alice",
            "--slurm",
            "--pick",
            "2",
        ],
    )

    assert result.exit_code == 0, result.output
    assert policy_calls[0]["workspace"] == "CPU资源空间"
    assert policy_calls[0]["account"] == "alice"
    assert policy_calls[0]["pick"] == 2
    assert loaded_accounts == ["alice"]
    assert ssh_calls[0]["bridge_name"] == "cpu-box-second"
    assert ssh_calls[0]["config"] is config


def test_install_deps_help_exposes_pick() -> None:
    result = CliRunner().invoke(cli_main, ["notebook", "install-deps", "--help"])

    assert result.exit_code == 0, result.output
    assert "--pick INTEGER" in result.output
    assert (
        "Pick the Nth candidate (1-indexed) when the name is ambiguous."
        in " ".join(result.output.split())
    )


def test_install_deps_uses_jupyter_on_restricted_notebook(monkeypatch) -> None:  # noqa: ANN001
    target_session = object()
    capture_calls: list[dict] = []
    monkeypatch.setattr(
        install_deps_module,
        "preflight_notebook_transport_policy",
        lambda *_a, **_k: NotebookTransportPolicy(
            notebook="gpu-box",
            notebook_id="nb-123",
            public_internet=False,
            session=target_session,
        ),
    )
    monkeypatch.setattr(
        install_deps_module.browser_api_module,
        "run_command_capture_in_notebook",
        lambda **kwargs: (
            capture_calls.append(kwargs)
            or SimpleNamespace(returncode=0, output="done\n", completed=True, marker="m")
        ),
        raising=False,
    )

    result = CliRunner().invoke(cli_main, ["notebook", "install-deps", "gpu-box", "--ray"])

    assert result.exit_code == 0
    assert "install-deps complete" in result.output
    assert capture_calls
    assert capture_calls[0]["session"] is target_session
