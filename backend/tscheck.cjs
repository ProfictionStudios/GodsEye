const [tsPath, file] = process.argv.slice(2);
const ts = require(tsPath);
const src = require('fs').readFileSync(0, 'utf8');
const out = ts.transpileModule(src, { fileName: file, reportDiagnostics: true, compilerOptions: { jsx: ts.JsxEmit.Preserve, target: ts.ScriptTarget.ES2022 } });
for (const d of out.diagnostics || []) {
  const pos = d.file && d.start != null ? d.file.getLineAndCharacterOfPosition(d.start) : null;
  console.log((pos ? 'line ' + (pos.line + 1) + ': ' : '') + ts.flattenDiagnosticMessageText(d.messageText, ' '));
}
