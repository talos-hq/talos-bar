"""CLI entry point for talos-bar GUI and remote connect/export subcommands (#78)."""

from __future__ import annotations

import getpass
import sys

from talos_bar.remote_config import (
    RemoteConfigError,
    export_connection_url,
    save_connection_url,
)


def _cmd_connect(args: list[str]) -> int:
    use_stdin = "--stdin" in args
    no_verify = "--no-verify" in args
    positional = [a for a in args if not a.startswith("--")]
    if use_stdin:
        raw = sys.stdin.read().strip()
    elif positional:
        raw = positional[0].strip()
    else:
        raw = getpass.getpass("Paste Talos Bar connection URL (https://...#<API_KEY>): ").strip()
    try:
        res = save_connection_url(raw, verify=not no_verify)
    except RemoteConfigError as err:
        print(f"talos-bar connect: {err}", file=sys.stderr)
        return 1
    if res.verified and res.actor_name:
        print(f"Connected to {res.base_url} as {res.actor_name} ({res.actor_role}).")
    else:
        print(f"Saved remote connection for {res.base_url} (key stored mode 0600).")
    return 0


def _cmd_export_url() -> int:
    try:
        url = export_connection_url()
    except RemoteConfigError as err:
        print(f"talos-bar export-url: {err}", file=sys.stderr)
        return 1
    print(url)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "connect":
        return _cmd_connect(args[1:])
    if args and args[0] == "export-url":
        return _cmd_export_url()
    from talos_bar.app import main as gui_main

    return gui_main()


if __name__ == "__main__":
    sys.exit(main())
