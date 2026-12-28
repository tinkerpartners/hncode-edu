const assert = require('node:assert/strict');
const {test} = require('node:test');
const fs = require('node:fs');
const vm = require('node:vm');

// Runs the real initSortable() of the course's Order tab with a fake jQuery.
function open() {
    const page = fs.readFileSync('templates/course/edit_lesson.html', 'utf8');
    const start = page.indexOf('function initSortable(');
    const end = page.indexOf("initSortable('sortable-lessons'", start);
    assert.ok(start > 0 && end > start);
    const source = page.slice(start, end)
        .replace(/\{\{ _\("([^"]*)"\)\|tojson \}\}/g, '"$1"')
        .replace(/\{\{ _\("([^"]*)"\) \}\}/g, '$1');

    const state = {items: ['a', 'b', 'c'], enabled: true, status: '', faded: false,
        timers: new Map(), requests: []};
    let options;
    const list = {
        length: 1,
        children: () => ({toArray: () => state.items.slice()}),
        find: () => ({each(callback) {state.items.forEach((id, i) => callback.call(id, i));}}),
        append(items) {state.items = items.slice();},
        sortable(argument) {
            if (typeof argument === 'object') options = argument;
            else state.enabled = argument === 'enable';
        },
    };
    const status = {
        html(text) {state.status = text; return status;},
        append(text) {state.status += text; return status;},
        addClass: () => status, removeClass: () => status, stop: () => status,
        show() {state.faded = false; return status;},
        fadeOut() {state.faded = true;},
    };
    const $ = (target) => {
        if (target === '#list') return list;
        if (target === '#status') return status;
        return {data: () => target, val: () => 'token', find: () => ({text() {}})};
    };
    $.post = (url, data, success) => {
        const request = {data};
        const chain = {
            fail(callback) {request.failed = callback; return chain;},
            always(callback) {request.always = callback; return chain;},
        };
        request.succeed = (response) => {success(response); request.always();};
        request.fail = () => {request.failed(); request.always();};
        state.requests.push(request);
        return chain;
    };
    let nextTimer = 1;
    const context = {
        $, document: {createTextNode: text => text},
        setTimeout(callback) {state.timers.set(nextTimer, callback); return nextTimer++;},
        clearTimeout(id) {state.timers.delete(id);},
    };
    vm.runInNewContext(source + ";initSortable('list', 'reorder_lessons', 'status');", context);
    state.drag = (items) => {state.items = items; options.update();};
    state.last = () => state.requests.at(-1);
    return state;
}

test('lessons cannot be dragged while an order is being saved', () => {
    const page = open();
    page.drag(['b', 'a', 'c']);
    assert.equal(page.last().data.order_data, '["b","a","c"]');
    assert.equal(page.enabled, false);
    page.last().succeed({success: true});
    assert.equal(page.enabled, true);

    page.drag(['c', 'b', 'a']);
    assert.equal(page.enabled, false);
    page.last().succeed({success: false, error: 'refused'});
    assert.equal(page.enabled, true);
    assert.deepEqual(page.items, ['b', 'a', 'c']);

    page.drag(['a', 'b', 'c']);
    page.last().fail();
    assert.equal(page.enabled, true);
    assert.deepEqual(page.items, ['b', 'a', 'c']);
});

test('the fade of an earlier success does not hide a refusal', () => {
    const page = open();
    page.drag(['b', 'a', 'c']);
    page.last().succeed({success: true});
    assert.equal(page.timers.size, 1);
    page.drag(['c', 'b', 'a']);
    page.last().succeed({success: false, error: 'refused'});
    page.timers.forEach(callback => callback());
    assert.equal(page.faded, false);
    assert.match(page.status, /refused/);
});
