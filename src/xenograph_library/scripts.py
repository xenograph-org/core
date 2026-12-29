"""Running and loading the toolkit's modules.

The validator, the builders and the split tools were moved here from the archive repository as they were: each is
still a script with its own options. `run()` runs one exactly as `python <script>` would (its own `__main__`, its own
folder first on sys.path, worker processes included); `load()` imports one by file path for code that calls its
functions (the catalog uses the record loader and the partition rule).

Both take the data repository from XENO_DATA_REPO, which the `library` command sets.
"""
import importlib.util
import os
import runpy
import sys

CORE = os.path.dirname(os.path.abspath(__file__))
DATA_ENV = "XENO_DATA_REPO"


def path(rel):
    return os.path.join(CORE, *rel.split("/"))


def set_repo(repo):
    os.environ[DATA_ENV] = os.path.abspath(repo)


def run(rel, argv):
    """Run toolkit script `rel` (e.g. 'validate/validate.py') with arguments `argv`; returns its exit code."""
    script = path(rel)
    old_argv, old_path = sys.argv[:], sys.path[:]
    sys.argv = [script] + list(argv)
    sys.path.insert(0, os.path.dirname(script))
    try:
        runpy.run_path(script, run_name="__main__")
        return 0
    except SystemExit as e:
        if e.code is None:
            return 0
        if isinstance(e.code, int):
            return e.code
        print(e.code, file=sys.stderr)
        return 1
    finally:
        sys.argv, sys.path[:] = old_argv, old_path


_loaded = {}


def load(rel):
    """Import toolkit module `rel` by file path, once per process."""
    if rel not in _loaded:
        name = "xenograph_library_" + rel.replace("/", "_").rsplit(".", 1)[0]
        spec = importlib.util.spec_from_file_location(name, path(rel))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        _loaded[rel] = mod
    return _loaded[rel]
