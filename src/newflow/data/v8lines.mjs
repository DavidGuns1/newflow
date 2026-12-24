// Turns the raw coverage of all measured Node processes into lines of the source files of a project. V8 speaks about offsets in the text it
// ran. When that text was made out of another file, its source map says out of which line; without a map it must be the file itself.
//
// usage: node v8lines.mjs <folder with the raw files> <real path of the project> <file to write>
import { readdirSync, readFileSync, realpathSync, writeFileSync } from 'node:fs'
import * as modules from 'node:module'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const DIGITS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
const [folder, root, target] = process.argv.slice(2)
const found = {} // file -> { executed, executable }, both { line: true }
const texts = new Map() // file -> its text without types, null when it cannot be read

// A file of the project, or null. A name on another computer is not looked at: that would be a login there.
function own(url) {
  if (url.protocol !== 'file:' || url.host) return null
  try {
    const file = realpathSync.native(fileURLToPath(url))
    const name = path.relative(root, file)
    return name && !path.isAbsolute(name) && !name.split(path.sep).some((part) => part === '..' || part === 'node_modules') ? file : null
  } catch {
    return null // it does not exist, or the name is no path
  }
}

function text(file) {
  if (!texts.has(file)) {
    const written = readFileSync(file, 'utf8')
    let ran = written
    try {
      if (/\.[cm]?ts$/.test(file)) ran = modules.stripTypeScriptTypes(written) // as Node does it: spaces instead of types
    } catch {} // an old Node, or a file that Node itself cannot run
    texts.set(file, ran)
  }
  return texts.get(file)
}

// Places of a script in the order of their offsets: { offset, file, line }.
function places(script, map) {
  return map?.data ? mapped(script, map) : plain(script)
}

function plain({ url, end }) {
  const file = own(new URL(url))
  if (!file) return []
  const written = text(file)
  const appended = [url, file].map((name) => `\n\n//# sourceURL=${name}`.length) // Node adds this to TypeScript
  const skipped = [0, written.startsWith('\uFEFF') ? 1 : 0].find((bom) => [0, ...appended].includes(end - written.length + bom))
  if (skipped === undefined) return [] // something else ran under this name: its offsets mean nothing here
  const result = []
  let line = 1
  for (const { 0: word, index } of written.matchAll(/\n|[\p{L}\p{N}_$]+|[^\s]/gu)) {
    if (word === '\n') line++
    else result.push({ offset: index - skipped, file, line })
  }
  return result
}

function mapped({ url }, { data, lineLengths, url: place }) {
  const base = new URL(place || '', url) // names in a map begin at the map
  const starts = [0]
  for (const length of lineLengths) starts.push(starts.at(-1) + length + 1)
  const result = []
  for (const { map, row, column } of data.sections?.map(({ map, offset }) => ({ map, row: offset.line, column: offset.column })) ??
    [{ map: data, row: 0, column: 0 }]) {
    const files = (map.sources ?? []).map((name) => original((map.sourceRoot ?? '') + name, base))
    for (const [line, at, source, origin] of segments(map.mappings ?? '')) {
      const offset = starts[row + line] + at + (line ? 0 : column)
      if (files[source] && offset >= 0) result.push({ offset, file: files[source], line: origin + 1 })
    }
  }
  return result.sort((a, b) => a.offset - b.offset)
}

function original(name, base) {
  try {
    return own(path.isAbsolute(name) ? pathToFileURL(name) : new URL(name, base))
  } catch {
    return null
  }
}

// The mappings of a source map: [line, column, source, original line], all but the column of a line counted on from the one before.
function* segments(mappings) {
  let source = 0
  let origin = 0
  for (const [line, row] of mappings.split(';').entries()) {
    let column = 0
    for (const segment of row.split(',')) {
      const numbers = []
      let value = 0
      let shift = 0
      for (const char of segment) {
        const digit = DIGITS.indexOf(char)
        value += (digit & 31) * 2 ** shift
        shift += 5
        if (digit < 32) {
          numbers.push(value % 2 ? -(value - 1) / 2 : value / 2)
          value = shift = 0
        }
      }
      if (!numbers.length) continue
      column += numbers[0]
      if (numbers.length < 4) continue
      source += numbers[1]
      origin += numbers[2]
      yield [line, column, source, origin]
    }
  }
}

// One script in one report. A later report of the same process knows only what ran since the one before, so a line ran when any says so.
function add(points, functions, end) {
  const ranges = functions.flatMap((entry) => entry.ranges).sort((a, b) => a.startOffset - b.startOffset || b.endOffset - a.endOffset)
  const ran = new Map() // file -> line -> whether
  const around = []
  let next = 0
  for (const { offset, file, line } of points) {
    while (ranges[next]?.startOffset <= offset) around.push(ranges[next++])
    while (around.length && around.at(-1).endOffset <= offset) around.pop()
    if (!around.length) continue
    if (!ran.has(file)) ran.set(file, new Map())
    ran.get(file).set(line, ran.get(file).get(line) || around.at(-1).count > 0) // the innermost range decides
  }
  // Loading a file passes over the first line of a function. For a longer one this counts only when it was called.
  const heads = new Map() // place of the first line -> whether one of its functions was called
  for (const { ranges: [{ startOffset, endOffset, count }] } of functions) {
    const first = points[after(points, startOffset)]
    const last = points[after(points, endOffset) - 1]
    if ((startOffset || endOffset < end) && first && first.file === last?.file && first.line < last.line) {
      const head = `${first.line} ${first.file}`
      heads.set(head, { ...first, called: heads.get(head)?.called || count > 0 })
    }
  }
  for (const { file, line, called } of heads.values()) ran.get(file)?.set(line, called)
  for (const [file, lines] of ran) {
    const { executed, executable } = (found[file] ??= { executed: {}, executable: {} })
    for (const [line, yes] of lines) {
      executable[line] = true
      if (yes) executed[line] = true
    }
  }
}

// How many places come before an offset.
function after(points, offset) {
  let low = 0
  let high = points.length
  while (low < high) {
    const middle = (low + high) >> 1
    if (points[middle].offset < offset) low = middle + 1
    else high = middle
  }
  return low
}

const known = new Map() // script of a process -> its places and its length; its first report is the one that knows all of it
for (const name of readdirSync(folder).filter((name) => name.startsWith('coverage-')).sort((a, b) => a.localeCompare(b, 'en', { numeric: true }))) {
  let report
  try {
    report = JSON.parse(readFileSync(path.join(folder, name), 'utf8'))
  } catch {
    continue // its process was stopped while it wrote this
  }
  for (const { url, functions } of report.result) {
    if (!url.startsWith('file:') || url.includes('/node_modules/')) continue
    const key = `${name.split('-')[1]} ${url}`
    if (!known.has(key)) {
      const end = functions.reduce((most, entry) => Math.max(most, entry.ranges[0].endOffset), 0)
      known.set(key, { end, points: places({ url, end }, report['source-map-cache']?.[url]) })
    }
    const { end, points } = known.get(key)
    if (points.length) add(points, functions, end)
  }
}
writeFileSync(target, JSON.stringify(Object.entries(found).map(([file, { executed, executable }]) =>
  [file, Object.keys(executed).map(Number), Object.keys(executable).map(Number)])))
