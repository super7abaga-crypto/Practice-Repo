import json, os, sys, time

DATA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "campus_resource_data.json")  
LOW_STOCK = 3                            
resources = [
    {"id": "R001", "name": "Laptop", "category": "Electronics", "total": 10, "available": 10},
    {"id": "R002", "name": "Keyboard", "category": "Accessories", "total": 5, "available": 5},
    {"id": "R003", "name": "Headset", "category": "Accessories", "total": 3, "available": 3},
]
fellows = {"F001": "Ada", "F002": "John", "F003": "Grace"}
borrow_records = []  

def save():  
    if DATA_FILE:
        with open(DATA_FILE, "w") as f:
            json.dump({"resources": resources, "borrow_records": borrow_records}, f, indent=2)

def load():
    try:
        with open(DATA_FILE) as f:
            data = json.load(f)
        resources[:], borrow_records[:] = data["resources"], data["borrow_records"]
    except FileNotFoundError: pass  
    except (OSError, ValueError, KeyError):
        print("The saved data file could not be read; starting with the default data.")

def find_resource(resource_id):
    return next((r for r in resources if r["id"] == resource_id.strip().upper()), None)
def parse_quantity(text):  
    text = str(text).strip()
    return int(text) if text.isascii() and text.isdigit() and int(text) > 0 else None
def on_loan(resource_id, fellow_id=None):  
    return sum(b["qty"] for b in borrow_records if b["resource"] == resource_id and fellow_id in (None, b["fellow"]))

def add_resource(resource_id, name, category, total):  
    rid, name, category, units = resource_id.strip().upper(), name.strip(), category.strip(), parse_quantity(total)
    if not (rid and name and category):
        return False, "ID, name and category cannot be empty."
    if find_resource(rid):
        return False, f"Resource ID {rid} already exists. IDs must be unique."
    if units is None:
        return False, "Total units must be a positive whole number."
    resources.append({"id": rid, "name": name, "category": category, "total": units, "available": units})
    save()
    return True, f"Added {name} ({rid}) with {units} unit(s)."

def request(fellow_id, resource_id, quantity, returning):  
    fid, res, qty = fellow_id.strip().upper(), find_resource(resource_id), parse_quantity(quantity)
    if fid not in fellows:
        return False, f"Unknown fellow ID '{fid}'."
    if res is None:
        return False, f"Unknown resource ID '{resource_id.strip()}'."
    if qty is None:
        return False, "Quantity must be a positive whole number (1, 2, 3...)."
    limit = on_loan(res["id"], fid) if returning else res["available"]
    if qty > limit:  # all checks come first, so a rejected request changes nothing
        where = f"{fellows[fid]} has only {limit} on loan" if returning else f"only {limit} available"
        return False, f"Cannot {'return' if returning else 'lend'} {qty} {res['name']}(s): {where}."
    borrow_records.append({"fellow": fid, "resource": res["id"], "qty": -qty if returning else qty,
                           "time": time.strftime("%Y-%m-%d %H:%M")})
    res["available"] += qty if returning else -qty
    save()
    return True, f"{fellows[fid]} {'returned' if returning else 'borrowed'} {qty} {res['name']}(s). Available: {res['available']}."

def borrow(fellow_id, resource_id, quantity): return request(fellow_id, resource_id, quantity, False)
def return_item(fellow_id, resource_id, quantity): return request(fellow_id, resource_id, quantity, True)

def search_by_name(text):
    text = text.strip().lower()
    return [r for r in resources if text and text in r["name"].lower()]
def filter_by_category(text):
    return [r for r in resources if r["category"].lower() == text.strip().lower()]

def print_resources(items):
    print(f"  {'ID':<6}{'Name':<18}{'Category':<14}{'Total':>6}{'Avail':>7}" if items else "  (no matching resources)")
    for r in items:
        print(f"  {r['id']:<6}{r['name']:<18}{r['category']:<14}{r['total']:>6}{r['available']:>7}")

def report():
    low = [f"{r['name']} ({r['available']})" for r in resources if r["available"] < LOW_STOCK]
    top = max((on_loan(r["id"]) for r in resources), default=0)
    leaders = [r["name"] for r in resources if top > 0 and on_loan(r["id"]) == top]  # ties: all listed
    print(f"=== INVENTORY REPORT ===\nTotal units:      {sum(r['total'] for r in resources)}\nAvailable units:  {sum(r['available'] for r in resources)}\n"
          f"Borrowed units:   {sum(on_loan(r['id']) for r in resources)}\nLow stock (fewer than {LOW_STOCK} available): " + (", ".join(low) or "none"))
    tie = " each (tie)" if len(leaders) > 1 else ""
    print(f"Most borrowed: {', '.join(leaders)} - {top} unit(s){tie}" if leaders else "Most borrowed: nothing is on loan")

def show_loans():  
    print("  Transaction history:" if borrow_records else "  (no transactions yet)")
    for b in borrow_records:
        print(f"  {b.get('time', '')}  {fellows[b['fellow']]} {'returned' if b['qty'] < 0 else 'borrowed'} {abs(b['qty'])} x {find_resource(b['resource'])['name']}")
    for fid, name in fellows.items():
        for r in resources:
            if on_loan(r["id"], fid):
                print(f"  Currently on loan: {name} has {on_loan(r['id'], fid)} x {r['name']}")

def step(number, text, action, *args):  
    ok, message = action(*args)
    print(f"{number}. {text}\n   {'OK' if ok else 'REJECTED'}: {message}\n   {find_resource(args[1])['name']} available = {find_resource(args[1])['available']}")

def demo():
    step(1, "F001 borrows 2 laptops", borrow, "F001", "R001", 2)
    step(2, "F002 borrows 3 keyboards", borrow, "F002", "R002", 3)
    step(3, "F001 returns 1 laptop", return_item, "F001", "R001", 1)
    step(4, "F003 requests 4 headsets", borrow, "F003", "R003", 4)
    step(5, "F002 tries to return 4 keyboards", return_item, "F002", "R002", 4)
    print("6. Search for 'LAPtop'")
    print_resources(search_by_name("LAPtop"))
    print("7. Report")
    report()

MENU = ("\n===== Resource Management System =====\n 1. Add resource     2. List resources\n 3. Borrow item      4. Return item\n"
        " 5. Search by name   6. Filter by category\n 7. Show report      8. Loan history\n 9. Exit")
def ask(*labels): return [input(f"{label}: ") for label in labels]

ACTIONS = {
    "1": lambda: print(add_resource(*ask("Resource ID", "Name", "Category", "Total units"))[1]),
    "2": lambda: print_resources(resources), "7": report, "8": show_loans,
    "3": lambda: print(borrow(*ask("Fellow ID", "Resource ID", "Quantity"))[1]),
    "4": lambda: print(return_item(*ask("Fellow ID", "Resource ID", "Quantity"))[1]),
    "5": lambda: print_resources(search_by_name(*ask("Name to search for"))),
    "6": lambda: print_resources(filter_by_category(*ask("Category"))),
}

def menu():  
    while (choice := input(MENU + "\nChoose an option (1-9): ").strip()) != "9":
        ACTIONS.get(choice, lambda: print(f"'{choice}' is not a valid option. Enter a number from 1 to 9."))()
    print("Thank You and Goodbye!")

if __name__ == "__main__":
    if "--demo" in sys.argv:
        DATA_FILE = None
        demo()
    else:
        load()
        menu()
