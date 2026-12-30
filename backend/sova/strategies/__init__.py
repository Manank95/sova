"""Strategies, one folder each (sova/execution/manifest.py describes the format).

`sova.strategies.<key>` is the same import whether a strategy comes with Sova or from a private
folder: `_Folders` finds each one in the folder its manifest was read from, and nowhere else, so
a folder that was refused is never imported. Importing this package imports every strategy,
which registers its class with `sova.execution.registry.STRATEGIES`; one that fails is left out
and reported (`manifest.faults`), and the others still load."""

import importlib
import sys
from importlib.abc import MetaPathFinder as _Finder
from importlib.util import spec_from_file_location as _spec

from sova.execution import manifest as _manifest
from sova.execution.registry import STRATEGIES as _classes


class _Folders(_Finder):
    def find_spec(self, fullname, path=None, target=None):  # noqa: ARG002
        parent, _, key = fullname.rpartition(".")
        found = _manifest.manifests().get(key) if parent == __name__ else None
        if found is None:
            return None
        return _spec(
            fullname,
            found.folder / "__init__.py",
            submodule_search_locations=[str(found.folder)],
        )


sys.meta_path[:] = [f for f in sys.meta_path if type(f).__name__ != "_Folders"]  # a reload
sys.meta_path.insert(0, _Folders())
__all__: list[str] = []

for _key in _manifest.manifests():
    try:
        importlib.import_module(f"{__name__}.{_key}")
        if _key not in _classes:
            raise ImportError(f'no class with key = "{_key}" is registered')
    except (Exception, SystemExit) as _exc:  # noqa: BLE001 - one must not stop the others
        _classes.pop(_key, None)  # registered before it failed: half a strategy is none
        _manifest.fault(_key, f"its code could not be loaded: {type(_exc).__name__}: {_exc}")
    else:
        __all__.append(_key)
