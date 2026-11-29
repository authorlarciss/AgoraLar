"""Модуль CLI: артефакты."""

from __future__ import annotations

import argparse
import base64
import json
import sys
from collections.abc import Sequence

from axislar_core.contracts import (
    ArtifactRef,
)

from nu.gamma._internal.commands.common import (
    CliError,
    print_errors,
)
from nu.psi.product import Product

#: Размер куска при потоковой отдаче артефакта в CLI.
CLI_STREAM_CHUNK = 1 << 20


async def put_artifact(args: argparse.Namespace, product: Product) -> int:
    """Положить файл в хранилище артефактов потоком (ADR-0027); печатает адрес."""
    if not args.media_type:
        raise CliError("invalid artifact: media_type is required")
    try:
        size = args.file.stat().st_size
        with args.file.open("rb") as stream:
            written = await product.core.put_artifact_stream(stream, args.media_type, size=size)
    except OSError as error:
        raise CliError(f"cannot read {args.file}: {error}") from error

    if written.errors or written.ref is None:
        print_errors(written.errors)
        return 2
    print(f"{written.ref.content_hash} {written.ref.size}B (deduplicated by content)")
    return 0


async def get_artifact(args: argparse.Namespace, product: Product) -> int:
    """Отдать байты артефакта: потоком в файл или base64 в stdout."""
    stream = await product.core.open_artifact(args.hash)
    if stream is None:
        print(f"not found: {args.hash}", file=sys.stderr)
        return 1

    if args.out is None:
        # base64 в stdout — формат ответа, а не способ хранения: здесь байты
        # всё равно проходят через память.
        with stream:
            print(base64.b64encode(stream.read()).decode("ascii"))
        return 0

    args.out.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    try:
        with stream, args.out.open("wb") as target:
            while chunk := stream.read(CLI_STREAM_CHUNK):
                total += len(chunk)
                target.write(chunk)
    except OSError as error:
        raise CliError(f"cannot write {args.out}: {error}") from error
    print(f"{args.out} ({total}B)")
    return 0


async def collect_artifacts(args: argparse.Namespace, product: Product) -> int:
    """Сборка мусора: удалить артефакты, на которые никто не ссылается."""
    from nu.psi.contracts.beta import apply_artifact_gc, plan_artifact_gc

    plan = await plan_artifact_gc(product.core.storage)
    print(f"недостижимых артефактов: {plan.total_to_delete}, освободится: {plan.freed_bytes}B")
    for content_hash in plan.unreachable[:20]:
        print(f"  {content_hash}")
    if not args.apply:
        print("dry-run: ничего не удалено (--apply, чтобы удалить)")
        return 0
    plan, removed = await apply_artifact_gc(product.core.storage)
    print(f"удалено: {len(removed)}")
    return 0


async def remove_artifact(args: argparse.Namespace, product: Product) -> int:
    """Удалить артефакт, на который никто не ссылается."""
    errors = await product.core.delete_artifact(args.hash)
    if errors:
        print_errors(errors)
        return 2
    print(f"deleted {args.hash}")
    return 0


def render_artifacts(references: Sequence[ArtifactRef], as_json: bool) -> str:
    if as_json:
        return json.dumps(
            [
                {
                    "content_hash": reference.content_hash,
                    "media_type": reference.media_type,
                    "size": reference.size,
                }
                for reference in references
            ],
            ensure_ascii=False,
            indent=2,
        )
    if not references:
        return "<артефактов нет>"
    lines = [
        f"{reference.content_hash} {reference.media_type} {reference.size}B"
        for reference in references
    ]
    return "\n".join(lines)
