"""Assignment 4: a small inventory manager."""

import csv
from dataclasses import dataclass


@dataclass
class Item:
    sku: str
    name: str
    quantity: int
    price: float


def load_inventory(path):
    # Read every row of the CSV file into an Item.
    items = {}
    with open(path, newline="") as handle:
        for row in csv.DictReader(handle):
            item = Item(row["sku"], row["name"], int(row["quantity"]), float(row["price"]))
            items[item.sku] = item
    return items


def restock(items, sku, amount):
    if sku not in items:
        raise KeyError(f"unknown item {sku}")
    if amount <= 0:
        raise ValueError("amount must be positive")
    items[sku].quantity += amount
    return items[sku].quantity


def sell(items, sku, amount):
    item = items.get(sku)
    if item is None:
        raise KeyError(f"unknown item {sku}")
    if amount > item.quantity:
        raise ValueError(f"only {item.quantity} left")
    item.quantity -= amount
    return amount * item.price


def low_stock(items, threshold=5):
    # Items that should be reordered, the emptiest first.
    result = [item for item in items.values() if item.quantity < threshold]
    result.sort(key=lambda item: item.quantity)
    return result


def total_value(items):
    total = 0.0
    for item in items.values():
        total += item.quantity * item.price
    return round(total, 2)
