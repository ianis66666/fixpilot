def load_config(path):
    with open(path) as fh:
        return fh.read().strip()


if __name__ == "__main__":
    print(load_config("config.txt"))
