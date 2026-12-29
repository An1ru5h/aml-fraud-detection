// Runs in the background of the website: starts Python inside the browser and passes the page's questions to browser.py.
// The page starts this from a blob, so the page's own rule about where it may connect applies here too.
const FILES = ["src/ledger.py", "src/groups.py", "src/books.py", "src/checking.py", "src/load_csv.py", "src/watch.py", "src/simple.py", "src/browser.py",
  "checks/came_back.py", "checks/just_under_limit.py", "checks/many_accounts.py", "checks/other_alerts.py", "checks/passed_on.py", "checks/usual_payment.py",
  "examples/payments.csv"];
let py, ask;

async function start(site, from) {
  const {loadPyodide} = await import(from + "pyodide.mjs");
  const files = Promise.all(FILES.map(async f => {
    const r = await fetch(site + f);
    if (!r.ok) throw new Error(`${f} is missing`);
    return [f, new Uint8Array(await r.arrayBuffer())];
  }));
  py = await loadPyodide({indexURL: from});
  await py.loadPackage(["pandas", "python-calamine"], {messageCallback() {}});
  for (const d of ["/app/src", "/app/checks", "/app/examples", "/work"]) py.FS.mkdirTree(d);
  for (const [f, data] of await files) py.FS.writeFile("/app/" + f, data);
  py.runPython("import sys; sys.path.insert(0, '/app/src'); import browser");
  ask = py.pyimport("browser").ask;
}

let ready;
onmessage = async ({data: m}) => {
  try {
    if (m.start) { ready = start(m.start, m.from); await ready; return postMessage({ready: true}); }
    await ready;
    let body = m.body;
    if (m.file) { body = {name: "file." + m.kind}; py.FS.writeFile("/work/" + body.name, new Uint8Array(m.file)); }
    postMessage({n: m.n, ...JSON.parse(ask(m.path, JSON.stringify(body ?? null)))});
  } catch (e) {
    console.error(e);
    postMessage(m.start ? {failed: true} : {n: m.n, error: "Something went wrong with this file. Nothing was sent anywhere."});
  }
};
