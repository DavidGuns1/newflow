// Writes down at once what happens to every test of the Node test runner: its own reports come at the end, so after a hang they are empty.
// The file `log` lies next to this one, in a folder made for one run. With `?stop` behind the name the run ends at the first failure.
import { appendFileSync } from 'node:fs'
import path from 'node:path'

const LOG = new URL('log', import.meta.url)
const STOP = new URL(import.meta.url).search === '?stop'

function note(what) {
  appendFileSync(LOG, `${JSON.stringify(what)}\n`)
}

export default async function* (events) {
  const tests = new Map() // number of a test in its file -> its names, the outer ones first
  const around = {} // file -> the names on the way to the last test; for a Node that gives no numbers
  const errors = {} // file -> the end of what it wrote about its errors

  function names({ name, nesting, testId, parentId }, file) {
    if (testId === undefined) {
      around[file] = [...(around[file] ?? []).slice(0, nesting), name]
      return around[file]
    }
    const all = [...(tests.get(`${file} ${parentId}`) ?? []), name]
    tests.set(`${file} ${testId}`, all)
    return all
  }

  for await (const { type, data } of events) {
    if (type === 'test:stderr') {
      const from = path.resolve(data.file) // here it is written as on the command line
      errors[from] = ((errors[from] ?? '') + data.message).slice(-4000)
    }
    if (!['test:dequeue', 'test:complete', 'test:fail'].includes(type)) continue
    const file = data.entryFile ?? data.file ?? path.resolve(data.name)
    const whole = !data.nesting && path.resolve(data.name) === file // the process of a file is a test as well
    if (type === 'test:fail') { // comes later than `complete`, when all that the file wrote is known
      if (whole && errors[file]) note({ file, stderr: errors[file] })
      continue
    }
    const id = [file, ...(whole ? [] : names(data, file))]
    if (type === 'test:dequeue') {
      note({ start: id })
      continue
    }
    const { passed, error, duration_ms: time, type: kind } = data.details
    const inner = error?.failureType === 'subtestsFailed'
    if ((whole || kind === 'suite') && (passed || inner)) {
      note({ end: id }) // only a group: its tests say it all
      continue
    }
    const status = data.skip !== undefined || data.todo !== undefined ? 'skipped' : passed ? 'passed' : 'failed'
    const reason = [data.skip, data.todo].find((text) => typeof text === 'string') ?? ''
    const cause = error?.cause ?? error
    const message = status === 'failed' ? String(cause?.stack ?? cause?.message ?? cause) : reason
    note({ end: id, status, seconds: time / 1000, message })
    if (STOP && status === 'failed') process.exit(1)
  }
}
