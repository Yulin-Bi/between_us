"""Chronological ordering helper for recalled personal chat quotes."""

from __future__ import annotations


def order_chat_quotes(items: list[dict]) -> bool:
    """After ranking and budgeting, order dated private quotes chronologically in place."""
    positions = [i for i, row in enumerate(items) if row.get("domain") == "personal_chat"]
    if len(positions) < 2 or not all(items[i].get("updated_at") for i in positions):
        return False
    ordered = sorted((items[i] for i in positions), key=lambda r: r["updated_at"])
    for i, row in zip(positions, ordered):
        items[i] = row
    return True
