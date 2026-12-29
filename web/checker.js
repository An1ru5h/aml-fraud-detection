// Talks to the Python that runs in the background of this tab (src/browser.js, src/browser.py). There is no server.
const PYTHON = "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/";
const waiting = new Map();
let worker, next = 0, ready;

export function wake() {
  ready ??= (async () => {
    const code = await (await fetch("src/browser.js")).text();
    worker = new Worker(URL.createObjectURL(new Blob([code], { type: "text/javascript" })), { type: "module" });
    await new Promise((ok, no) => {
      const stop = () => no(new Error("The checker couldn't start. Check your internet connection, update your browser, then reload this page."));
      worker.onerror = stop;
      worker.onmessage = ({ data: m }) => {
        if (m.ready) return ok();
        if (m.failed) return stop();
        const w = waiting.get(m.n);
        waiting.delete(m.n);
        m.error ? w.no(new Error(m.error)) : w.ok(m.ok);
      };
      worker.postMessage({ start: new URL(".", location.href).href, from: PYTHON });
    });
  })();
  ready.catch(() => {}); // told to the person when they choose a file
  return ready;
}

async function send(m, move) {
  await wake();
  return new Promise((ok, no) => {
    m.n = ++next;
    waiting.set(m.n, { ok, no });
    worker.postMessage(m, move);
  });
}

export const ask = (path, body = null) => send({ path, body });

export async function look(file) {
  const kind = file.name.toLowerCase().match(/\.(csv|xlsx)$/)?.[1];
  if (!kind) throw new Error("Please choose an Excel (.xlsx) or CSV file. An older .xls file can be saved again as .xlsx in Excel.");
  if (file.size > 30e6) throw new Error("This file is over 30 MB, which is too big for this page. Split it into smaller files.");
  const data = await file.arrayBuffer();
  return send({ path: "/page/file", file: data, kind }, [data]);
}

/** Checks every payment that is waiting, and says how far it is. */
export async function check(progress) {
  let s = await ask("/page/state");
  const all = s.left_to_check;
  while (s.left_to_check) {
    progress({ done: Math.max(0, all - s.left_to_check), all });
    s = await ask("/page/state");
  }
  return { state: s, cases: await ask("/page/cases") };
}
