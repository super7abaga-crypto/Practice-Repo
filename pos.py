from datetime import datetime

products = {
    "1": {"name": "Rice", "price": 25000},
    "2": {"name": "Beans", "price": 18000},
    "3": {"name": "Cooking Oil", "price": 12000},
    "4": {"name": "Bread", "price": 1500},
    "5": {"name": "Milk", "price": 3000},
}

cart = []

def show_products():
    print("\n========== PRODUCTS ==========")
    for code, product in products.items():
        print(f"{code}. {product['name']:<20} ₦{product['price']:,.2f}")
    print("===============================")

def add_to_cart():
    while True:
        show_products()

        code = input("Enter product code (or 'done'): ").strip()

        if code.lower() == "done":
            break

        if code not in products:
            print("Invalid product code.")
            continue

        try:
            quantity = int(input("Enter quantity: "))

            if quantity <= 0:
                print("Quantity must be greater than 0.")
                continue

            product = products[code]

            cart.append({
                "name": product["name"],
                "price": product["price"],
                "quantity": quantity,
                "total": product["price"] * quantity
            })

            print(f"{quantity} x {product['name']} added to cart.")

        except ValueError:
            print("Please enter a valid quantity.")

def calculate_total():
    return sum(item["total"] for item in cart)

def print_receipt(amount_paid):
    total = calculate_total()
    change = amount_paid - total

    print("\n")
    print("================================")
    print("          MY POS STORE")
    print("================================")
    print(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    print("--------------------------------")

    for item in cart:
        print(
            f"{item['name']:<15} "
            f"{item['quantity']} x ₦{item['price']:,.2f}"
        )
        print(f"{'':15} ₦{item['total']:,.2f}")

    print("--------------------------------")
    print(f"{'TOTAL:':<20} ₦{total:,.2f}")
    print(f"{'PAID:':<20} ₦{amount_paid:,.2f}")
    print(f"{'CHANGE:':<20} ₦{change:,.2f}")
    print("================================")
    print("        THANK YOU!")
    print("================================")

def main():
    print("Welcome to My POS System")

    while True:
        cart.clear()

        add_to_cart()

        if not cart:
            print("No items were added.")
            continue

        total = calculate_total()

        print(f"\nTotal amount: ₦{total:,.2f}")

        while True:
            try:
                amount_paid = float(input("Enter amount paid: ₦"))

                if amount_paid < total:
                    print("Insufficient payment.")
                    continue

                break

            except ValueError:
                print("Please enter a valid amount.")

        print_receipt(amount_paid)

        again = input("\nStart another sale? (y/n): ").lower()

        if again != "y":
            print("POS system closed.")
            break
            
if __name__ == "__main__":
    main()