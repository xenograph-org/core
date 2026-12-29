"""Running an operation step by step (docs/librarian.md: the safe order, picking up, undoing).

An operation is a class with:
  op               the log's op word
  steps            the states it passes, in order (a subset of started, copied, published, flipped, forwarded, done)
  plan(args)       the first log line's fields for a new operation (and checks that refuse it)
  describe(state)  one line: what reaching that state does
  step(state)      does the work to reach the state (idempotent) and returns Done(fields) or Wait(what to publish)
  holds(state)     the postcondition of a logged state: (True, "") or (False, why)
  undo_steps(reached)  [(name, function returning Done or Wait)] that walk back from the reached state

Each finished step is written to the log before the next one starts. A Wait stops the run: it prints what to publish,
and `--resume N` re-runs the step, which then finds it published and goes on.
"""
import json

from xenograph_library.librarian import common
from xenograph_library.catalog import core

WAITING = 3          # exit code: stopped until something is published


class Done:
    def __init__(self, **fields):
        self.fields = fields


class Wait:
    """Stop until something is published. `publish` {site: staged folder} and `remove` [site] say it for machines
    too: the engine writes them to <work>/op-<n>/waiting.json."""

    def __init__(self, *lines, publish=None, remove=None):
        self.lines = lines
        self.publish = publish or {}
        self.remove = list(remove or [])


def note_wait(op, r):
    import os
    common.dump_json(os.path.join(op.lib.op_dir(op.n), "waiting.json"),
                     {"publish": r.publish, "remove": r.remove, "lines": list(r.lines)})


def clear_wait(op):
    import os
    p = os.path.join(op.lib.op_dir(op.n), "waiting.json")
    if os.path.isfile(p):
        os.remove(p)


class Operation:
    op = None
    steps = ("copied", "published", "flipped", "forwarded", "done")

    def __init__(self, lib, n=None, entry=None):
        self.lib = lib
        self.n = n
        self.e = entry or {}

    # to be written by each operation
    def plan(self, args):
        raise NotImplementedError

    def describe(self, state):
        return state

    def step(self, state):
        raise NotImplementedError

    def holds(self, state):
        return True, ""

    def undo_steps(self, reached):
        return []

    # helpers
    def refresh(self):
        self.e = self.lib.operation(self.n)
        return self.e


def say(*lines):
    for ln in lines:
        print(ln, flush=True)


def start(OpClass, lib, args, apply, until=None):
    """A new operation: refuse if one is open, plan it, then (with --apply) log `started` and run."""
    lib.refuse_if_open()
    op = OpClass(lib)
    first = {"op": OpClass.op, **op.plan(args), "state": "started"}
    if not apply:
        say(f"dry run (nothing written; add --apply to act): library {OpClass.op}",
            "log line: " + json.dumps(dict({"n": lib.next_n(), "date": common.today()}, **first), ensure_ascii=False))
        for s in OpClass.steps:
            say(f"  then {s}: {op.describe(s)}")
        return 0
    line = lib.append(first)
    op.n, op.e = line["n"], line
    say(f"operation {op.n} ({OpClass.op}) started")
    return advance(op, until)


def resume(OpClass, lib, n, apply, until=None):
    e = lib.operation(n)
    if e.get("op") != OpClass.op:
        raise common.LibraryError(f"operation {n} is a {e.get('op')}, not a {OpClass.op}")
    op = OpClass(lib, n, e)
    if e.get("state") in ("done", "undone"):
        say(f"operation {n} is {e['state']}: nothing to do")
        return 0
    if e.get("state") == "undoing":
        raise common.LibraryError(f"operation {n} is being undone: go on with `library {OpClass.op} --undo {n}`")
    lib.refuse_if_open(allow=n)
    if e.get("state") != "started":
        ok, why = op.holds(e["state"])
        if not ok:
            raise common.LibraryError(f"operation {n}: its last step ({e['state']}) no longer holds: {why}. "
                                      "Nothing was repeated; restore it or undo the operation.")
    if not apply:
        nxt = next_state(OpClass, e["state"])
        say(f"dry run: operation {n} is {e['state']}; next: {nxt}: {op.describe(nxt) if nxt else 'nothing'}")
        return 0
    return advance(op, until)


