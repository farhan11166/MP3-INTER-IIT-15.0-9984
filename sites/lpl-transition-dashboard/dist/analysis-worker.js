const runtimeUrl = 'https://cdn.jsdelivr.net/pyodide/v0.29.4/full/';

async function getFile(path) {
  const response = await fetch(new URL(path, self.location.href));
  if (!response.ok) throw new Error('Could not load ' + path);
  return response;
}

async function initialize() {
  importScripts(runtimeUrl + 'pyodide.js');
  const python = await loadPyodide({ indexURL: runtimeUrl });
  const files = await (await getFile('python-files.json')).json();
  const sourceRoot = '/dashboard';
  await Promise.all([
    python.loadPackage('numpy'),
    ...files.map(async file => {
      const url = file.split('/').map(encodeURIComponent).join('/');
      const contents = await (await getFile('python/' + url)).arrayBuffer();
      const destination = sourceRoot + '/' + file;
      python.FS.mkdirTree(destination.slice(0, destination.lastIndexOf('/')));
      python.FS.writeFile(destination, new Uint8Array(contents));
    })
  ]);
  python.runPython(`
import json
import sys
sys.path.insert(0, "/dashboard")
from server.service import analyze, project

def dashboard_request(route, body):
    payload = json.loads(body)
    if route == "/api/analyze":
        payload["options"] = {**payload.get("options", {}), "offline": True}
        result = analyze(payload)
    elif route == "/api/project":
        result = project(payload)
    else:
        raise ValueError("Unknown analysis action")
    return json.dumps(result, allow_nan=False)
`);
  return python.globals.get('dashboard_request');
}

let ready;
let queue = Promise.resolve();
self.onmessage = ({ data: { id, route, body } }) => {
  queue = queue.then(async () => {
    try {
      ready ??= initialize();
      const request = await ready;
      self.postMessage({ id, result: JSON.parse(request(route, body)) });
    } catch (error) {
      const message = String(error.message || error).trim().split('\n').pop();
      self.postMessage({ id, error: message });
    }
  });
};
