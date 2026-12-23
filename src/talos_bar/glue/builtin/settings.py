"""Settings tab: single #-fragment remote URL Import & Export for multi-computer setup (#78)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TypedDict, cast

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication

from talos_bar import remote_state, updater
from talos_bar.glue import Context, Output, action, every, item, poke, popup
from talos_bar.remote_config import (
    RemoteConfigError,
    export_connection_url,
    mask_connection_url,
    read_remote_config,
    save_connection_url,
)


class SettingsPopup(TypedDict):
    component: str
    configured: bool
    status_text: str
    masked_url: str
    key_source: str
    error: str
    notice: str
    update_warning: bool
    update_label: str
    update_reason: str
    update_hint: str
    update_url: str


@item("settings", label="Settings", order=90)
@every(seconds=30)
def refresh(ctx: Context) -> Output:
    status = read_remote_config()
    banner = updater.evaluate_update(
        remote_state.current_state(),
        http_426=remote_state.get_client().upgrade_required_http(),
        binary_path=Path(sys.argv[0]),
    )
    if banner.show_warning:
        return {
            "text": banner.chip_label or "Update Talos Bar",
            "dot": "#e74c3c",
            "badge": "Update",
            "badge_color": "#e74c3c",
            "tooltip": f"{banner.reason} {banner.upgrade_hint}".strip(),
        }
    if status.error:
        return {
            "text": "Settings",
            "dot": "#f59e0b",
            "tooltip": f"Remote config warning: {status.error}",
        }
    if status.configured:
        masked = mask_connection_url(status.url, status.api_key)
        return {
            "text": "Settings",
            "dot": "#2ecc71",
            "tooltip": f"Connected: {masked}",
        }
    return {
        "text": "Settings",
        "tooltip": "Click to import or export your Talos Bar connection URL",
    }


@popup("settings")
def show(ctx: Context) -> SettingsPopup:
    status = read_remote_config()
    banner = updater.evaluate_update(
        remote_state.current_state(),
        http_426=remote_state.get_client().upgrade_required_http(),
        binary_path=Path(sys.argv[0]),
    )
    masked = mask_connection_url(status.url, status.api_key) if status.configured else ""
    if status.error:
        status_text = "Permission / config error"
    elif status.configured:
        status_text = f"Connected ({status.key_source})"
    else:
        status_text = "Not connected — paste your #-fragment connection URL below"
    notice = ctx.cache.get("settings_notice")
    return {
        "component": "Settings.qml",
        "configured": status.configured,
        "status_text": status_text,
        "masked_url": masked,
        "key_source": status.key_source,
        "error": status.error,
        "notice": notice if isinstance(notice, str) else "",
        "update_warning": banner.show_warning,
        "update_label": banner.chip_label or "Update Talos Bar",
        "update_reason": banner.reason,
        "update_hint": banner.upgrade_hint,
        "update_url": banner.release_url,
    }


@action("settings", "import_url")
def import_url(ctx: Context, payload: str) -> None:
    raw = payload.strip()
    if raw.startswith("{"):
        parsed = cast("object", json.loads(raw))
        if isinstance(parsed, dict):
            val = cast("dict[object, object]", parsed).get("url")
            raw = val.strip() if isinstance(val, str) else ""
    try:
        res = save_connection_url(raw, verify=True)
    except RemoteConfigError as err:
        ctx.cache["settings_notice"] = f"Error: {err}"
        poke("settings")
        raise RuntimeError(str(err)) from err
    who = f"{res.actor_name} ({res.actor_role})" if res.actor_name else res.base_url
    ctx.cache["settings_notice"] = f"Connected as {who}. Key saved securely (chmod 600)."
    poke("settings")
    poke("agenda")


@action("settings", "export_url")
def export_url(ctx: Context, _payload: str) -> None:
    try:
        url = export_connection_url()
    except RemoteConfigError as err:
        ctx.cache["settings_notice"] = f"Error: {err}"
        poke("settings")
        raise RuntimeError(str(err)) from err
    QGuiApplication.clipboard().setText(url)
    ctx.cache["settings_notice"] = (
        "Connection URL copied to clipboard (contains secret key) — paste into Settings on another computer."
    )
    poke("settings")


@action("settings", "open_update")
def open_update(ctx: Context, _payload: str) -> None:
    banner = updater.evaluate_update(
        remote_state.current_state(),
        http_426=remote_state.get_client().upgrade_required_http(),
        binary_path=Path(sys.argv[0]),
    )
    if updater.is_allowlisted_release_url(banner.release_url):
        QDesktopServices.openUrl(QUrl(banner.release_url))
    ctx.cache["settings_notice"] = banner.upgrade_hint
    poke("settings")
