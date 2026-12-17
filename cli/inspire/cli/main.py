"""Inspire CLI - Main entry point.

Usage:
    inspire job create --name "pr-123" --workspace <workspace> --project <project> \
        --group <full-group-name> --quota "4,80,800" --command "bash train.sh"
    inspire job status <name> --workspace <workspace>
    inspire notebook list --workspace <workspace>
    inspire resources availability --workspace <workspace>
"""

import contextlib
import logging
import sys
from pathlib import Path

import click
import click.exceptions as click_exceptions

from inspire import __version__
from inspire.cli.commands.login import login, logout
from inspire.accounts import account_scope, current_account
from inspire.cli.logging_setup import clear_debug_logging, configure_debug_logging
from inspire.cli.context import (
    Context,
    pass_context,
    EXIT_CONFIG_ERROR,
    EXIT_GENERAL_ERROR,
)
from inspire.cli.commands import (
    account,
    cache,
    job,
    resources,
    dataset,
    notebook,
    init,
    image,
    project,
    hpc,
    model,
    ray,
    serving,
    tensorboard,
    uninstall,
    update,
)
from inspire.cli.commands.serving.serving_commands import (
    events_serving,
    instances_serving,
    start_serving,
)
from inspire.cli.utils.update_notice import maybe_notify_update, maybe_spawn_check
from inspire.cli.utils.output_guard import (
    clear_parser_redactions,
    parser_echo,
    set_parser_redactions,
)
from inspire.cli.utils.errors import exit_with_error as _handle_error
from inspire.cli.console_bootstrap import configure_console_encoding
from inspire.cli.env_bootstrap import bootstrap_env_file
from inspire.cli.utils.account_option import install_account_options


_PARSER_GUARD_INSTALLED = False


def _install_pre_parse_output_guard(args: list[str] | tuple[str, ...]) -> None:
    """Install the parser-diagnostic redactions before Click renders errors."""
    global _PARSER_GUARD_INSTALLED
    set_parser_redactions(args)
    if _PARSER_GUARD_INSTALLED:
        return
    # Click's exception module keeps its own imported echo reference, so the
    # callback-time monkey patch alone cannot sanitize parser diagnostics.
    click_exceptions.echo = parser_echo
    _PARSER_GUARD_INSTALLED = True


class _NameOnlyGroup(click.Group):
    def main(self, *args, **kwargs):  # noqa: ANN002, ANN003
        cli_args = kwargs.get("args")
        if cli_args is None and args:
            cli_args = args[0]
        if cli_args is None:
            cli_args = sys.argv[1:]
        _install_pre_parse_output_guard(tuple(str(value) for value in cli_args))
        # Cover parsing failures too: Click does not close a context whose
        # make_context() failed after an option callback selected an account.
        with account_scope(current_account()):
            try:
                return super().main(*args, **kwargs)
            finally:
                clear_parser_redactions()


@click.group(cls=_NameOnlyGroup)
@click.version_option(version=__version__, prog_name="inspire")
@click.option(
    "--json",
    "json_output",
    is_flag=True,
    is_eager=True,
    help="Output as JSON for scripts or structured automation.",
)
@click.option(
    "--debug",
    is_flag=True,
    help="Write diagnostic details to the debug log.",
)
@click.option(
    "--env-file",
    type=click.Path(path_type=Path),
    default=None,
    help="Load variables from this dotenv file before running.",
)
@click.option(
    "--no-env-file",
    is_flag=True,
    help="Do not load a dotenv file.",
)
@pass_context
def main(
    ctx: Context,
    json_output: bool,
    debug: bool,
    env_file: Path | None,
    no_env_file: bool,
) -> None:
    """Manage Inspire resources by name.

    \b
    Normal workflow:
        1. `inspire account context` lists usable resource names.
        2. `inspire <kind> quota --workspace <name>` lists valid quotas.
        3. `inspire <kind> create ...` creates a workload.
        4. `status`, `events`, `logs`, and `metrics` inspect it.

    \b
    Output:
        --json prints structured script output.
        --account <name> uses one account for this command without changing the default.

    \b
    Examples:
        inspire job create --name "pr-123" --workspace 分布式训练空间 \\
          --project <project> --group <compute-group> --quota "4,80,800" \\
          --command "bash train.sh"
        inspire job status pr-123 --workspace 分布式训练空间
        inspire notebook list --workspace 分布式训练空间
        inspire resources availability --workspace 分布式训练空间
    """
    from inspire.cli.utils.web_transport import install_web_transport

    ctx.json_output = json_output
    click_ctx = click.get_current_context()
    missing_account = click_ctx.meta.get("missing_selected_account")
    if click_ctx.invoked_subcommand != "login" and missing_account:
        _handle_error(ctx, "ConfigError", f"Account not found: {missing_account}", EXIT_CONFIG_ERROR)
    install_web_transport()
    ctx.debug = debug

    try:
        bootstrap_env_file(env_file=env_file, disabled=no_env_file)
    except click.ClickException as exc:
        _handle_error(ctx, "ConfigError", str(exc), EXIT_CONFIG_ERROR)

    if debug:
        ctx.debug_report_path = configure_debug_logging(argv=sys.argv)
    else:
        clear_debug_logging()

    # Keep the background update check detached and silent. The upgrade notice
    # itself fires for everyone (stderr only) but is never allowed to
    # contaminate JSON output.
    # `uninstall` is excluded for a different reason than `update`: the check
    # writes ~/.inspire/update-status.json, which the uninstall is on its way
    # to delete, and a detached child would outlive the venv it runs from.
    # Account inspection must not launch background network or cache writes.
    if click_ctx.invoked_subcommand not in {"account", "update", "uninstall"}:
        # Optional update checks must not prevent the requested command from running.
        with contextlib.suppress(Exception):
            if not json_output:
                maybe_notify_update()
            maybe_spawn_check()

