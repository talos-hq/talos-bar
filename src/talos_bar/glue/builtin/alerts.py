"""Server-driven alerts chip backed by talos-bar-state/v1 (#77)."""

from __future__ import annotations

from talos_bar import remote_config, remote_state
from talos_bar.glue import Context, Output, every, item, poke, popup

_SEVERITY_COLORS = {
    "critical": "#e74c3c",
    "warn": "#f59e0b",
    "info": "#3daee9",
}

if remote_config.read_remote_config().configured:
    remote_state.ensure_started("alerts", lambda _st: poke("alerts"))

    @item("alerts", label="Alerts", order=15)
    @every(seconds=30)
    def refresh(ctx: Context) -> Output:
        st = remote_state.current_state()
        if st is None or not st.alerts:
            return {"text": "", "hidden": True}
        lead = st.alerts[0]
        sev = lead.normalized_severity
        return {
            "text": lead.label,
            "dot": _SEVERITY_COLORS.get(sev, "#3daee9"),
            "tooltip": lead.tooltip or lead.label,
        }

    @popup("alerts")
    def show(ctx: Context) -> dict[str, object]:
        st = remote_state.current_state()
        rows: list[dict[str, object]] = []
        if st is not None:
            for alert in st.alerts:
                rows.append(
                    {
                        "text": alert.label,
                        "subtext": alert.tooltip,
                        "url": alert.action_url,
                    }
                )
        return {
            "title": "Server Notices",
            "subtitle": st.actor.display_name if st else "",
            "rows": rows,
        }
