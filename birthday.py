is_weekend = True
is_member = False
is_birthday = False

gets_popcorn = is_weekend and is_member or is_birthday

if is_member and is_birthday:
    print("Happy Birthday, Valued member, Free popcorn on the House.")
elif is_birthday:
    print("Happy Birthday! Free popcorn on us!")
elif is_weekend and is_member:
    print("Free popcorn for being a weekend member!")
else:
    print("Leave here or I'll call the Cops.")
