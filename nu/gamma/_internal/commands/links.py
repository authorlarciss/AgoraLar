"""CLI: кто ссылается на объект."""

from __future__ import annotations

import argparse
import json
import sys

from axislar_core.contracts import EntityId, IReferenceIndex

from nu.psi.product import Product


async def run_links(args: argparse.Namespace, product: Product) -> int:
    storage = product.core.storage
    if not isinstance(storage, IReferenceIndex):
        print(
            f"error: хранилище {product.store!r} не умеет обход ссылок "
            "(нет Capability.TRAVERSE_REFERENCES)",
            file=sys.stderr,
        )
        return 2
    incoming = await storage.references_to(
        EntityId(args.id), args.axis or None, include_deleted=args.include_deleted
    )
    if args.json:
        print(json.dumps([link.model_dump() for link in incoming], ensure_ascii=False, indent=2))
    else:
        print(f"# total={len(incoming)}")
        for link in incoming:
            print(f"{link.axis} <- {link.entity_id}")
    return 0
