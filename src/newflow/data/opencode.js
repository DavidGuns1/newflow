// NEWFLOW plugin for OpenCode. Written by `newflow install`, do not edit.
//
// It only translates: what happened goes as JSON to `newflow hook opencode`, the answer {"context", "block"} comes back into the chat.
// One file for both runtimes: OpenCode 2 reads `id` and `setup()`, OpenCode 1 reads `server()`. A failure here never reaches OpenCode,
// it goes to the error log of NEWFLOW, which `newflow doctor` shows.
import { spawn } from "node:child_process";
import { appendFileSync, existsSync, mkdirSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

const LIMIT = 30_000; // milliseconds for one call
const TOOLS = new Set(["bash", "shell", "edit", "write", "multiedit", "patch", "apply_patch", "grep", "glob"]);
const WINDOWS = process.platform === "win32";
const recorded = new Set(); // one line for each kind of failure, as long as OpenCode runs

// A line in the format of `textio.append_error`. Never hand it anything out of a chat: messages and commands may hold secrets.
function record(kind, text) {
  if (recorded.has(kind)) return;
  try {
    const home = process.env.NEWFLOW_HOME || join(homedir(), ".newflow"), state = join(home, "state"), now = new Date(); // as in paths.py
    if (!existsSync(home)) return; // of a colleague who has the project, but not the kit
    const time = new Date(now - now.getTimezoneOffset() * 60_000).toISOString().slice(0, 19).replace("T", " ");
    mkdirSync(state, { recursive: true });
    appendFileSync(join(state, "errors.log"), `${time} hook opencode: ${text.replace(/[\s\p{C}]+/gu, " ").trim()}\n`);
    recorded.add(kind);
  } catch {} // there is no other place to tell it
}

function ask(message) {
  return new Promise((resolve) => {
    let timer, ended = false, out = "", complaint = "";
    const finish = (text) => {
      ended = true;
      clearTimeout(timer);
      let answer = {};
      try {
        answer = JSON.parse(text.trim() || "{}"); // mostly there is nothing to say
      } catch {
        record("answer", "`newflow hook opencode` gave an answer that is no JSON");
      }
      resolve({ context: "", block: "", ...answer });
    };
    const broken = (error) => {
      record("start", `\`newflow hook opencode\` cannot be started: ${error.code ?? error.name}`);
      finish("");
    };
    try {
      // The home folder, because Windows looks for a program in the current folder first, and that would be the project.
      // nosemgrep (only a shell finds `newflow.cmd`, and the command line is fixed)
      const child = spawn("newflow hook opencode", {
        shell: true, cwd: homedir(), windowsHide: true, detached: !WINDOWS, stdio: "pipe",
      });
      timer = setTimeout(() => {
        record("time", `\`newflow hook opencode\` was not ready after ${LIMIT / 1000} s and was stopped`);
        finish("");
        stop(child.pid);
      }, LIMIT);
      child.on("error", broken);
      child.on("close", (code, signal) => {
        if (ended) return; // we have stopped it ourselves
        if (code !== 0) {
          const said = complaint.includes("\ufffd") ? "" : complaint; // cmd.exe has a code page of its own
          record("code", `\`newflow hook opencode\` ended with code ${code ?? signal}. If it works in a terminal, restart OpenCode, `
            + `which may have an older PATH. ${said}`);
        }
        finish(out);
      });
      child.stdout.setEncoding("utf8").on("data", (chunk) => { out += chunk; });
      child.stderr.setEncoding("utf8").on("data", (chunk) => { complaint = (complaint + chunk).slice(-300); });
      child.stdin.on("error", () => {}); // it has ended without reading, and its code tells
      child.stdin.end(JSON.stringify(message));
    } catch (error) {
      broken(error);
    }
  });
}

// The shell and what it started.
function stop(pid) {
  try {
    if (!WINDOWS) process.kill(-pid, "SIGKILL");
    else spawn(`${process.env.SystemRoot}\\System32\\taskkill.exe`, ["/pid", String(pid), "/T", "/F"], { windowsHide: true, stdio: "ignore" })
      .on("error", () => {});
  } catch {}
}

// `find(id)` tells { root, directory } of a chat; `root` is another chat when this one belongs to a subagent.
// `resume(id, text)` sends a message that makes the AI go on.
function translator(find, resume) {
  const starts = new Map(); // chat -> what its start had to tell: the same text in every request, or the model would lose its cache
  const returned = new Map(); // chat -> the text we sent it back to work with
  const quiet = (work) => work().catch((error) => { // of `find`, which gets nothing but the id of a chat
    record("chat", `OpenCode does not tell about a chat: ${error?.data?.message ?? error?.message ?? error?.name}`);
    return "";
  });
  return {
    start(id) {
      if (!starts.has(id)) starts.set(id, quiet(async () => {
        const { root, directory } = await find(id);
        return root === id ? (await ask({ event: "start", session: id, cwd: directory })).context : "";
      }));
      return starts.get(id);
    },
    after: (id, tool, facts) => quiet(async () => {
      if (!TOOLS.has(tool)) return "";
      const { root, directory } = await find(id);
      return (await ask({ event: "after", session: root, cwd: directory, tool, ...facts })).context;
    }),
    stop: (id, here) => quiet(async () => {
      const { root, directory } = await find(id);
      if (root !== id || directory !== here) return;
      const { block } = await ask({ event: "stop", session: id, cwd: directory, again: returned.delete(id) });
      if (!block) return;
      returned.set(id, block);
      try {
        await resume(id, block);
      } catch (error) { // only its name, because it may repeat the message
        record("return", `OpenCode did not take the message at the end of an answer: ${error?.name}`);
      }
    }),
    // Somebody wrote to the chat. When it was the owner, the next stop is no consequence of our return.
    message(id, text) {
      if (returned.get(id) !== text) returned.delete(id);
    },
  };
}

export default {
  id: "newflow",

  async setup(ctx) {
    const find = async (id) => {
      const { parentID, location } = await ctx.session.get({ sessionID: id });
      return { root: parentID ? (await find(parentID)).root : id, directory: location.directory };
    };
    const chat = translator(find, (sessionID, text) => ctx.session.synthetic({ sessionID, text }));

    await ctx.session.hook("prompt", (event) => chat.message(event.sessionID)); // not called for our own message
    await ctx.session.hook("context", async (event) => {
      const text = await chat.start(event.sessionID);
      if (text) event.system.push({ type: "text", text });
    });
    await ctx.tool.hook("execute.after", async (event) => {
      const { output, content = [], metadata } = event.result ?? {};
      const text = await chat.after(event.sessionID, event.tool, {
        input: event.input,
        output: event.error?.message ?? output?.output ?? content.map((part) => part.text ?? "").join("\n"),
        failed: event.status === "error",
        exit: output?.exitCode ?? metadata?.exit,
        seconds: output?.wallTimeSeconds,
      });
      if (text && event.result) event.result = { ...event.result, content: [...content, { type: "text", text }] };
    });

    const end = new AbortController();
    (async () => {
      // An answer that failed or was interrupted has other events. The stream tells about the chats of every project.
      for await (const event of ctx.event.subscribe({ types: ["session.execution.succeeded"], signal: end.signal }))
        chat.stop(event.data.sessionID, ctx.location.directory);
      throw new Error();
    })().catch((error) => { // only its name, because the events hold messages
      if (!end.signal.aborted)
        record("events", `the events of OpenCode broke off (${error?.name}): until its restart nobody sees the end of an answer`);
    });
    return () => end.abort();
  },

  async server({ client, directory }) {
    const find = async (id) => {
      const { data, error } = await client.session.get({ path: { id } }); // it does not throw when OpenCode refuses
      if (!data) throw error ?? new Error("no answer");
      return { root: data.parentID ? (await find(data.parentID)).root : id, directory };
    };
    const last = new Map(); // chat -> agent and model of its last message
    const chat = translator(find, async (id, text) => {
      const answer = await client.session.promptAsync({ path: { id }, body: { ...last.get(id), parts: [{ type: "text", text }] } });
      if (answer?.error) throw answer.error;
    });
    const begun = new Map(), broken = new Set();
    return {
      "chat.message": async ({ sessionID }, { message, parts }) => {
        last.set(sessionID, { agent: message?.agent, model: message?.model });
        chat.message(sessionID, parts?.[0]?.text);
      },
      "experimental.chat.system.transform": async ({ sessionID }, output) => {
        const text = sessionID && (await chat.start(sessionID));
        if (text) output.system.push(text);
      },
      "tool.execute.before": async ({ callID }) => { begun.set(callID, Date.now()); },
      "tool.execute.after": async ({ tool, sessionID, callID, args }, output) => {
        const seconds = begun.has(callID) ? (Date.now() - begun.get(callID)) / 1000 : undefined;
        begun.delete(callID);
        const text = await chat.after(sessionID, tool, { input: args, output: output.output, exit: output.metadata?.exit, seconds });
        if (text) output.output += `\n\n${text}`;
      },
      event: async ({ event }) => {
        const id = event.properties?.sessionID;
        if (event.type === "session.error") broken.add(id); // also when the owner interrupts the answer; `session.idle` follows
        if (event.type === "session.idle" && !broken.delete(id)) chat.stop(id, directory);
      },
    };
  },
};
