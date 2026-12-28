const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '../../..');
function sourceFunction(file, name) {
    const source = readFileSync(path.join(root, file), 'utf8');
    const declaration = source.match(new RegExp(`^([ \t]*)function ${name}\\(`, 'm'));
    assert.ok(declaration, `Missing source function ${name}`);
    const indent = declaration[1];
    const oneLine = source.match(new RegExp(`^${indent}function ${name}\\([^\\n]*\\}\\r?$`, 'm'));
    const multiple = source.match(new RegExp(`^${indent}function ${name}\\([^]*?^${indent}}\\r?$`, 'm'));
    assert.ok(oneLine || multiple, `Missing source body ${name}`);
    return (oneLine || multiple)[0];
}

// A function inside a Jinja template. Translated strings become their message
// IDs, as on the English page; any other tag would need a real render.
function templateFunction(file, name) {
    const source = sourceFunction(file, name).replace(
        /\{\{\s*_\('([^'\\]*)'\)\s*(?:\|\s*escapejs\s*)?\}\}/g,
        (_tag, message) => message,
    );
    assert.doesNotMatch(source, /\{\{|\{%|\{#/, `Unrendered template tag in ${name}`);
    return source;
}
module.exports = {sourceFunction, templateFunction};
