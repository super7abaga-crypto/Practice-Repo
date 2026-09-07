"""
POS Terminal (console-based)
-----------------------------
A simple point-of-sale system with:
- Product inventory (loaded/saved as JSON)
- Cart management (add, remove, update quantity)
- Discounts (percentage or flat)
- Tax calculation
- Checkout with receipt generation (printed + saved to file)
- Sales log (appends every completed sale to sales_log.json)

Run with: python pos_terminal.py
"""

import json
import os
import uuid
from datetime import datetime

INVENTORY_FILE = "inventory.json"
SALES_LOG_FILE = "sales_log.json"
RECEIPTS_DIR = "receipts"
TAX_RATE = 0.075  # 7.5% — change to whatever applies to you

# ---------- Data setup ----------

DEFAULT_INVENTORY = {
    "1001": {"name": "Bottled Water 50cl", "price": 200, "stock": 100},
    "1002": {"name": "Meat Pie", "price": 800, "stock": 40},
    "1003": {"name": "Instant Noodles", "price": 350, "stock": 60},
    "1004": {"name": "Rice 5kg", "price": 6500, "stock": 15},
    "1005": {"name": "Cooking Oil 1L", "price": 2200, "stock": 25},
}

def load_inventory():
    if not os.path.exists(INVENTORY_FILE):
        save_inventory(DEFAULT_INVENTORY)
        return json.loads(json.dumps(DEFAULT_INVENTORY))
    with open(INVENTORY_FILE, "r") as f:
        return json.load(f)

def save_inventory(inventory):
    with open(INVENTORY_FILE, "w") as f:
        json.dump(inventory, f, indent=2)

def log_sale(receipt):
    sales = []
    if os.path.exists(SALES_LOG_FILE):
        with open(SALES_LOG_FILE, "r") as f:
            try:
                sales = json.load(f)
            except json.JSONDecodeError:
                sales = []
    sales.append(receipt)
    with open(SALES_LOG_FILE, "w") as f:
        json.dump(sales, f, indent=2)

# ---------- Core POS logic ----------

class Cart:
    def __init__(self):
        self.items = {}  # sku -> {"name", "price", "qty"}
        self.discount_type = None  # "percent" or "flat"
        self.discount_value = 0

    def add_item(self, sku, product, qty):
        if sku in self.items:
            self.items[sku]["qty"] += qty
        else:
            self.items[sku] = {
                "name": product["name"],
                "price": product["price"],
                "qty": qty,
            }

    def remove_item(self, sku):
        if sku in self.items:
            del self.items[sku]
            return True
        return False

    def update_qty(self, sku, qty):
        if sku in self.items:
            if qty <= 0:
                self.remove_item(sku)
            else:
                self.items[sku]["qty"] = qty
            return True
        return False

    def subtotal(self):
        return sum(item["price"] * item["qty"] for item in self.items.values())

    def discount_amount(self):
        sub = self.subtotal()
        if self.discount_type == "percent":
            return sub * (self.discount_value / 100)
        elif self.discount_type == "flat":
            return min(self.discount_value, sub)
        return 0

    def tax_amount(self):
        return (self.subtotal() - self.discount_amount()) * TAX_RATE

    def total(self):
        return self.subtotal() - self.discount_amount() + self.tax_amount()

    def is_empty(self):
        return len(self.items) == 0

    def clear(self):
        self.items = {}
        self.discount_type = None
        self.discount_value = 0

# ---------- Display helpers ----------

def money(amount):
    return f"₦{amount:,.2f}"


def print_divider(char="-", width=42):
    print(char * width)


def show_inventory(inventory):
    print_divider("=")
    print(f"{'SKU':<6}{'ITEM':<22}{'PRICE':<10}{'STOCK'}")
    print_divider()
    for sku, p in inventory.items():
        print(f"{sku:<6}{p['name']:<22}{money(p['price']):<10}{p['stock']}")
    print_divider("=")

def show_cart(cart):
    if cart.is_empty():
        print("\nCart is empty.\n")
        return
    print_divider("=")
    print(f"{'SKU':<6}{'ITEM':<20}{'QTY':<6}{'PRICE':<10}{'LINE TOTAL'}")
    print_divider()
    for sku, item in cart.items.items():
        line_total = item["price"] * item["qty"]
        print(f"{sku:<6}{item['name']:<20}{item['qty']:<6}{money(item['price']):<10}{money(line_total)}")
    print_divider()
    print(f"{'Subtotal:':>42}")
    print(f"{money(cart.subtotal()):>42}")
    if cart.discount_value:
        print(f"{'Discount:':>32} -{money(cart.discount_amount())}")
    print(f"{'Tax (' + str(TAX_RATE*100) + '%):':>32} {money(cart.tax_amount())}")
    print_divider("=")
    print(f"{'TOTAL:':>32} {money(cart.total())}")
    print_divider("=")

# ---------- Checkout / Receipt ----------

