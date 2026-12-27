const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(
    path.join(__dirname, '../../resources/exam-library-marks.js'), 'utf8',
);

// Runs the real script with a save request that fails when the test says so.
function page() {
    const listeners = new Map();
    let submit, fail;
    const posted = [];
    const window = {
        addEventListener: (name, run) => listeners.set(name, run),
        removeEventListener: name => listeners.delete(name),
    };
    const form = {dataset: {}, action: '/mark', requestSubmit: button => posted.push(button)};
    form.closest = () => form;
    const button = {name: 'value', value: '1'};
    vm.runInNewContext(source, {
        window,
        document: {addEventListener: (_, run) => { submit = run; }},
        FormData: class { set() {} },
        fetch: () => new Promise((_, reject) => { fail = reject; }),
    });
    return {
        form, posted, listeners,
        save: () => submit({target: form, submitter: button, preventDefault() {}}),
        fail: () => fail(new TypeError('cancelled')),
    };
}

test('a failed save falls back to the plain form', async () => {
    const {form, posted, listeners, save, fail} = page();
    const saving = save();
    fail();
    await saving;
    assert.equal(posted.length, 1);
    assert.equal(form.dataset.plain, '1');
    assert.equal(listeners.size, 0);
});

for (const name of ['beforeunload', 'pagehide']) {
    test(`a save cancelled by ${name} does not post the form`, async () => {
        const {form, posted, listeners, save, fail} = page();
        const saving = save();
        listeners.get(name)();
        fail();
        await saving;
        assert.equal(posted.length, 0);
        // The button still works if the reader stays or comes back.
        assert.deepEqual(form.dataset, {});
        assert.equal(listeners.size, 0);
    });
}
