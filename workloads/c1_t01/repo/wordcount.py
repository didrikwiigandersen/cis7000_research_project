import sys
from collections import Counter


def count_words(text, top=5):
    words = [w.strip(".,!?;:\"'()").lower() for w in text.split()]
    return Counter(w for w in words if w).most_common(top)


if __name__ == "__main__":
    with open(sys.argv[1]) as f:
        for word, n in count_words(f.read()):
            print(f"{word}\t{n}")
