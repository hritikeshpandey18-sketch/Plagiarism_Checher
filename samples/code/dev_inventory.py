"""Dev's inventory: wrote the loader myself, borrowed the rest of the logic."""
import json


def load_inventory(path):
    with open(path) as f:
        data = json.load(f)
    return {entry["sku"]: entry for entry in data}


def restock(items, sku, amount):
    if sku not in items:
        raise KeyError(f"unknown item {sku}")
    if amount <= 0:
        raise ValueError("amount must be positive")
    items[sku]["quantity"] += amount
    return items[sku]["quantity"]


def report(items):
    for sku, entry in sorted(items.items()):
        print(f"{sku:10} {entry['name']:30} {entry['quantity']:5}")


def total_value(items):
    total = 0.0
    for item in items.values():
        total += item["quantity"] * item["price"]
    return round(total, 2)
