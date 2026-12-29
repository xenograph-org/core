"""Editing shelves.yaml and pins.yaml as text, so their comments stay (new shelves go at the end; a room's position
is its code in the address index)."""
import os
import re

import yaml

from xenograph_library.librarian.common import LibraryError

PINS_HEADER = """# Hand-placed records: exceptions to the partition rule, kept here so the rule itself stays the same.
# Each pin: id (a record with a card), room (a room shelf of the record's topic), reason; optional topics (extra
# topics the record carries besides its stacks' topic). `library catalog check` refuses a pin that names an unknown
# record or shelf, and a pin the cards do not follow.
#
#   - {id: col-project-blue-book, room: ufo-shared, reason: "..."}
"""


def _path(catalog, f):
    return os.path.join(catalog, f)


def read(catalog, f="shelves.yaml"):
    p = _path(catalog, f)
    if not os.path.isfile(p):
        return ""
    with open(p, encoding="utf-8", newline="") as fh:
        return fh.read()


def write(catalog, text, f="shelves.yaml"):
    with open(_path(catalog, f), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def shelf_block(entry):
    """YAML text of one shelf entry, indented as an item of `shelves:`."""
    body = yaml.safe_dump(entry, sort_keys=False, allow_unicode=True, width=110, default_flow_style=None)
    lines = body.rstrip("\n").split("\n")
    return "".join(("  - " if i == 0 else "    ") + ln + "\n" for i, ln in enumerate(lines))


def append_shelf(catalog, entry):
    text = read(catalog)
    data = yaml.safe_load(text) or {}
    if any(s.get("name") == entry["name"] for s in data.get("shelves") or []):
        raise LibraryError(f"shelf {entry['name']} is already in shelves.yaml")
    if not text.endswith("\n"):
        text += "\n"
    write(catalog, text + shelf_block(entry))


def _span(text, name):
    """(start, end) of a shelf's item in the text."""
    m = re.search(r"^  - name: " + re.escape(name) + r"\s*$", text, re.M)
    if not m:
        raise LibraryError(f"shelf {name} not found in shelves.yaml")
    nxt = re.search(r"^  - |^\S", text[m.end():], re.M)
    return m.start(), (m.end() + nxt.start()) if nxt else len(text)


def set_field(catalog, name, key, value):
    text = read(catalog)
    a, b = _span(text, name)
    block = text[a:b]
    val = yaml.safe_dump(value, default_flow_style=True, allow_unicode=True, width=1000).strip()
    if val.endswith("\n..."):
        val = val[:-4].strip()
    val = val.removesuffix("...").strip()
    rx = re.compile(r"^    " + re.escape(key) + r":.*(?:\n      .*)*$", re.M)
    if rx.search(block):
        block = rx.sub(f"    {key}: {val}", block, count=1)
    else:
        block = block.rstrip("\n") + f"\n    {key}: {val}\n"
    write(catalog, text[:a] + block + text[b:])


def remove_last_shelf(catalog, name):
    """Remove a shelf only if it is the last entry (never shift a room's position)."""
    text = read(catalog)
    a, b = _span(text, name)
    if text[b:].strip():
        raise LibraryError(f"shelf {name} is not the last entry of shelves.yaml; retire it instead")
    write(catalog, text[:a])


def get_shelf(catalog, name):
    for s in (yaml.safe_load(read(catalog)) or {}).get("shelves") or []:
        if s.get("name") == name:
            return s
    return None


# ---------------------------------------------------------------- pins
def read_pins(catalog):
    return list((yaml.safe_load(read(catalog, "pins.yaml")) or {}).get("pins") or [])


def write_pins(catalog, pins):
    text = read(catalog, "pins.yaml")
    head = "".join(ln for ln in text.splitlines(True) if ln.startswith("#")) or PINS_HEADER
    if pins:
        body = "pins:\n" + "".join("  - " + yaml.safe_dump(p, default_flow_style=True, allow_unicode=True,
                                                            width=1000, sort_keys=False).strip() + "\n"
                                   for p in pins)
    else:
        body = "pins: []\n"
    write(catalog, head + body, "pins.yaml")


def set_pins(catalog, changes):
    """changes: {id: pin dict or None (remove)}; keeps the other pins in order."""
    pins = read_pins(catalog)
    out, done = [], set()
    for p in pins:
        if p.get("id") in changes:
            if changes[p["id"]] is not None and p["id"] not in done:
                out.append(changes[p["id"]])
            done.add(p["id"])
        else:
            out.append(p)
    for rid, p in changes.items():
        if rid not in done and p is not None:
            out.append(p)
    write_pins(catalog, out)