def next_state(OpClass, state):
    order = ("started",) + tuple(OpClass.steps)
    i = order.index(state) if state in order else -1
    return order[i + 1] if 0 <= i < len(order) - 1 else None


def advance(op, until=None):
    while True:
        e = op.refresh()
        nxt = next_state(type(op), e["state"])
        if nxt is None:
            say(f"operation {op.n} ({op.op}) is done")
            return 0
        r = op.step(nxt)
        if isinstance(r, Wait):
            note_wait(op, r)
            say(f"operation {op.n} ({op.op}) waits before '{nxt}'. Publish:", *("  " + ln for ln in r.lines),
                f"then run: library {op.op} --resume {op.n} --apply (add the same --catalog, --stacks, --sites)")
            return WAITING
        clear_wait(op)
        op.lib.append({"ref": op.n, "state": nxt, **r.fields})
        say(f"operation {op.n}: {nxt}")
        after = getattr(op, "after_" + nxt, None)
        if after:
            after()
        if until and nxt == until:
            say(f"operation {op.n} stopped after '{nxt}' (--until); go on with --resume {op.n}")
            return 0


def undo(OpClass, lib, n, apply):
    e = lib.operation(n)
    if e.get("op") != OpClass.op:
        raise common.LibraryError(f"operation {n} is a {e.get('op')}, not a {OpClass.op}")
    if e.get("state") == "undone":
        say(f"operation {n} is already undone")
        return 0
    if e.get("state") == "done" and OpClass.op not in ("add-shelf", "withdraw", "merge-ids", "edition"):
        raise common.LibraryError(f"operation {n} is done: it is not undone in place. Run the inverse operation "
                                  "(a move back, a merge for a split) as a new operation.")
    lib.refuse_if_open(allow=n)
    reached = e.get("reached") if e.get("state") == "undoing" else e.get("state")
    op = OpClass(lib, n, e)
    steps = op.undo_steps(reached)
    done_steps = set()
    for _k, line, _err in lib.log():
        if line and line.get("ref") == n and line.get("state") == "undoing" and line.get("step"):
            done_steps.add(line["step"])
    todo = [(name, fn) for name, fn in steps if name not in done_steps]
    if not apply:
        say(f"dry run: undo operation {n} (reached {reached}): " + (", ".join(k for k, _f in todo) or "log undone"))
        return 0
    if e.get("state") != "undoing":
        lib.append({"ref": n, "state": "undoing", "reached": reached, "step": None})
        e = lib.operation(n)
        op.e = e
    for name, fn in todo:
        r = fn()
        if isinstance(r, Wait):
            note_wait(op, r)
            say(f"undo of operation {n} waits before '{name}'. Publish:", *("  " + ln for ln in r.lines),
                f"then run: library {OpClass.op} --undo {n} --apply (with the same --catalog, --stacks, --sites)")
            return WAITING
        clear_wait(op)
        lib.append({"ref": n, "state": "undoing", "reached": reached, "step": name, **r.fields})
        e = lib.operation(n)
        say(f"undo of operation {n}: {name}")
    lib.append({"ref": n, "state": "undone"})
    after = getattr(op, "after_undone", None)
    if after:
        after()
    say(f"operation {n} ({OpClass.op}) is undone")
    return 0


def one_line(lib, entry, apply, what):
    """Operations of one line (inventory, edition, add-shelf --open): logged as done at once."""
    if not apply:
        say(f"dry run: {what}", "log line: " + json.dumps(dict({"n": lib.next_n(), "date": common.today()},
                                                                **entry), ensure_ascii=False))
        return None
    return lib.append(entry)


assert core.STEP_ORDER[0] == "started"
