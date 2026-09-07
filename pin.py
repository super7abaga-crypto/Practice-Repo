correct_username = "admin"
correct_password = "secure123"
attempts = 0
max_attempts = 3

while attempts < max_attempts:
    username = input("Enter username: ")
    password = input("Enter password: ")
    
    if username == "admin" and password == "secure123":
        print("Login successful!")
        break
    else:
        attempts += 1
        remaining = max_attempts - attempts
        if remaining > 0:
            print(f"Incorrect login. Attemps remaining: {remaining}")
            retry = input("Try Again? (yes/no):")
            if retry.lower() !="yes":
                print("See Ya, Bye.")
                break
        else:
            print("Account locked. Too many Attempts")
