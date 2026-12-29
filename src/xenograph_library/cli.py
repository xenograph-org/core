"""The `library` command: one entry point for the toolkit.

  library [--repo DIR] <command> [options]

The data repository is DIR (default: the current folder). Commands that read records take `--data PATH`: PATH may be
a repository (a folder with data/ in it), which then also becomes the repository, or a record folder itself, as the
moved scripts always accepted (`--data docs/templates`). Everything after the command goes to the script unchanged;
`library <command> --help` shows its options.
"""
import os
import sys

from xenograph_library import __version__, scripts

# command words -> (toolkit script, one line of help). Only commands that exist are listed; the librarian commands
# (docs/librarian.md) are in librarian/cli.py.
SCRIPTS = {
    ("validate",): ("validate/validate.py", "check records: schema, references, wording, privacy (exit 1 on errors)"),
    ("tidy",): ("build/tidy.py", "sort timelines and refresh generated counts (--check: report only)"),
    ("privacy",): ("validate/privacy.py", "the privacy check alone, over the repository's records and public text"),
    ("build", "tables"): ("build/build.py", "SQLite and Parquet tables from the records"),
    ("build", "site"): ("site/build_site.py", "the website, or one reading room of it (--split-index, --part)"),
    ("check-site",): ("site/check_site.py", "the site checks (--changed-since REF for the pages of changed records)"),
    ("compare-builds",): ("site/compare_builds.py", "compare two built sites file by file (A B [--show N])"),
    ("split", "partition"): ("split/partition.py", "place records in reading rooms; measure and report part sizes"),
    ("split", "build-trial"): ("split/build_trial.py", "build a trial of several rooms and a front door"),
    ("split", "check-trial"): ("split/check_trial.py", "check a trial build the way readers meet it"),
    ("split", "serve"): ("split/serve_pages.py", "serve built rooms the way GitHub Pages does (local testing)"),
}
OTHER = {
    ("catalog", "build"): "write the catalog: cards, address index and summary, from the shelf list and the stacks",
    ("catalog", "check"): "check a catalog (and, with --stacks, that it matches the records)",
    ("version",): "print the toolkit version",
}
from xenograph_library.librarian.cli import COMMANDS as LIBRARIAN  # noqa: E402

for _w, _h in LIBRARIAN.items():
    OTHER[(_w,)] = _h
TAKES_DATA = {("validate",), ("build", "tables"), ("build", "site"), ("check-site",), ("split", "partition")}
RECORD_FOLDERS = ("reports", "documents", "events", "people", "analyses")


def usage():
    lines = [f"library {__version__}: the Xenograph library toolkit", "",
             "usage: library [--repo DIR] <command> [options]", "", "commands:"]
    for words, (_s, h) in list(SCRIPTS.items()):
        lines.append(f"  {' '.join(words):<22}{h}")
    for words, h in OTHER.items():
        lines.append(f"  {' '.join(words):<22}{h}")
    lines += ["", "--repo DIR: the data repository (default: the current folder).",
              "--data PATH (validate, build tables, build site, check-site, split partition): a repository or a",
              "record folder. `library <command> --help` shows a command's options."]
    return "\n".join(lines)


def _match(argv):
    for table in (SCRIPTS, OTHER):
        for words in sorted(table, key=len, reverse=True):
            if tuple(argv[:len(words)]) == words:
                return words
    return None


def _is_repository(d):
    return os.path.isdir(os.path.join(d, "data")) and not any(
        os.path.isdir(os.path.join(d, f)) for f in RECORD_FOLDERS)


def resolve_data(args, repo):
    """`--data PATH` with PATH a repository: the repository becomes PATH (unless --repo was given) and the
    script gets PATH/data. Returns (args, repo)."""
    out = list(args)
    for i, a in enumerate(out):
        val = None
        if a == "--data" and i + 1 < len(out):
            val, at = out[i + 1], i + 1
        elif a.startswith("--data="):
            val, at = a.split("=", 1)[1], i
        if val is None or not _is_repository(val):
            continue
        data = os.path.join(os.path.abspath(val), "data")
        out[at] = data if at != i else "--data=" + data
        if repo is None:
            repo = val
        break
    return out, repo


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    repo = None
    while argv and argv[0].startswith("--repo"):
        if argv[0] == "--repo" and len(argv) > 1:
            repo, argv = argv[1], argv[2:]
        elif argv[0].startswith("--repo="):
            repo, argv = argv[0].split("=", 1)[1], argv[1:]
        else:
            break
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(usage())
        return 0 if argv else 2
    if argv[0] in ("--version", "-V"):
        argv = ["version"]
    words = _match(argv)
    if words is None:
        print(f"library: unknown command '{' '.join(argv[:2])}' (library --help lists the commands)", file=sys.stderr)
        return 2
    rest = argv[len(words):]
    if words == ("version",):
        print(__version__)
        return 0
    if words in TAKES_DATA:
        rest, repo = resolve_data(rest, repo)
    if repo is not None and not os.path.isdir(repo):
        print(f"library: --repo {repo}: no such folder", file=sys.stderr)
        return 2
    scripts.set_repo(repo or os.getcwd())
    if words[0] == "catalog":
        from xenograph_library.catalog import cli as catalog_cli
        return catalog_cli.main(words[1], rest)
    if len(words) == 1 and words[0] in LIBRARIAN:
        from xenograph_library.librarian import cli as librarian_cli
        return librarian_cli.main(words[0], rest)
    return scripts.run(SCRIPTS[words][0], rest)


if __name__ == "__main__":
    sys.exit(main())
