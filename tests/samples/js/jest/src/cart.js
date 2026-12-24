// Prices of a cart.
// Without types, but every line has the same number as in the other samples.
// Without types, but every line has the same number as in the other samples.
// Without types, but every line has the same number as in the other samples.

function total(items) {
  let sum = 0
  for (const item of items) {
    sum += item.price
  }
  return sum
}

const discount = (sum, percent) => {
  if (percent > 100) {
    throw new RangeError('скидка больше цены')
  }
  return Math.round(
    sum *
      (100 - percent) / 100,
  )
}

function unused() {
  return 'никто не звал'
}

module.exports = { discount, total, unused }
