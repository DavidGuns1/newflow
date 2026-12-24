const assert = require('node:assert/strict')
const { test } = require('node:test')
const { Price, label } = require('../lib/price.js')

test('the compiled file', () => {
  assert.equal(new Price([{ price: 2 }, { price: 3 }]).total(), 5)
  assert.equal(label(5), 'дёшево')
})
