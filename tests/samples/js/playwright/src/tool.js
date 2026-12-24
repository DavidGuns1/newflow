const number = Number(process.argv[2])
if (Number.isNaN(number)) {
  console.error('not a number')
  process.exit(2)
}
console.log(number * 2)
