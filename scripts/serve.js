// Launch the Python app from npm: finds the project's virtual environment (.venv) and runs
// `plagcheck serve`, or the tests with --pytest. Extra arguments are passed through.
const { spawnSync } = require("child_process");
const fs = require("fs");
const path = require("path");

const root = path.resolve(__dirname, "..");
const win = process.platform === "win32";
const venvPy = path.join(root, ".venv", win ? "Scripts\\python.exe" : "bin/python");
const python = fs.existsSync(venvPy) ? venvPy : (win ? "python" : "python3");
if (python !== venvPy) {
  console.log("No .venv found; using the system Python. Set it up with:\n" +
              "  python -m venv .venv && .venv/Scripts/pip install -e .[dev]");
}
const args = process.argv.slice(2);
const cmd = args[0] === "--pytest" ? ["-m", "pytest", ...args.slice(1)]
                                   : ["-m", "plagcheck", "serve", ...args];
const r = spawnSync(python, cmd, { cwd: root, stdio: "inherit" });
if (r.error) { console.error(`Could not start Python (${python}): ${r.error.message}`); process.exit(1); }
process.exit(r.status ?? 1);
