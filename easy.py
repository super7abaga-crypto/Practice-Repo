# Find the largest number
def find_largest(numbers):
    if len(numbers) == 0:
        return None

    largest = numbers[0]

    for number in numbers:
        if number > largest:
            largest = number

    return largest

# Find the smallest number
def find_smallest(numbers):
    if len(numbers) == 0:
        return None

    smallest = numbers[0]

    for number in numbers:
        if number < smallest:
            smallest = number

    return smallest

# Sum all numbers
def list_sum(numbers):
    total = 0

    for number in numbers:
        total += number

    return total

# Count even numbers
def count_even(numbers):
    count = 0

    for number in numbers:
        if number % 2 == 0:
            count += 1

    return count

# Count occurrences
def count_occurrences(numbers, target):
    count = 0

    for number in numbers:
        if number == target:
            count += 1

    return count

# Find a number's first index
def find_number(numbers, target):
    for index in range(len(numbers)):
        if numbers[index] == target:
            return index

    return -1

# Reverse a list
def reverse_list(items):
    result = []

    for index in range(len(items) - 1, -1, -1):
        result.append(items[index])

    return result

# Check for duplicates
def has_duplicates(numbers):
    seen = set()

    for number in numbers:
        if number in seen:
            return True

        seen.add(number)

    return False

# Find the first duplicate
def first_duplicate(numbers):
    seen = set()

    for number in numbers:
        if number in seen:
            return number

        seen.add(number)

    return None

# Move zeros to the end (new list)
def move_zeros(numbers):
    result = []
    zero_count = 0

    for number in numbers:
        if number == 0:
            zero_count += 1
        else:
            result.append(number)

    for _ in range(zero_count):
        result.append(0)

    return result

print(find_largest([-10, -5, -2, -18]))  
print(find_smallest([8, 3, 12, 1, 7]))   
print(list_sum([-5, 10, -2]))            
print(count_even([1, 2, 3, 4, 6]))       
print(count_occurrences([2, 5, 2, 8, 2], 2))  
print(find_number([5, 8, 5, 9], 5))      
print(reverse_list([1, 2, 3, 4]))        
print(has_duplicates([1, 2, 3, 2]))      
print(first_duplicate([4, 7, 2, 7, 5, 4]))  
print(move_zeros([0, 1, 0, 3, 12]))      