from collections import deque
from med import Node

# Two Sum without nested loops
def two_sum(numbers, target):
    seen = {}

    for index, number in enumerate(numbers):
        needed = target - number

        if needed in seen:
            return [seen[needed], index]

        seen[number] = index

    return None

# Longest consecutive sequence
def longest_consecutive(numbers):
    values = set(numbers)
    longest = 0

    for number in values:
        if number - 1 not in values:
            length = 1
            current = number

            while current + 1 in values:
                current += 1
                length += 1

            if length > longest:
                longest = length

    return longest

# Valid parentheses
def valid_parentheses(text):
    stack = []
    pairs = {")": "(", "]": "[", "}": "{"}

    for char in text:
        if char in "([{":
            stack.append(char)

        elif char in pairs:
            if not stack or stack.pop() != pairs[char]:
                return False

    return len(stack) == 0

# Minimum number of coins
def minimum_coins(coins, amount):
    if amount < 0:
        return -1

    dp = [float("inf")] * (amount + 1)
    dp[0] = 0

    for current_amount in range(1, amount + 1):
        for coin in coins:
            if coin > 0 and coin <= current_amount:
                previous = dp[current_amount - coin]

                if previous != float("inf"):
                    candidate = previous + 1

                    if candidate < dp[current_amount]:
                        dp[current_amount] = candidate

    if dp[amount] == float("inf"):
        return -1

    return dp[amount]

# Merge overlapping intervals
def merge_intervals(intervals):
    if not intervals:
        return []

    ordered = sorted(intervals, key=lambda interval: interval[0])
    merged = [ordered[0][:]]

    for start, end in ordered[1:]:
        last = merged[-1]

        if start <= last[1]:
            if end > last[1]:
                last[1] = end
        else:
            merged.append([start, end])

    return merged

# Find the missing number
def missing_number(numbers):
    n = len(numbers)
    expected_total = n * (n + 1) // 2

    actual_total = 0
    for number in numbers:
        actual_total += number

    return expected_total - actual_total

# First non-repeating character
def first_unique(text):
    frequency = {}

    for char in text:
        frequency[char] = frequency.get(char, 0) + 1

    for char in text:
        if frequency[char] == 1:
            return char

    return None

# Shortest path in an unweighted graph
def shortest_path(graph, start, target):
    if start == target:
        return [start]

    queue = deque([start])
    visited = {start}
    previous = {start: None}

    while queue:
        current = queue.popleft()

        for neighbor in graph.get(current, []):
            if neighbor in visited:
                continue

            visited.add(neighbor)
            previous[neighbor] = current

            if neighbor == target:
                path = []
                node = target

                while node is not None:
                    path.append(node)
                    node = previous[node]

                path.reverse()
                return path

            queue.append(neighbor)

    return None

# Validate a Binary Search Tree
def is_valid_bst(root):
    def validate(node, low, high):
        if node is None:
            return True

        if not (low < node.value < high):
            return False

        return (
            validate(node.left, low, node.value)
            and validate(node.right, node.value, high)
        )

    return validate(root, float("-inf"), float("inf"))

# Detect a cycle in a directed graph
def has_cycle(graph):
    visited = set()
    visiting = set()

    def dfs(node):
        if node in visiting:
            return True

        if node in visited:
            return False

        visiting.add(node)

        for neighbor in graph.get(node, []):
            if dfs(neighbor):
                return True

        visiting.remove(node)
        visited.add(node)

        return False

    for node in graph:
        if dfs(node):
            return True

    return False


print(two_sum([2, 7, 11, 15], 9))
print(longest_consecutive([100, 4, 200, 1, 3, 2]))
print(valid_parentheses("{[()]}"))
print(minimum_coins([1, 2, 5], 11))
print(minimum_coins([1, 3, 4], 6))
print(merge_intervals([[1, 3], [2, 6], [8, 10], [9, 12]]))
print(missing_number([3, 0, 1]))
print(first_unique("leetcode"))
graph = {
    "A": ["B", "C"],
    "B": ["D"],
    "C": ["D", "E"],
    "D": ["F"],
    "E": ["F"],
    "F": []
}
print(shortest_path(graph, "A", "F"))

root = Node(8)
root.left = Node(3)
root.right = Node(10)
root.left.left = Node(1)
root.left.right = Node(6)
root.right.right = Node(14)
print(is_valid_bst(root))

cycle_graph = {
    "A": ["B"],
    "B": ["C"],
    "C": ["A"]
}
print(has_cycle(cycle_graph))
