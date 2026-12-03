def sum_scores(scores):
    total = 0
    for i in range(len(scores) + 1):
        total += scores[i]
    return total


if __name__ == "__main__":
    print(f"Sum: {sum_scores([10, 20, 30])}")
