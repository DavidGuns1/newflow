"""python -m shop <price> <price> ...: what they cost together"""

import sys

from shop.cart import total

if __name__ == "__main__":
    print(total([int(price) for price in sys.argv[1:]]))
