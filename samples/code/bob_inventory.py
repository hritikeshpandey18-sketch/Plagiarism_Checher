# Inventory system - Bob, assignment 4
import csv
from dataclasses import dataclass

@dataclass
class Product:
    code: str
    title: str
    stock: int
    cost: float

def read_products(filename):
    """Loads products from a csv"""
    products = {}
    with open(filename, newline="") as f:
        for line in csv.DictReader(f):
            p = Product(line["sku"], line["name"], int(line["quantity"]), float(line["price"]))
            products[p.code] = p
    return products

def add_stock(products, code, qty):
    if code not in products:
        raise KeyError(f"no such product {code}")
    if qty <= 0:
        raise ValueError("qty has to be more than zero")
    products[code].stock += qty
    return products[code].stock

def sell_product(products, code, qty):
    p = products.get(code)
    if p is None:
        raise KeyError(f"no such product {code}")
    if qty > p.stock:
        raise ValueError(f"just {p.stock} remaining")
    p.stock -= qty
    return qty * p.cost

def needs_reorder(products, limit=5):
    out = [p for p in products.values() if p.stock < limit]
    out.sort(key=lambda p: p.stock)
    return out

def inventory_worth(products):
    s = 0.0
    for p in products.values():
        s += p.stock * p.cost
    return round(s, 2)
