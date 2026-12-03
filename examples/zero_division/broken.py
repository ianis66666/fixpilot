def average(values):
    total = sum(values)
    count = len(values)
    return total / count


if __name__ == "__main__":
    print(f"Average: {average([])}")
