import { copyFile, mkdir } from 'node:fs/promises'

// Keep the interpreter on the same origin as the editor, including production builds.
await mkdir('public/python', { recursive: true })
for (const name of ['pyodide.js', 'pyodide.asm.js', 'pyodide.asm.wasm', 'python_stdlib.zip', 'pyodide-lock.json']) {
  await copyFile('node_modules/pyodide/' + name, 'public/python/' + name)
}
