// Runs the server from ../server in this tab: the same files, in a Python built for the browser (pyodide.org).
import { loadPyodide } from "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/pyodide.mjs";

// A static site can't list a folder, so tests/test_docs.py checks that nothing is missing here.
const FILES = [
  "server/app.py", "server/auth.py", "server/explain.py", "server/grid.py",
  "server/rules.py", "server/schema.sql", "server/settings.py", "server/store.py",
  "data/aeso_pool_price_2024-01-12_to_14.csv", "data/calgary_weather_2024-01-12_to_14.csv",
  "data/demo_people.json", "data/jan13_2024_timeline.json",
];

const START = `
import httpx
from pyodide.ffi import to_js
from server.app import app, lifespan

running = lifespan(app)
await running.__aenter__()      # what uvicorn does on start-up
tab = httpx.AsyncClient(transport=httpx.ASGITransport(app, raise_app_exceptions=False), base_url="http://localhost")

async def ask(method, path, body):
    r = await tab.request(method, path, content=body, headers={"Content-Type": "application/json"})
    return to_js([r.status_code, r.text])
ask`;

async function start() {
  const python = loadPyodide({ packages: ["fastapi", "httpx", "tzdata"], stdout: () => {} });
  const files = await Promise.all(FILES.map(async name => {
    const res = await fetch("../" + name);
    if (!res.ok) throw new Error(`${name} didn't load (${res.status})`);
    return new Uint8Array(await res.arrayBuffer());
  }));
  const py = await python;
  ["server", "data", "web"].forEach(dir => py.FS.mkdir(dir));     // app.py serves web/, so it has to exist
  FILES.forEach((name, i) => py.FS.writeFile(name, files[i]));
  return py.runPythonAsync(START);
}

const ready = start();
ready.then(() => postMessage({ ready: true }), e => postMessage({ failed: e.message }));

onmessage = async ({ data, ports: [reply] }) => {
  const ask = await ready;
  const [status, text] = await ask(data.method, data.path, data.body);
  reply.postMessage({ status, text });
};
