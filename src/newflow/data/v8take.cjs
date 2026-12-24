// Loaded into every Node process of a measured test run. Node writes what a process executed only when it ends by itself, but test servers
// are stopped by force: on Windows always, by Playwright everywhere. So a process also writes about every quarter of a second in which it
// worked, and whoever is about to stop another one asks that one first and waits for its answer: a test stops its server right after the
// last response, no interval is short enough for that. On Windows what a process has started dies with it, so it asks them when it ends,
// and the first process asks everybody: the end of the run stops the rest. Nothing here may disturb the program: what cannot be written
// is missing in the end.
'use strict'

const child = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')
const { performance } = require('node:perf_hooks')
const v8 = require('node:v8')
const { isMainThread, threadId } = require('node:worker_threads')

const TICK = 50 // milliseconds between two looks at the file `ask`
const PATIENCE = 3000 // for a process that is too busy to answer; tests have limits of their own, from 5 seconds on

if (process.env.NODE_V8_COVERAGE) watch(process.env.NODE_V8_COVERAGE)

function watch(folder) {
  const ask = path.join(folder, 'ask')
  const own = `took-${process.pid}-${threadId}-${process.ppid}`
  const stop = process.kill
  let answered = ''
  let mark = performance.eventLoopUtilization()
  let busy = 0
  let due = 0

  function read(file) {
    try {
      return fs.readFileSync(file, 'utf8')
    } catch {
      return ''
    }
  }

  function take() {
    const began = Date.now()
    try {
      v8.takeCoverage()
      fs.writeFileSync(path.join(folder, own), String(began))
    } catch {} // the folder is gone, the run is over
    busy = 0
    due = Date.now() + Math.max(250, 50 * (Date.now() - began)) // a large program must not fill the disk
  }

  function answer() {
    const asked = read(ask)
    if (asked === answered) return
    answered = asked
    take()
  }

  function alive(pid) {
    try {
      return stop.call(process, pid, 0)
    } catch (error) {
      return error.code === 'EPERM'
    }
  }

  // Waits until a process and those it has started, or all of them when `pid` is 0, have written what they executed up to now.
  function settle(pid) {
    const now = Date.now()
    const silent = () => {
      const names = fs.readdirSync(folder).filter((name) => name.startsWith('took-'))
      const parents = new Map(names.map((name) => name.split('-').map(Number)).map(([, one, , parent]) => [one, parent]))
      const family = (one, steps = 9) => !pid || one === pid || (steps > 0 && parents.has(one) && family(parents.get(one), steps - 1))
      return names.filter((name) => {
        const one = Number(name.split('-')[1])
        return name !== own && family(one) && Number(read(path.join(folder, name))) < now && alive(one)
      })
    }
    try {
      if (!silent().length) return
      fs.writeFileSync(ask, String(now))
      while (silent().length && Date.now() < now + PATIENCE) {
        answer() // two processes may wait for each other
        Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 10)
      }
      for (const name of silent()) fs.rmSync(path.join(folder, name), { force: true }) // not a second time, unless it answers later
    } catch {}
  }

  setInterval(() => {
    busy += performance.eventLoopUtilization(mark).active
    answer()
    if (busy > 2 && Date.now() > due) take()
    mark = performance.eventLoopUtilization()
  }, TICK).unref()
  let first = false
  try {
    fs.writeFileSync(path.join(folder, own), '0')
    fs.writeFileSync(path.join(folder, 'first'), '', { flag: 'wx' })
    first = true
  } catch {}
  process.once('exit', () => {
    settle(first ? 0 : process.pid)
    fs.rmSync(path.join(folder, own), { force: true })
  })

  if (isMainThread) {
    for (const signal of ['SIGTERM', 'SIGINT']) {
      process.once(signal, () => {
        take()
        if (!process.listenerCount(signal)) stop.call(process, process.pid, signal) // nobody else decides: end as without us
      })
    }
  }

  const { kill, spawn } = child.ChildProcess.prototype
  child.ChildProcess.prototype.kill = function (signal) {
    if (signal !== 0 && this.pid && this.exitCode === null && this.signalCode === null) settle(this.pid)
    return kill.apply(this, arguments)
  }
  process.kill = function (pid, signal) {
    if (signal !== 0 && pid !== process.pid) settle(Math.max(pid, 0)) // a negative number is a whole group
    return stop.apply(this, arguments)
  }
  if (process.platform === 'win32') { // where whole families are stopped with this program: Playwright and tree-kill do
    const { spawnSync } = child
    child.ChildProcess.prototype.spawn = function (options) {
      if (/\btaskkill\b/i.test([options?.file, ...(options?.args ?? [])].join(' '))) settle(0)
      return spawn.apply(this, arguments)
    }
    child.spawnSync = function (file, args) {
      if (/\btaskkill\b/i.test([file, ...(Array.isArray(args) ? args : [])].join(' '))) settle(0)
      return spawnSync.apply(this, arguments)
    }
    require('node:module').syncBuiltinESMExports()
  }
}
