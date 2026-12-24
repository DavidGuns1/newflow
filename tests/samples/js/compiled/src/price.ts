// Compiled with TypeScript 5.9.3: tsc --sourceMap --target es2022 --module commonjs --outDir lib src/price.ts
interface Item {
  price: number
}

enum Kind { Old, New }

export class Price {
  constructor(private readonly items: Item[]) {}

  total(): number {
    return this.items
      .map((item) => item.price)
      .reduce((sum, price) => sum + price, 0)
  }

  never(): string {
    return Kind[Kind.Old]
  }
}

export function label(price: number): string {
  if (price > 100) {
    return 'дорого'
  }
  return 'дёшево'
}
