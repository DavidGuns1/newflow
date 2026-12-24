"""A program that the tests start as a process of its own."""

import os
import sys

from calc import add


def main(words):
    print(add(*map(int, words)), flush=True)
    os._exit(0)


if __name__ == "__main__":
    main(sys.argv[1:])
