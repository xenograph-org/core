"""edition (a combined release: editions/<NAME>.json and a catalog tag) and checkout (an edition's shelves, at the
commits it records, in one working folder; read-only)."""
import os
import re
import shutil

from xenograph_library import __version__
from xenograph_library.librarian import common, engine


def edition(lib, name, apply, rooms=None):
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", name or ""):
        raise common.LibraryError("--name: letters, digits, '.', '_', '-'")
    lib.refuse_if_open()
    if not common.is_git_top(lib.catalog):
        raise common.LibraryError("the catalog must be a git checkout (the edition is a tag of it)")
    path = os.path.join(lib.catalog, "editions", f"{name}.json")
    if os.path.exists(path) or common.git(lib.catalog, "rev-parse", "--verify", "--quiet", f"refs/tags/{name}",
                                          check=False):
        raise common.LibraryError(f"edition {name} exists")
    if common.git(lib.catalog, "status", "--porcelain"):
        raise common.LibraryError("the catalog has uncommitted changes")
    shelves = {}
    for s in lib.shelves().list:
        nm, kind = s.get("name"), s.get("kind")
        if kind == "stacks":
            p = lib.stacks.get(nm)
            if p:
                shelves[nm] = {"kind": kind, "commit": common.git(p, "rev-parse", "HEAD"),
                               "repository": s.get("repository")}
            elif s.get("status") in ("open", "full"):
                raise common.LibraryError(f"give the stacks {nm} (--stacks {nm}=PATH): an edition names its commit")
        elif kind in ("room", "generated", "front") and s.get("status") in ("open", "full"):
            d = lib.sites.site_dir(common.FRONT if kind == "front" else nm) if lib.sites.where else None
            ent = {"kind": kind, "repository": s.get("repository")}
            if d and os.path.isdir(d):
                if common.is_git_top(d):
                    ent["commit"] = common.git(d, "rev-parse", "HEAD")
                else:
                    ent["content"] = common.sha1_text(common.tree_digest(d))
            shelves[nm] = ent
    doc = {"edition": name, "date": common.today(), "core": __version__,
           "catalog": common.git(lib.catalog, "rev-parse", "HEAD"), "shelves": shelves}
    if not apply:
        print(f"dry run: would write editions/{name}.json and tag the catalog {name}:")
        print(common.json.dumps(doc, indent=1))
        return 0
    common.dump_json(path, doc)
    line = lib.append({"op": "edition", "name": name, "state": "done"}, f"library: edition {name}")
    common.git(lib.catalog, "tag", name)
    print(f"edition {name}: editions/{name}.json, catalog tag {name} (log {line['n']}); publish: push the catalog "
          f"and the tag (git push origin main {name})")
    return 0


def undo_edition(lib, n, apply):
    e = lib.operation(n)
    name = e.get("name")
    if e.get("state") == "undone":
        print(f"edition {name} is already undone")
        return 0
    if not apply:
        print(f"dry run: delete the tag {name} and editions/{name}.json (only before they are published)")
        return 0
    common.git(lib.catalog, "tag", "-d", name, check=False)
    p = os.path.join(lib.catalog, "editions", f"{name}.json")
    if os.path.isfile(p):
        os.remove(p)
    lib.append({"ref": n, "state": "undone"}, f"library: edition {name} removed")
    print(f"edition {name} removed (a published edition is permanent: do not undo it after the push)")
    return 0


def checkout(lib, out, edition_name=None, shelves=None):
    """The catalog (at the edition's tag), the stacks at their recorded commits, and a note of the core version."""
    if os.path.exists(out) and os.listdir(out):
        raise common.LibraryError(f"{out} is not empty")
    os.makedirs(out, exist_ok=True)
    if edition_name:
        doc = common.load_json(os.path.join(lib.catalog, "editions", f"{edition_name}.json"))
        if doc is None:
            raise common.LibraryError(f"no edition {edition_name}")
        cat_ref = edition_name
    else:
        doc = {"core": __version__, "catalog": common.git(lib.catalog, "rev-parse", "HEAD") if common.is_git_top(
            lib.catalog) else None, "shelves": {nm: {"kind": "stacks", "commit": common.git(p, "rev-parse", "HEAD")}
                                                for nm, p in lib.stacks.items()}}
        cat_ref = doc["catalog"]
    want = set(shelves or [])
    cat_out = os.path.join(out, "catalog")
    if common.is_git_top(lib.catalog):
        common.git(os.path.dirname(cat_out) or ".", "clone", "-q", "--no-checkout", lib.catalog, cat_out)
        common.git(cat_out, "checkout", "-q", cat_ref)
    else:
        shutil.copytree(lib.catalog, cat_out)
    got = {"catalog": cat_ref}
    for nm, ent in sorted((doc.get("shelves") or {}).items()):
        if ent.get("kind") != "stacks" or (want and nm not in want):
            continue
        src = lib.stacks.get(nm) or ent.get("repository")
        if not src:
            raise common.LibraryError(f"stacks {nm}: no checkout (--stacks) and no repository address")
        dst = os.path.join(out, "stacks", nm)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        common.git(os.path.dirname(dst), "clone", "-q", "--no-checkout", src, dst)
        common.git(dst, "checkout", "-q", ent["commit"])
        got[nm] = ent["commit"]
    with open(os.path.join(out, "CORE.txt"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"xenograph-library {doc.get('core')}\n"
                 f'pip install "xenograph-library @ git+https://github.com/xenograph-org/core@v{doc.get("core")}"\n')
    print("checked out: " + ", ".join(f"{k} @ {str(v)[:12]}" for k, v in got.items()) + f" (core {doc.get('core')})")
    return 0


assert engine