@click.command("_ensure-playwright-runtime", hidden=True)
@click.option("--silent", is_flag=True, help="Suppress runtime setup output.")
def ensure_playwright_runtime(silent: bool) -> None:
    """Internal installer/update hook for browser runtime setup."""
    from inspire.cli.commands.update import (
        _emit_post_update_failures,
        _ensure_playwright_runtime,
        _record_audit_failure,
    )

    try:
        ok = _ensure_playwright_runtime(silent=silent)
    except Exception as exc:
        _record_audit_failure(f"Browser runtime setup crashed ({type(exc).__name__}).")
        ok = False
    if not ok:
        _emit_post_update_failures(silent=silent)
        raise SystemExit(1)


@click.command("_refresh-skills", hidden=True)
@click.option("--silent", is_flag=True, help="Suppress skill refresh output.")
def refresh_skills(silent: bool) -> None:
    """Internal installer hook for skill file refresh."""
    # `_post-update` also refreshes skills, but bundled with a version audit and
    # the browser runtime setup. An installer told to skip the browser still
    # needs the skills, so the step has its own entry point.
    from inspire.cli.commands.update import _detect_harnesses, _refresh_skill_files

    if not _detect_harnesses():
        if not silent:
            click.secho(
                "No agent harness detected; skill was not installed. "
                "Run `inspire update` after installing an agent to add it later.",
                fg="yellow",
            )
        return
    if not _refresh_skill_files(silent):
        raise SystemExit(1)


@click.command("_post-update", hidden=True)
@click.option("--expected-version", required=True, help="Expected installed version.")
@click.option("--cli-only", is_flag=True, help="Skip skill refresh.")
@click.option("--silent", is_flag=True, help="Suppress post-update output.")
@click.option(
    "--previous-version",
    default=None,
    hidden=True,
    help="Accepted for compatibility with pre-6.3 callers; ignored.",
)
def post_update(
    expected_version: str,
    cli_only: bool,
    silent: bool,
    previous_version: str | None,
) -> None:
    """Internal hook run from the newly installed CLI after self-update.

    ``--previous-version`` is dead weight here, but CLIs at or below v6.2.0
    always pass it when they hand off to the version they just installed.
    Dropping the option would make every upgrade from a released build fail
    at the handoff with ``No such option``, so it stays accepted (and
    ignored) until those versions are no longer in the field.
    """
    del previous_version
    from inspire.cli.commands.update import (
        _emit_post_update_failures,
        _record_audit_failure,
        _run_post_update_tasks,
    )

    try:
        ok = _run_post_update_tasks(
            expected_version=expected_version,
            cli_only=cli_only,
            silent=silent,
        )
    except Exception as exc:
        _record_audit_failure(f"post-update setup crashed ({type(exc).__name__})")
        ok = False
    if not ok:
        _emit_post_update_failures(silent=silent)
        raise SystemExit(1)


# Register command groups
serving.add_command(start_serving)
serving.add_command(events_serving)
serving.add_command(instances_serving)
main.add_command(account)
main.add_command(cache)
main.add_command(job)
main.add_command(resources)
main.add_command(dataset)
main.add_command(notebook)
main.add_command(init)
main.add_command(image)
main.add_command(project)
main.add_command(hpc)
main.add_command(model)
main.add_command(ray)
main.add_command(serving)
main.add_command(tensorboard)
main.add_command(uninstall)
main.add_command(update)
main.add_command(ensure_playwright_runtime)
main.add_command(refresh_skills)
main.add_command(post_update)
main.add_command(login)
main.add_command(logout)
install_account_options(main)


def cli() -> None:
    """Entry point for the CLI."""
    configure_console_encoding()
    try:
        main()
    except Exception as e:  # pragma: no cover - top-level safety net
        # Final firewall: format the message via the same formatter every
        # other command uses, so the user never sees a `Traceback (most
        # recent call last):` from a path that forgot to wrap its own
        # exceptions. The full traceback still lands in the debug log
        # (configured by `--debug`), which is where it belongs.
        logging.getLogger(__name__).exception("Unhandled exception in inspire CLI")
        from inspire.cli.formatters import human_formatter
        from inspire.services.utils import json_formatter

        public_message = json_formatter.sanitize_text(
            str(e) or type(e).__name__,
            redact_paths=True,
            redact_urls=True,
            redact_platform_paths=True,
        )
        if "--json" in sys.argv[1:]:
            click.echo(
                json_formatter.format_json_error(
                    "Error",
                    public_message,
                    EXIT_GENERAL_ERROR,
                ),
                err=True,
            )
        else:
            click.echo(human_formatter.format_error(public_message), err=True)
        sys.exit(EXIT_GENERAL_ERROR)


if __name__ == "__main__":  # pragma: no cover
    cli()
