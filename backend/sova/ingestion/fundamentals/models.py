"""Re-export of the per-day fundamentals cache model.

The ORM class is defined in `sova.models.fundamentals` so that `import sova.models`
registers the table on `Base.metadata` (alembic autogenerate would otherwise propose
dropping `fundamentals_snapshots`); this module keeps the historical import path.
"""

from sova.models.fundamentals import FundamentalsSnapshot

__all__ = ["FundamentalsSnapshot"]
