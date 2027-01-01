"""Chips for the desktops/ snapshots: no network, one alert, text that changes width."""

from datetime import datetime

from talos_bar.glue import Context, Output, every, item, popup


@item("demo-mail", label="Mail", order=40)
def mail(ctx: Context) -> Output:
    return {"text": "Seventeen unread messages", "icon": "mail-unread", "dot": "#2ecc71"}


@item("demo-late", label="Late", order=50)
def late(ctx: Context) -> Output:
    return {"text": "2 late", "alert": "overdue"}


@item("demo-tick", label="Tick", order=60)
@every(seconds=1)
def tick(ctx: Context) -> Output:
    return "countdown " + "i" * (datetime.now().second % 10)


@popup("demo-mail")
def mail_popup(ctx: Context) -> dict[str, object]:
    return {"title": "Mail", "rows": [{"text": "Hello"}]}
