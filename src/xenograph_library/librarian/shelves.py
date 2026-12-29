"""add-shelf: a new shelf at the end of shelves.yaml (status planned); --open sets it open once it exists; undo
removes it while planned (only the last entry: a room's position is its code) and retires it once open."""
import re

from xenograph_library.catalog import core
from xenograph_library.librarian import common, engine, shelfedit
from xenograph_library.librarian.engine import Done

DEFAULT_LIMITS = {"stacks": {"files": 150000, "mb": 1000}, "room": {"mb": 1000, "alarm_mb": 700},
                  "generated": {"mb": 1000, "alarm_mb": 700}}


def names_used(lib):
    used = set(lib.shelves().by_name)
    for _k, e in lib.operations():
        if e.get("op") == "add-shelf" and e.get("shelf"):
            used.add(e["shelf"])
        for key in ("into",):
            v = e.get(key)
            if isinstance(v, list) and e.get("op") in ("split", "merge"):
                used.update(v)
    return used


class AddShelf(engine.Operation):
    op = "add-shelf"
    steps = ("done",)

    def plan(self, a):
        lib = self.lib
        name = a.name
        if not re.match(r"^[a-z0-9][a-z0-9.-]*$", name or ""):
            raise common.LibraryError("--name: lower-case letters, digits, '.', '-'")
        if name in names_used(lib):
            raise common.LibraryError(f"the name {name} was used before (shelves.yaml or the log); names are never "
                                      "reused")
        kind = a.kind
        if kind not in ("stacks", "room", "front", "generated"):
            raise common.LibraryError("--kind: stacks, room, front or generated")
        entry = {"name": name, "kind": kind}
        if kind in ("stacks", "room"):
            if not a.topic:
                raise common.LibraryError(f"a {kind} shelf needs --topic")
            entry["topic"] = a.topic
        entry["holds"] = a.holds or ""
        if not entry["holds"].strip():
            raise common.LibraryError("say what belongs there (--holds)")
        if kind == "room":
            if a.rule == "shared":
                entry["rule"] = "shared"
            elif a.rule:
                frm, _, to = a.rule.partition(":")
                entry["rule"] = {k: v for k, v in (("from", frm), ("to", to)) if v}
            else:
                raise common.LibraryError("a room needs --rule FROM:TO (either side may be empty) or --rule shared")
            if a.base:
                entry["base"] = a.base
        if kind == "generated":
            entry["serves"] = f"/{name}/"
            entry["from"] = a.source or ("catalog" if name == "records" else "rooms")
        lim = dict(DEFAULT_LIMITS.get(kind) or {})
        for k, v in (("mb", a.limit_mb), ("files", a.limit_files), ("alarm_mb", a.alarm_mb)):
            if v is not None:
                lim[k] = v
        if lim:
            entry["limit"] = lim
        entry["status"] = "planned"
        # the new list must still check (front-desk names, rules, one shared room per topic ...)
        import os
        import shutil
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copyfile(os.path.join(lib.catalog, "shelves.yaml"), os.path.join(tmp, "shelves.yaml"))
            shelfedit.append_shelf(tmp, entry)
            probs = core.Shelves(os.path.join(tmp, "shelves.yaml")).problems
            probs = [p for p in probs if name in p[2]]
            if probs:
                raise common.LibraryError("; ".join(m for _c, _w, m in probs))
            if kind == "room":
                # a new room must not take records from other rooms by itself: that is a split (safe order)
                for f in ("pins.yaml", "log.jsonl"):
                    if os.path.isfile(os.path.join(lib.catalog, f)):
                        shutil.copyfile(os.path.join(lib.catalog, f), os.path.join(tmp, f))
                lib.build_catalog(tmp)
                before, after = lib.cards(), lib.cards(tmp)
                took = [k for k, c in after.items() if c.get("room") == name and (before.get(k) or {}).get("room")]
                if took:
                    raise common.LibraryError(f"the rule would put {len(took)} records of other rooms in {name} "
                                              f"(e.g. {took[0]}): split the room they are in instead "
                                              "(library split), so they move by the safe order")
        return {"shelf": name, "kind": kind, "entry": entry}

    def describe(self, state):
        return "append the shelf to shelves.yaml with status planned and commit the catalog"

    def step(self, state):
        if not shelfedit.get_shelf(self.lib.catalog, self.e["shelf"]):
            shelfedit.append_shelf(self.lib.catalog, self.e["entry"])
        return Done()

    def after_done(self):
        self.lib.build_catalog()
        self.lib.commit_catalog(f"library: shelf {self.e['shelf']} added")

    def undo_steps(self, reached):
        return [("shelf-removed", self.remove)]

    def remove(self):
        s = shelfedit.get_shelf(self.lib.catalog, self.e["shelf"])
        if s is None:
            return Done()
        if s.get("status") == "planned":
            shelfedit.remove_last_shelf(self.lib.catalog, self.e["shelf"])
            self.lib.build_catalog()
            return Done(removed=True)
        shelfedit.set_field(self.lib.catalog, self.e["shelf"], "status", "retired")
        self.lib.build_catalog()
        return Done(retired=True)


def open_shelf(lib, name, apply):
    s = shelfedit.get_shelf(lib.catalog, name)
    if not s:
        raise common.LibraryError(f"no shelf {name}")
    if s.get("status") != "planned":
        raise common.LibraryError(f"{name} is {s.get('status')}, not planned")
    lib.refuse_if_open()
    line = engine.one_line(lib, {"op": "add-shelf", "shelf": name, "opened": True, "state": "done"}, apply,
                           f"set {name} open")
    if line:
        shelfedit.set_field(lib.catalog, name, "status", "open")
        lib.build_catalog()
        lib.commit_catalog(f"library: shelf {name} open")
        print(f"{name} is open")
    return 0
