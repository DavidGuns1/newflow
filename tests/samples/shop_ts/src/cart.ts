/** What the goods cost. */
export function total(prices: number[]): number {
  return prices.reduce((sum, price) => sum + price, 0)
}
