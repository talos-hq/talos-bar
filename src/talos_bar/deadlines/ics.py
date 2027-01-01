"""Just enough RFC 5545 to read and write one VTODO per file, losslessly.

Not the `icalendar` package: its values are untyped, which this repository's
strict typing forbids, and a hand-rolled reader can keep every property it
does not understand (another app's X- fields, VALARMs) byte for byte, which
is what makes the store safe to share with KOrganizer or a CalDAV server.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Properties whose values are TEXT and so carry RFC 5545 escapes.
TEXT = frozenset(
    {"SUMMARY", "DESCRIPTION", "COMMENT", "LOCATION", "X-TALOS-AGENT-PROMPT", "X-TALOS-LOG", "X-TALOS-SOURCE"}
)
PRODID = "-//talos-hq//talos-bar deadlines//EN"


@dataclass
class Prop:
    name: str  # upper case
    params: str  # raw, with the leading ';' (or "")
    value: str  # raw, still escaped

    def line(self) -> str:
        return f"{self.name}{self.params}:{self.value}"


@dataclass
class Todo:
    """One VTODO. `props` keeps file order; `nested` holds raw sub-component lines."""

    props: list[Prop] = field(default_factory=list[Prop])
    nested: list[str] = field(default_factory=list[str])

    def find(self, name: str) -> Prop | None:
        for p in self.props:
            if p.name == name:
                return p
        return None

    def get(self, name: str, default: str = "") -> str:
        p = self.find(name)
        if p is None:
            return default
        return unescape(p.value) if name in TEXT else p.value

    def get_all(self, name: str) -> list[str]:
        return [unescape(p.value) if name in TEXT else p.value for p in self.props if p.name == name]

    def params(self, name: str) -> dict[str, str]:
        p = self.find(name)
        out: dict[str, str] = {}
        if p is None:
            return out
        for part in p.params.split(";")[1:]:
            key, _, val = part.partition("=")
            out[key.upper()] = val.strip('"')
        return out

    def set(self, name: str, value: str, params: str = "") -> None:
        raw = escape(value) if name in TEXT else value
        p = self.find(name)
        if p is None:
            self.props.append(Prop(name, params, raw))
        else:
            p.params, p.value = params, raw

    def add(self, name: str, value: str) -> None:
        self.props.append(Prop(name, "", escape(value) if name in TEXT else value))

    def remove(self, name: str) -> None:
        self.props = [p for p in self.props if p.name != name]


def escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def unescape(text: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            out.append("\n" if nxt in "nN" else nxt)
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def _split(line: str) -> Prop:
    # The name ends at the first ';' or ':'; a ':' inside a quoted param does not end params.
    quoted = False
    colon = -1
    for i, c in enumerate(line):
        if c == '"':
            quoted = not quoted
        elif c == ":" and not quoted:
            colon = i
            break
    head, value = (line[:colon], line[colon + 1 :]) if colon >= 0 else (line, "")
    name, sep, params = head.partition(";")
    return Prop(name.upper(), sep + params, value)


def parse(text: str) -> Todo:
    """The first VTODO in `text` (a VCALENDAR or a bare VTODO)."""
    todo = Todo()
    depth = 0  # 1 inside the VTODO, >1 inside one of its sub-components
    seen = False
    for line in _unfold(text):
        upper = line.upper()
        if upper.startswith("BEGIN:"):
            if upper == "BEGIN:VTODO" and depth == 0 and not seen:
                depth = 1
                continue
            if depth >= 1:
                depth += 1
                todo.nested.append(line)
            continue
        if upper.startswith("END:"):
            if depth == 1 and upper == "END:VTODO":
                depth = 0
                seen = True
            elif depth > 1:
                depth -= 1
                todo.nested.append(line)
            continue
        if depth == 1:
            todo.props.append(_split(line))
        elif depth > 1:
            todo.nested.append(line)
    return todo


def _fold(line: str) -> list[str]:
    """Fold at 75 octets without splitting a UTF-8 sequence."""
    out: list[str] = []
    cur = ""
    size = 0
    limit = 75
    for ch in line:
        n = len(ch.encode())
        if size + n > limit:
            out.append(cur)
            cur, size, limit = " ", 1, 75
        cur += ch
        size += n
    out.append(cur)
    return out


def dump(todo: Todo) -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{PRODID}", "BEGIN:VTODO"]
    lines += [p.line() for p in todo.props]
    lines += todo.nested
    lines += ["END:VTODO", "END:VCALENDAR"]
    return "".join(f"{part}\r\n" for line in lines for part in _fold(line))


def new_todo(uid: str) -> Todo:
    return Todo(props=[Prop("UID", "", uid)])
