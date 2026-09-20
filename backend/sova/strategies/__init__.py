"""Strategy modules. Importing this package registers every strategy with
`sova.execution.registry.STRATEGIES`.

Modules are discovered automatically (any `sova.strategies.<name>` module not
starting with an underscore), so adding a strategy is adding a file — no shared
import list to collide on when several people work in parallel."""

import importlib
import pkgutil

__all__: list[str] = []

for _info in pkgutil.iter_modules(__path__):
    if _info.name.startswith("_"):
        continue
    importlib.import_module(f"{__name__}.{_info.name}")
    __all__.append(_info.name)
