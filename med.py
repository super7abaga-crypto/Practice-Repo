from collections import deque

# Second largest distinct number
def second_largest(numbers):
    largest = None
    second = None

    for number in numbers:
        if largest is None or number > largest:
            second = largest
            largest = number
        elif number != largest and (
            second is None or number > second
        ):
            second = number

    return second

# Move zeros in-place
def move_zeros(numbers):
    write_index = 0

    for number in numbers:
        if number != 0:
            numbers[write_index] = number
            write_index += 1

    while write_index < len(numbers):
        numbers[write_index] = 0
        write_index += 1

    return numbers

# Balanced brackets
def balanced_brackets(text):
    stack = []
    pairs = {")": "(", "]": "[", "}": "{"}
    opening = "([{"

    for char in text:
        if char in opening:
            stack.append(char)

        elif char in pairs:
            if not stack or stack[-1] != pairs[char]:
                return False

            stack.pop()

    return len(stack) == 0

# Reverse the first k queue items
def reverse_first(queue, k):
    if k < 0 or k > len(queue):
        raise ValueError("k must be between 0 and the queue length")

    q = deque(queue)
    stack = []

    for _ in range(k):
        stack.append(q.popleft())

    while stack:
        q.append(stack.pop())

    return list(q)

# Most frequent number; first appearance wins ties
def most_frequent(numbers):
    if not numbers:
        return None

    frequency = {}

    for number in numbers:
        frequency[number] = frequency.get(number, 0) + 1

    best_number = numbers[0]
    best_count = frequency[best_number]

    for number in numbers:
        if frequency[number] > best_count:
            best_number = number
            best_count = frequency[number]

    return best_number

# Closest number; smaller number wins ties
def closest_number(numbers, target):
    if not numbers:
        return None

    closest = numbers[0]

    for number in numbers:
        distance = abs(number - target)
        best_distance = abs(closest - target)

        if distance < best_distance:
            closest = number
        elif distance == best_distance and number < closest:
            closest = number

    return closest

# First occurrence using binary search
def first_position(numbers, target):
    left = 0
    right = len(numbers) - 1
    result = -1

    while left <= right:
        middle = (left + right) // 2

        if numbers[middle] == target:
            result = middle
            right = middle - 1

        elif numbers[middle] < target:
            left = middle + 1

        else:
            right = middle - 1

    return result

# Insertion sort and shift counter
def insertion_sort(numbers):
    shifts = 0

    for i in range(1, len(numbers)):
        current = numbers[i]
        j = i - 1

        while j >= 0 and numbers[j] > current:
            numbers[j + 1] = numbers[j]
            shifts += 1
            j -= 1

        numbers[j + 1] = current

    return numbers, shifts

# Binary tree and leaf counting
class Node:
    def __init__(self, value):
        self.value = value
        self.left = None
        self.right = None

def count_leaves(root):
    if root is None:
        return 0

    if root.left is None and root.right is None:
        return 1

    return count_leaves(root.left) + count_leaves(root.right)

# Check whether a graph has a path
def path_exists(graph, start, target):
    stack = [start]
    visited = set()

    while stack:
        current = stack.pop()

        if current == target:
            return True

        if current in visited:
            continue

        visited.add(current)

        for neighbor in graph.get(current, []):
            if neighbor not in visited:
                stack.append(neighbor)

    return False

print(second_largest([10, 5, 8, 10, 3]))  
print(move_zeros([0, 1, 0, 3, 12]))       
print(balanced_brackets("{[()]}"))        
print(balanced_brackets("([)]"))           
print(reverse_first([10, 20, 30, 40, 50], 3))
print(most_frequent([4, 7, 7, 4]))        
print(closest_number([8, 12], 10))         
print(first_position([2, 4, 4, 4, 8, 10], 4))  
numbers = [5, 3, 4]
print(insertion_sort(numbers))            

root = Node(8)
root.left = Node(3)
root.right = Node(10)
root.left.left = Node(1)
root.left.right = Node(6)
root.right.right = Node(14)
print(count_leaves(root))                  

graph = {
    "A": ["B", "C"],
    "B": ["D"],
    "C": ["E"],
    "D": [],
    "E": ["F"],
    "F": []
}
print(path_exists(graph, "A", "F"))        
print(path_exists(graph, "D", "A"))        