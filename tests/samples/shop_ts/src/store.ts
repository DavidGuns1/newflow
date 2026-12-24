import { readFileSync, writeFileSync } from 'node:fs'

/** Put the prices into a file. */
export function save(file: string, prices: number[]): void {
  writeFileSync(file, JSON.stringify(prices))
}

/** All prices in the file. */
export function load(file: string): number[] {
  return JSON.parse(readFileSync(file, 'utf8'))
}
