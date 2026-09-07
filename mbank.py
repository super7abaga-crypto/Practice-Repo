balance = 5000

while True:
    print("\n--- Welcome to MylesBank USSD ---")
    print("1. Check balance")
    print("2. Send Money")
    print("3. Buy Airtime or Data")
    print("4. Exit")

    choice = input("Enter option:  ")

    if choice == "1":
        print(f"Your balance is ${balance}")
    elif choice == "2":
        recipient = input("Enter recipient phone number: ")
        amount = int(input("Enter amount to send: "))

        if amount <= 0:
            print("Amount must be greater than zero.")
        elif amount > balance:
            print(f"Insufficient funds. Your balance is ${balance}.")
        else:
            balance -= amount
            print(f"${amount} sent to {recipient}. New balance: ${balance}")
        
    elif choice == "3":
        print("1. Buy Airtime")
        print("2. Buy Data")
        sub_choice = input("Choose an option:  ")

        if sub_choice == "1":
            phone = input("Enter phone number: ")
            amount = int(input("Enter airtime amount:  "))

            if amount <= 0:
                print("Amount must be greater than zero.")
            elif amount > balance:
                print(f"Insufficient funds. Your balance is ${balance}.")
            else:
                balance -= amount
                print(f"${amount} airtime sent to {phone}. New balance: ${balance}")

        elif sub_choice == "2":
            phone = input("Enter phone number: ")
            print("Data plans: 1=1GB ($5) 2=3GB ($12) 3=10GB ($30)")
            plan = input("Choose data plan:  ")

            data_plans = {
                "1": (5, "1GB"),
                "2": (12, "3GB"),
                "3": (30, "10GB"),
            }

            if plan in data_plans:
                amount, plan_name= data_plans[plan]

                if amount > balance:
                    print(f"Insufficient funds. Your balance is low.")
                else:
                    balance -= amount
                    print(f"${amount} data sent to {phone}. New balance: ${balance}")
            else:
                print("Invalid selection.")
        else:
            print("Invalid option. Please try again.")

    elif choice == "4":
        print("Thank You For Banking With MylesBank. See Ya.")
        break
    else:
        print("Invalid option. Please try again.")