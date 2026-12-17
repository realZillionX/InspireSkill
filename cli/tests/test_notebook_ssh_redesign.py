from __future__ import annotations

import importlib
import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from inspire.bridge.tunnel import BridgeProfile, TunnelConfig
from inspire.cli.commands.notebook import connection as connection_module
from inspire.cli.commands.notebook import ssh as ssh_module
from inspire.cli.commands.notebook.transport import NotebookTransportPolicy
from inspire.cli.context import Context, EXIT_API_ERROR, EXIT_CONFIG_ERROR, EXIT_SUCCESS
from inspire.cli.main import main as cli_main
from inspire.platform.web.browser_api import NotebookFailedError

flow_module = importlib.import_module("inspire.cli.commands.notebook.notebook_ssh_flow")
ssh_tunnel_module = importlib.import_module("inspire.bridge.tunnel")
ssh_config_module = importlib.import_module("inspire.cli.commands.notebook.ssh_config_cmd")
ssh_proxy_module = importlib.import_module("inspire.cli.commands.notebook.ssh_proxy_cmd")
workspace_module = importlib.import_module("inspire.config.workspaces")


def _allow_ssh_policy(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(
        ssh_module,
        "preflight_notebook_transport_policy",
        lambda *_args, **_kwargs: NotebookTransportPolicy(
            notebook="demo-box",
            notebook_id="nb-public",
            public_internet=True,
        ),
    )


def test_notebook_ssh_default_route_runs_notebook_command(monkeypatch) -> None:  # noqa: ANN001
    calls = []
    _allow_ssh_policy(monkeypatch)

    def fake_run_notebook_ssh(ctx, **kwargs):  # noqa: ANN001
        del ctx
        calls.append(kwargs)

    monkeypatch.setattr(ssh_module, "run_notebook_ssh", fake_run_notebook_ssh)

    result = CliRunner().invoke(
        cli_main,
        [
            "notebook",
            "ssh",
            "demo-box",
            "--workspace",
            "CPU资源空间",
            "--",
            "hostname",
            "-f",
        ],
    )

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert calls == [
        {
            "notebook_id": "demo-box",
            "workspace": "CPU资源空间",
            "wait": True,
            "pubkey": None,
            "port": 31337,
            "ssh_port": 22222,
            "command": "hostname -f",
            "command_timeout": None,
            "debug_playwright": False,
            "setup_timeout": 300,
            "account": None,
            "ignore_target_cache": False,
            "pick": None,
        }
    ]


def test_run_notebook_ssh_rejects_handle_before_cached_target_lookup(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(
        flow_module,
        "resolve_cached_notebook_target",
        lambda *_args, **_kwargs: pytest.fail("ID-shaped input must be rejected before cache lookup"),
    )

    with pytest.raises(SystemExit):
        flow_module.run_notebook_ssh(
            Context(),
            notebook_id="nb-12345678",
            workspace="CPU资源空间",
            wait=True,
            pubkey=None,
            port=31337,
            ssh_port=22222,
            command=None,
            debug_playwright=False,
            setup_timeout=60,
        )


def test_run_notebook_ssh_cached_debug_uses_log_without_cli_noise(
    monkeypatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:  # noqa: ANN001
    bridge = BridgeProfile(
        name="notebook-12345678",
        notebook_name="demo-box",
        proxy_url="https://proxy.invalid/proxy/31337/",
    )
    monkeypatch.setattr(
        flow_module,
        "resolve_cached_notebook_target",
        lambda *_args, **_kwargs: SimpleNamespace(account="alice", bridge=bridge),
    )
    monkeypatch.setattr(
        flow_module,
        "_load_config_for_account",
        lambda *_args, **_kwargs: SimpleNamespace(
            tunnel_retries=0,
            tunnel_retry_pause=0.0,
        ),
    )

    ctx = Context()
    ctx.debug = True
    with caplog.at_level(logging.DEBUG, logger=flow_module.__name__):
        flow_module.run_notebook_ssh(
            ctx,
            notebook_id="demo-box",
            workspace=None,
            wait=True,
            pubkey=None,
            port=31337,
            ssh_port=22222,
            command=None,
            debug_playwright=False,
            setup_timeout=60,
            setup_only=True,
        )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert "Using cached notebook SSH connection" in caplog.text
    assert "notebook-12345678" not in caplog.text


def test_notebook_help_exposes_connection_and_openssh_commands() -> None:
    result = CliRunner().invoke(cli_main, ["notebook", "--help"])

    assert result.exit_code == EXIT_SUCCESS
    for command in ("connection", "ssh", "ssh-config", "ssh-proxy"):
        assert f"\n  {command} " in result.output


def test_notebook_ssh_help_describes_direct_name_command() -> None:
    result = CliRunner().invoke(cli_main, ["notebook", "ssh", "--help"])

    assert result.exit_code == EXIT_SUCCESS
    assert "OpenSSH access for SSH-capable notebooks" in result.output
    assert "NAME" in result.output
    assert "--workspace NAME" in result.output
    assert "--wait / --no-wait" in result.output
    assert "Commands:" not in result.output


def test_ssh_config_uses_cached_bridge_and_proxy_command(monkeypatch, tmp_path) -> None:  # noqa: ANN001
    # Paths come from tmp_path rather than a hard-coded "/home/me": on Windows a
    # POSIX-looking absolute path resolves onto the current drive, which is not
    # under the fake home and so never shortens to `~/`.
    fake_home = tmp_path / "home"
    (fake_home / ".ssh").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    tunnel_config = TunnelConfig()
    tunnel_config.add_bridge(
        BridgeProfile(
            name="demo-box",
            proxy_url="https://proxy.invalid/proxy/31337/",
            notebook_name="demo-box",
            workspace_name="CPU资源空间",
            identity_file=str(fake_home / ".ssh" / "id_ed25519"),
        )
    )

    monkeypatch.setattr(ssh_config_module, "load_tunnel_config", lambda: tunnel_config)
    # OpenSSH's ProxyCommand does not inherit the interactive shell's PATH, so
    # the generated line has to name inspire by absolute path.
    inspire_path = str(tmp_path / "tools" / "bin" / "inspire")
    monkeypatch.setattr(ssh_config_module.shutil, "which", lambda name: inspire_path)
    result = CliRunner().invoke(
        cli_main,
        ["notebook", "ssh-config", "demo-box", "--host", "inspire-demo"],
    )

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "Host inspire-demo" in result.output
    assert "HostName demo-box" in result.output
    # Bare, not shell-quoted: OpenSSH's config parser only knows double quotes,
    # so a POSIX-single-quoted path is read back as a filename containing quotes.
    assert "IdentityFile ~/.ssh/id_ed25519" in result.output
    assert "ProxyCommand" in result.output
    assert "notebook ssh-proxy %h" in result.output
    assert "--port %p" in result.output
    assert "CPU资源空间" in result.output
    if sys.platform != "win32":
        # The exact quoting is platform-specific by design; the Windows shape is
        # pinned in test_windows_support.py.
        assert (
            f"ProxyCommand {inspire_path} notebook ssh-proxy %h "
            "--workspace 'CPU资源空间' --port %p"
        ) in result.output
    assert str(fake_home) not in result.output
    assert "proxy.invalid" not in result.output
    assert result.stderr == ""


def test_ssh_config_uses_cli_name_when_cached_bridge_key_is_internal(monkeypatch) -> None:  # noqa: ANN001
    bridge = BridgeProfile(
        name="notebook-12345678",
        proxy_url="https://proxy.invalid/proxy/31337/",
        notebook_name=None,
        workspace_name="CPU资源空间",
    )
    monkeypatch.setattr(
        ssh_config_module,
        "_load_cached_target",
        lambda *_args, **_kwargs: SimpleNamespace(account=None, bridge=bridge),
    )

    result = CliRunner().invoke(
        cli_main,
        ["--json", "notebook", "ssh-config", "demo-box"],
    )

    assert result.exit_code == EXIT_SUCCESS, result.output
    config_text = json.loads(result.output)["data"]
    assert isinstance(config_text, str)
    assert "HostName demo-box" in config_text
    assert "notebook-12345678" not in result.output


def test_ssh_config_debug_emits_only_compact_stderr_hint(monkeypatch) -> None:  # noqa: ANN001
    bridge = BridgeProfile(
        name="demo-box",
        proxy_url="https://proxy.invalid/proxy/31337/",
        notebook_name="demo-box",
        workspace_name="CPU资源空间",
    )
    monkeypatch.setattr(
        ssh_config_module,
        "_load_cached_target",
        lambda *_args, **_kwargs: SimpleNamespace(account=None, bridge=bridge),
    )

    result = CliRunner().invoke(
        cli_main,
        ["--debug", "notebook", "ssh-config", "demo-box", "--host", "inspire-demo"],
    )

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert result.stdout.startswith("Host inspire-demo\n")
    assert result.stderr == "SSH config ready for inspire-demo.\n"


def test_ssh_config_rejects_raw_notebook_handle(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(
        ssh_config_module,
        "_load_cached_target",
        lambda *_args, **_kwargs: pytest.fail("raw handle must be rejected first"),
    )

    result = CliRunner().invoke(
        cli_main,
        ["notebook", "ssh-config", "nb-12345678"],
    )

    assert result.exit_code != EXIT_SUCCESS
    assert "only accept notebook names" in result.output
    assert "handle" not in result.output.lower()


def test_ssh_proxy_rejects_raw_notebook_handle(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(
        ssh_proxy_module,
        "_load_proxy_target",
        lambda *_args, **_kwargs: pytest.fail("raw handle must be rejected first"),
    )

    result = CliRunner().invoke(
        cli_main,
        ["notebook", "ssh-proxy", "nb-12345678"],
    )

    assert result.exit_code != EXIT_SUCCESS
    assert "only accept notebook names" in result.output
    assert "handle" not in result.output.lower()


def test_ssh_proxy_rejects_json_output() -> None:
    result = CliRunner().invoke(
        cli_main,
        ["--json", "notebook", "ssh-proxy", "demo-box"],
    )

    assert result.exit_code == EXIT_CONFIG_ERROR
    assert result.stdout == ""
    payload = json.loads(result.stderr)
    assert payload["success"] is False
    assert payload["error"]["type"] == "UnsupportedOutput"
    assert "does not support JSON output" in payload["error"]["message"]


def test_connection_list_json_omits_proxy_url(monkeypatch) -> None:  # noqa: ANN001
    tunnel_config = TunnelConfig()
    tunnel_config.add_bridge(
        BridgeProfile(
            name="demo-box",
            proxy_url="https://proxy.invalid/proxy/31337/",
            workspace_name="CPU资源空间",
        )
    )

    monkeypatch.setattr(connection_module, "load_tunnel_config", lambda: tunnel_config)

    result = CliRunner().invoke(cli_main, ["--json", "notebook", "connection", "list"])

    assert result.exit_code == EXIT_SUCCESS, result.output
    payload = json.loads(result.output)
    assert payload["data"]["items"] == [
        {
            "name": "demo-box",
            "workspace": "CPU资源空间",
        }
    ]
    assert "proxy.invalid" not in result.output
    assert "31337" not in result.output


def test_connection_refresh_uses_mutation_success_contract(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(
        connection_module,
        "preflight_notebook_transport_policy",
        lambda *_args, **_kwargs: NotebookTransportPolicy(
            notebook="demo-box",
            notebook_id="nb-public",
            public_internet=True,
        ),
    )
    monkeypatch.setattr(
        connection_module,
        "run_notebook_ssh",
        lambda *_args, **_kwargs: None,
    )

    result = CliRunner().invoke(
        cli_main,
        ["notebook", "connection", "refresh", "demo-box", "--no-wait"],
    )

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert result.output == "OK Notebook connection refreshed: demo-box\n"


def test_connection_forget_removes_cache_and_target_entries(monkeypatch) -> None:  # noqa: ANN001
    tunnel_config = TunnelConfig()
    tunnel_config.add_bridge(
        BridgeProfile(
            name="demo-box",
            proxy_url="https://proxy.invalid/proxy/31337/",
            workspace_name="CPU资源空间",
        )
    )
    saved = []
    removed_targets = []

    monkeypatch.setattr(connection_module, "load_tunnel_config", lambda: tunnel_config)
    monkeypatch.setattr(connection_module, "save_tunnel_config", lambda cfg: saved.append(cfg))
    monkeypatch.setattr(
        connection_module,
        "forget_notebook_targets",
        lambda **kwargs: removed_targets.append(kwargs) or ["demo-box|workspace="],
    )

    result = CliRunner().invoke(
        cli_main,
        ["notebook", "connection", "forget", "demo-box", "--yes"],
    )

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert result.output == (
        "OK Notebook connection removed: demo-box\n"
        "Removed remembered notebook target entries: 1\n"
    )
    assert "OpenSSH config was not modified" not in result.output
    assert saved == [tunnel_config]
    assert "demo-box" not in tunnel_config.bridges
    assert removed_targets == [
        {
            "notebook": "demo-box",
            "workspace": None,
            "account": None,
            "bridge_name": "demo-box",
            "notebook_id": None,
        }
    ]


def test_ssh_proxy_requires_workspace_without_cached_bridge(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(ssh_proxy_module, "load_tunnel_config", lambda: TunnelConfig())

    result = CliRunner().invoke(cli_main, ["notebook", "ssh-proxy", "demo-box"])

    assert result.exit_code == EXIT_CONFIG_ERROR
    assert "No cached notebook connection and no workspace was provided" in result.output


def test_ssh_proxy_suppresses_rtunnel_logs_by_default(monkeypatch) -> None:  # noqa: ANN001
    tunnel_config = TunnelConfig()
    bridge = BridgeProfile(
        name="demo-box",
        proxy_url="https://proxy.invalid/proxy/31337/",
        workspace_name="CPU资源空间",
    )
    tunnel_config.add_bridge(bridge)
    calls = []

    def fake_exec_rtunnel_proxy(*args, **kwargs):  # noqa: ANN001
        calls.append((args, kwargs))

    monkeypatch.setattr(ssh_proxy_module, "load_tunnel_config", lambda: tunnel_config)
    monkeypatch.setattr(ssh_proxy_module, "is_tunnel_available", lambda **_kwargs: True)
    monkeypatch.setattr(ssh_proxy_module, "exec_rtunnel_proxy", fake_exec_rtunnel_proxy)

    result = CliRunner().invoke(cli_main, ["notebook", "ssh-proxy", "demo-box"])

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert calls[0][1]["quiet"] is True


def test_ssh_proxy_hides_transport_exception_details(monkeypatch) -> None:  # noqa: ANN001
    tunnel_config = TunnelConfig()
    bridge = BridgeProfile(
        name="demo-box",
        proxy_url="https://proxy.invalid/proxy/31337/",
        workspace_name="CPU资源空间",
    )
    tunnel_config.add_bridge(bridge)

    monkeypatch.setattr(ssh_proxy_module, "load_tunnel_config", lambda: tunnel_config)
    monkeypatch.setattr(ssh_proxy_module, "is_tunnel_available", lambda **_kwargs: True)

    def fail_proxy(*_args, **_kwargs) -> None:  # noqa: ANN001
        raise RuntimeError(
            "failed https://user:secret@proxy.invalid/run?token=abc "
            "at /Users/alice/.inspire/socket"
        )

    monkeypatch.setattr(ssh_proxy_module, "exec_rtunnel_proxy", fail_proxy)

    result = CliRunner().invoke(cli_main, ["notebook", "ssh-proxy", "demo-box"])

    assert result.exit_code != EXIT_SUCCESS
    assert result.output == "Notebook SSH proxy failed.\n"
    for secret in ("user:secret", "token=abc", "/Users/alice", "proxy.invalid"):
        assert secret not in result.output


def test_notebook_ssh_explicit_account_bootstraps_without_switching_active(
    monkeypatch,
) -> None:  # noqa: ANN001
    calls = {"session_accounts": [], "config_accounts": [], "base_accounts": []}
    session = SimpleNamespace(
        all_workspace_ids=["ws-cpu"],
        all_workspace_names={"ws-cpu": "CPU资源空间"},
    )
    saved = []

    monkeypatch.setattr(
        flow_module,
        "resolve_cached_notebook_target",
        lambda *_args, **_kwargs: None,
    )

    def fake_require_web_session(_ctx, *, hint, account=None):  # noqa: ANN001
        del hint
        calls["session_accounts"].append(account)
        return session

    def fake_load_config(_ctx, account=None):  # noqa: ANN001
        calls["config_accounts"].append(account)
        return SimpleNamespace(tunnel_retries=0, tunnel_retry_pause=0.0)

    def fake_get_base_url(account=None):  # noqa: ANN001
        calls["base_accounts"].append(account)
        return "https://bob.invalid"

    monkeypatch.setattr(flow_module, "require_web_session", fake_require_web_session)
    monkeypatch.setattr(flow_module, "load_config", fake_load_config)
    monkeypatch.setattr(flow_module, "get_base_url", fake_get_base_url)
    monkeypatch.setattr(
        workspace_module,
        "resolve_workspace_query_scope",
        lambda *_args, **_kwargs: (["ws-cpu"], False),
    )
    monkeypatch.setattr(
        flow_module,
        "_resolve_notebook_id",
        lambda *_args, **_kwargs: ("nb-bob", "ws-cpu"),
    )
    monkeypatch.setattr(
        flow_module,
        "_get_current_user_detail",
        lambda *_args, **_kwargs: {"username": "bob"},
    )
    monkeypatch.setattr(
        flow_module,
        "_validate_notebook_account_access",
        lambda **_kwargs: (True, ""),
    )
    monkeypatch.setattr(
        flow_module,
        "load_ssh_public_key",
        lambda _pubkey=None: "ssh-ed25519 AAA",
    )
    monkeypatch.setattr(
        flow_module.browser_api_module,
        "get_notebook_detail",
        lambda **_kwargs: {
            "name": "demo-box",
            "status": "RUNNING",
            "resource_spec_price": {"gpu_info": {}},
        },
    )
    monkeypatch.setattr(
        flow_module.browser_api_module,
        "setup_notebook_rtunnel",
        lambda **_kwargs: "https://proxy.invalid/proxy/31337/",
    )
    monkeypatch.setattr(
        ssh_tunnel_module,
        "load_tunnel_config",
        lambda account=None: TunnelConfig(account=account),
    )
    monkeypatch.setattr(ssh_tunnel_module, "save_tunnel_config", lambda cfg: saved.append(cfg))
    monkeypatch.setattr(ssh_tunnel_module, "is_tunnel_available", lambda **_kwargs: True)
    monkeypatch.setattr(
        flow_module,
        "remember_notebook_target_aliases",
        lambda **kwargs: calls.setdefault("remember", kwargs),
    )

    flow_module.run_notebook_ssh(
        Context(),
        notebook_id="demo-box",
        workspace="CPU资源空间",
        wait=False,
        pubkey=None,
        port=31337,
        ssh_port=22222,
        command=None,
        debug_playwright=False,
        setup_timeout=300,
        setup_only=True,
        account="bob",
    )

    assert calls["session_accounts"] == ["bob"]
    assert calls["config_accounts"] == ["bob"]
    assert calls["base_accounts"] == ["bob"]
    assert saved and saved[0].account == "bob"
    assert saved[0].get_bridge("demo-box") is not None
    assert calls["remember"]["account"] == "bob"


def test_notebook_ssh_stopped_error_is_actionable(monkeypatch) -> None:  # noqa: ANN001
    _allow_ssh_policy(monkeypatch)
    events = "\n".join(
        [
            "The service is starting up...",
            "Notebook stopped because its CPU/GPU/MEM usage has not met the auto-recycle rules set by the manager.",
            "Heartbeat lost when saving notebook nb-raw as image demo: Error invalid response code",
        ]
    )

    monkeypatch.setattr(
        flow_module,
        "require_web_session",
        lambda *_args, **_kwargs: SimpleNamespace(
            all_workspace_ids=["ws-cpu"],
            all_workspace_names={"ws-cpu": "CPU资源空间"},
        ),
    )
    monkeypatch.setattr(flow_module, "get_base_url", lambda: "https://example.invalid")
    monkeypatch.setattr(
        flow_module,
        "load_config",
        lambda _ctx: SimpleNamespace(tunnel_retries=0, tunnel_retry_pause=0.0),
    )
    monkeypatch.setattr(
        workspace_module,
        "resolve_workspace_query_scope",
        lambda *_args, **_kwargs: (["ws-cpu"], "CPU资源空间"),
    )
    monkeypatch.setattr(
        flow_module,
        "_resolve_notebook_id",
        lambda *_args, **_kwargs: ("nb-stopped", "ws-cpu"),
    )
    monkeypatch.setattr(
        ssh_tunnel_module,
        "load_tunnel_config",
        lambda account=None: TunnelConfig(),
    )

    def fake_wait_for_notebook_running(*_args, **_kwargs):  # noqa: ANN202
        raise NotebookFailedError(
            "nb-stopped",
            "STOPPED",
            {"status": "STOPPED", "name": "demo-box"},
            events=events,
        )

    monkeypatch.setattr(
        flow_module.browser_api_module,
        "wait_for_notebook_running",
        fake_wait_for_notebook_running,
    )

    result = CliRunner().invoke(
        cli_main,
        ["notebook", "ssh", "demo-box", "--workspace", "CPU资源空间"],
    )

    assert result.exit_code == EXIT_API_ERROR
    assert "Notebook is stopped: demo-box" in result.output
    assert "Notebook failed to start" not in result.output
    assert "Stop reason: Notebook stopped because its CPU/GPU/MEM usage" in result.output
    assert "Heartbeat lost" not in result.output
    assert "inspire notebook start demo-box --workspace 'CPU资源空间' --wait" in result.output
    assert "inspire notebook ssh demo-box --workspace 'CPU资源空间'" in result.output
