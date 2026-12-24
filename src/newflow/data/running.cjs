// A reporter for vitest, jest and Playwright: writes down what begins and what ends. Their reports come at the end, so after a hang nothing
// else tells which test it was. The file `log` lies next to this one, in a folder made for one run.
'use strict'

const fs = require('node:fs')
const path = require('node:path')

function note(what) {
  fs.appendFileSync(path.join(__dirname, 'log'), `${JSON.stringify(what)}\n`)
}

function id(test) { // of Playwright: '', project, file, groups, name
  return [test.location.file, ...test.titlePath().slice(3)]
}

module.exports = class {
  onTestFileStart(test) { note({ start: [test.path] }) } // jest
  onTestFileResult(test) { note({ end: [test.path] }) }
  onTestModuleStart(module) { note({ start: [module.moduleId] }) } // vitest
  onTestModuleEnd(module) { note({ end: [module.moduleId] }) }
  onTestBegin(test) { note({ start: id(test) }) } // Playwright
  onTestEnd(test) { note({ end: id(test) }) }
  printsToStdio() { return false }
}