def checkout(cart, inventory):
    if cart.is_empty():
        print("\nCart is empty — nothing to check out.\n")
        return

    show_cart(cart)
    confirm = input("\nConfirm sale? (y/n): ").strip().lower()
    if confirm != "y":
        print("Sale cancelled.\n")
        return

    amount_due = round(cart.total(), 2)
    while True:
        try:
            paid = float(input(f"Amount received ({money(amount_due)} due): ₦"))
            if paid < amount_due:
                print("Insufficient amount. Try again.")
                continue
            break
        except ValueError:
            print("Enter a valid number.")

    change = round(paid - amount_due, 2)

    # Deduct stock
    for sku, item in cart.items.items():
        inventory[sku]["stock"] -= item["qty"]
    save_inventory(inventory)

    receipt = build_receipt(cart, paid, change)
    save_receipt(receipt)
    log_sale(receipt)
    print_receipt(receipt)

    cart.clear()

def build_receipt(cart, paid, change):
    return {
        "receipt_id": str(uuid.uuid4())[:8].upper(),
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "items": cart.items,
        "subtotal": round(cart.subtotal(), 2),
        "discount_type": cart.discount_type,
        "discount_value": cart.discount_value,
        "discount_amount": round(cart.discount_amount(), 2),
        "tax_rate": TAX_RATE,
        "tax_amount": round(cart.tax_amount(), 2),
        "total": round(cart.total(), 2),
        "amount_paid": paid,
        "change": change,
    }

def save_receipt(receipt):
    os.makedirs(RECEIPTS_DIR, exist_ok=True)
    path = os.path.join(RECEIPTS_DIR, f"receipt_{receipt['receipt_id']}.json")
    with open(path, "w") as f:
        json.dump(receipt, f, indent=2)

def print_receipt(receipt):
    print("\n")
    print_divider("=")
    print("             SALES RECEIPT")
    print_divider("=")
    print(f"Receipt #: {receipt['receipt_id']}")
    print(f"Date:      {receipt['timestamp']}")
    print_divider()
    for item in receipt["items"].values():
        line_total = item["price"] * item["qty"]
        print(f"{item['name'][:20]:<20} x{item['qty']:<3} {money(line_total):>15}")
    print_divider()
    print(f"{'Subtotal:':>25} {money(receipt['subtotal']):>15}")
    if receipt["discount_amount"]:
        print(f"{'Discount:':>25} -{money(receipt['discount_amount']):>14}")
    print(f"{'Tax:':>25} {money(receipt['tax_amount']):>15}")
    print(f"{'TOTAL:':>25} {money(receipt['total']):>15}")
    print(f"{'Paid:':>25} {money(receipt['amount_paid']):>15}")
    print(f"{'Change:':>25} {money(receipt['change']):>15}")
    print_divider("=")
    print("         Thank you for your purchase!")
    print_divider("=")
    print(f"(Saved to {RECEIPTS_DIR}/receipt_{receipt['receipt_id']}.json)\n")

# ---------- Main menu loop ----------

def main():
    inventory = load_inventory()
    cart = Cart()

    menu = """
========== POS TERMINAL ==========
1. View Inventory
2. Add Item to Cart
3. Remove Item from Cart
4. Update Item Quantity
5. View Cart
6. Apply Discount
7. Checkout
8. Clear Cart
0. Exit
===================================
"""

    while True:
        print(menu)
        choice = input("Select an option: ").strip()

        if choice == "1":
            show_inventory(inventory)

        elif choice == "2":
            show_inventory(inventory)
            sku = input("Enter SKU to add: ").strip()
            if sku not in inventory:
                print("Invalid SKU.\n")
                continue
            try:
                qty = int(input("Quantity: "))
            except ValueError:
                print("Enter a valid whole number.\n")
                continue
            if qty <= 0:
                print("Quantity must be positive.\n")
                continue
            if qty > inventory[sku]["stock"]:
                print(f"Only {inventory[sku]['stock']} in stock.\n")
                continue
            cart.add_item(sku, inventory[sku], qty)
            print(f"Added {qty} x {inventory[sku]['name']} to cart.\n")

        elif choice == "3":
            show_cart(cart)
            sku = input("Enter SKU to remove: ").strip()
            if cart.remove_item(sku):
                print("Item removed.\n")
            else:
                print("Item not in cart.\n")

        elif choice == "4":
            show_cart(cart)
            sku = input("Enter SKU to update: ").strip()
            try:
                qty = int(input("New quantity: "))
            except ValueError:
                print("Enter a valid whole number.\n")
                continue
            if cart.update_qty(sku, qty):
                print("Quantity updated.\n")
            else:
                print("Item not in cart.\n")

        elif choice == "5":
            show_cart(cart)

        elif choice == "6":
            dtype = input("Discount type — (p)ercent or (f)lat: ").strip().lower()
            try:
                value = float(input("Discount value: "))
            except ValueError:
                print("Enter a valid number.\n")
                continue
            if dtype == "p":
                cart.discount_type = "percent"
                cart.discount_value = value
            elif dtype == "f":
                cart.discount_type = "flat"
                cart.discount_value = value
            else:
                print("Invalid discount type.\n")
                continue
            print("Discount applied.\n")

        elif choice == "7":
            checkout(cart, inventory)

        elif choice == "8":
            cart.clear()
            print("Cart cleared.\n")

        elif choice == "0":
            print("Thanks For Coming, Do Come Again. Goodbye!")
            break

        else:
            print("Invalid option, try again.\n")

if __name__ == "__main__":
    main()
