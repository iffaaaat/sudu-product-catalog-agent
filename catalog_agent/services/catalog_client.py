"""Safe wrapper around the third-party CatalogService.

Works around the contract-test findings instead of trusting the vendor:
  - get_product() returns the service's internal dict  -> we deep-copy
  - codes carry stray whitespace ('CBL-PVC-25 ')        -> we strip
  - category strings are inconsistent ('Electricals')   -> we merge for display
  - ids typed by a model may differ in case/whitespace -> forgiving lookup
"""

from __future__ import annotations

import copy
from typing import Any

from catalog import CatalogService, ProductNotFound

# Display-only category merge (data finding: 'Electrical' vs 'Electricals').
_CATEGORY_ALIASES = {"Electricals": "Electrical"}


class CatalogClient:
    def __init__(self, service: CatalogService | None = None):
        self._svc = service or CatalogService()
        self._ids_ci = {r["id"].upper(): r["id"] for r in self._svc.all_products()}

    def resolve_id(self, product_id: str) -> str | None:
        """Canonical id for ' p-0007 ' -> 'P-0007', or None if unknown."""
        return self._ids_ci.get(str(product_id).strip().upper())

    def get_product(self, product_id: str) -> dict[str, Any]:
        """A private copy of one product. Raises ProductNotFound."""
        canonical = self.resolve_id(product_id)
        if canonical is None:
            raise ProductNotFound(product_id)
        row = copy.deepcopy(self._svc.get_product(canonical))
        row["code"] = row["code"].strip()
        return row

    def categories(self) -> list[str]:
        cats = {_CATEGORY_ALIASES.get(c, c) for c in self._svc.list_categories()}
        return sorted(cats)
