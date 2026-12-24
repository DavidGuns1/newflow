// Prices of a cart.
export interface Item {
  price: number
}

export function total(items: Item[]): number {
  let sum = 0
  for (const item of items) {
    sum += item.price
  }
  return sum
}

export const discount = (sum: number, percent: number): number => {
  if (percent > 100) {
    throw new RangeError('скидка больше цены')
  }
  return Math.round(
    sum *
      (100 - percent) / 100,
  )
}

export function unused(): string {
  return 'никто не звал'
}
