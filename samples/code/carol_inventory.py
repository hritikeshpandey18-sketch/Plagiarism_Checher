"""Inventory manager (Carol)."""
import csv


class Inventory:
    def __init__(self):
        self.stock = {}
        self.prices = {}
        self.names = {}

    @classmethod
    def from_csv(cls, path):
        inv = cls()
        with open(path, newline="") as fh:
            reader = csv.reader(fh)
            next(reader)  # header
            for sku, name, qty, price in reader:
                inv.names[sku] = name
                inv.stock[sku] = int(qty)
                inv.prices[sku] = float(price)
        return inv

    def _require(self, sku):
        if sku not in self.stock:
            raise KeyError(sku)

    def restock(self, sku, n):
        self._require(sku)
        assert n > 0, "restock needs a positive number"
        self.stock[sku] = self.stock[sku] + n
        return self.stock[sku]

    def sell(self, sku, n):
        self._require(sku)
        available = self.stock[sku]
        if n > available:
            raise ValueError("not enough stock")
        self.stock[sku] = available - n
        return self.prices[sku] * n

    def low(self, below=5):
        skus = sorted(self.stock, key=self.stock.get)
        return [s for s in skus if self.stock[s] < below]

    def value(self):
        return round(sum(self.stock[s] * self.prices[s] for s in self.stock), 2)
