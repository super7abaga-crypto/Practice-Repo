Age = 72
is_student = False
has_valid_id = True

is_senior = Age >= 65

qualifies_by_status = is_student or is_senior
qaulifies = qualifies_by_status and has_valid_id

if qaulifies:
    print("You qualify for the discount.")
else:
    print("Sorry, you are not eligible.")
