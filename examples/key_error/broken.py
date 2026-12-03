def total_score(scores, players):
    total = 0
    for name in players:
        total += scores[name]
    return total


if __name__ == "__main__":
    scores = {"alice": 10, "bob": 15}
    print(f"Total score: {total_score(scores, ['alice', 'bob', 'charlie'])}")
