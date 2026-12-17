"""Notebook SSH command."""

from __future__ import annotations

import shlex

import click

from inspire.cli.context import Context, pass_context
from inspire.cli.utils.id_resolver import NAME_PICK_HELP, reject_id_at_boundary

from .notebook_ssh_flow import run_notebook_ssh
from .target_resolver import NOTEBOOK_TARGET_WORKSPACE_HELP, validate_specific_workspace
from .transport import emit_ssh_policy_error, preflight_notebook_transport_policy


@click.command(
    "ssh",
    context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
)
@click.argument("notebook", metavar="NAME")
@click.argument(
    "command_parts",
    metavar="COMMAND...",
    nargs=-1,
    type=click.UNPROCESSED,
)
@click.option(
    "--workspace",
    required=False,
    metavar="NAME",
    callback=validate_specific_workspace,
    help=NOTEBOOK_TARGET_WORKSPACE_HELP,
)
@click.option(
    "--account",
    required=False,
    metavar="NAME",
    help="Account name for this notebook target.",
)
@click.option("--pick", type=click.IntRange(1), default=None, help=NAME_PICK_HELP)
@click.option(
    "--ignore-target-cache",
    is_flag=True,
    help="Ignore remembered connections and resolve the current notebook instance live.",
)
@click.option("--wait/--no-wait", default=True, help="Wait for notebook to reach RUNNING status")
@click.option(
    "--pubkey",
    type=click.Path(exists=True, dir_okay=False, path_type=str),
    help="SSH public key path to authorize",
)
@click.option(
    "--port",
    type=click.IntRange(1, 65535),
    default=31337,
    show_default=True,
    help="Advanced: connection service port inside notebook",
)
@click.option(
    "--ssh-port",
    type=click.IntRange(1, 65535),
    default=22222,
    show_default=True,
    help="Advanced: SSH service port inside notebook",
)
@click.option(
    "--command-timeout",
    type=click.IntRange(0),
    default=None,
    help="Timeout in seconds for remote command execution (default: 300, 0 disables)",
)
@click.option("--debug-playwright", is_flag=True, help="Run browser automation visibly")
@click.option(
    "--timeout",
    "setup_timeout",
    type=click.IntRange(1),
    default=300,
    show_default=True,
    help="Timeout in seconds for notebook connection setup",
)
@pass_context
def notebook_ssh(
    ctx: Context,
    notebook: str,
    command_parts: tuple[str, ...],
    workspace: str | None,
    account: str | None,
    pick: int | None,
    ignore_target_cache: bool,
    wait: bool,
    pubkey: str | None,
    port: int,
    ssh_port: int,
    command_timeout: int | None,
    debug_playwright: bool,
    setup_timeout: int,
) -> None:
    """OpenSSH access for SSH-capable notebooks.

    Use `inspire notebook ssh <notebook>` for an interactive shell, or
    `inspire notebook ssh <notebook> -- <command>` for a one-shot command.
    Restricted notebooks without public outbound internet use
    `inspire notebook shell` instead.
    Cached connection management is available through `inspire notebook connection`.
    """
    notebook = reject_id_at_boundary(
        ctx,
        notebook,
        resource_type="notebook",
        list_command="inspire notebook list",
    )
    command = shlex.join(command_parts) if command_parts else None
    if workspace:
        policy = preflight_notebook_transport_policy(
            ctx,
            notebook=notebook,
            workspace=workspace,
            account=account,
            pick=pick,
            ignore_target_cache=ignore_target_cache,
        )
        if not policy.allow_ssh:
            raise SystemExit(emit_ssh_policy_error(ctx, policy))
        if policy.cached_target:
            account = policy.cached_target.account
            workspace = workspace or policy.cached_target.bridge.workspace_name
            pick = None
    run_notebook_ssh(
        ctx,
        notebook_id=notebook,
        workspace=workspace,
        wait=wait,
        pubkey=pubkey,
        port=port,
        ssh_port=ssh_port,
        command=command,
        command_timeout=command_timeout,
        debug_playwright=debug_playwright,
        setup_timeout=setup_timeout,
        account=account,
        ignore_target_cache=ignore_target_cache,
        pick=pick,
    )
