def calculate_average(score1, score2, score3):
    average = (score1 + score2 + score3) / 3
    return average

def result_status(average):
    if average >= 50:
        return "Pass"
    else:
        return "Fail"

def assign_grade(average):
    if average >= 70:
        return "A"
    elif average >= 60:
        return "B"
    elif average >= 50:
        return "C"
    elif average >= 40:
        return "D"
    else:
        return "F"

def result_summary(name, average, grade, status):
    return (
        f"{name} scored an average of {average}. "
        f"Grade: {grade}. Status: {status}."
    )
print(assign_grade(70))  
print(assign_grade(69)) 
print(assign_grade(60))  
print(assign_grade(59))  
print(assign_grade(50))  
print(assign_grade(49))  
print(assign_grade(40))  
print(assign_grade(39))  
print(result_status(50)) 
print(result_status(49)) 


name = "Ada"
score1 = 70
score2 = 80
score3 = 90

average = calculate_average(score1, score2, score3)
status = result_status(average)
grade = assign_grade(average)

summary = result_summary(name, average, grade, status)

print(summary)