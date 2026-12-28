const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

const source = readFileSync(path.resolve(__dirname, '../../resources/course-list.js'), 'utf8');

// Only the DOM that the Arrange mode touches. The real script runs in the VM.
function arrange({confirm = () => true} = {}) {
    function target(extra) {
        const listeners = {};
        return Object.assign({
            dataset: {},
            addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
            fire(type, event) { (listeners[type] || []).forEach(fn => fn(event)); },
        }, extra);
    }
    const focused = [], asked = [], status = {textContent: ''};
    const cards = ['a', 'b', 'c'].map((id, index) => {
        const position = {value: index + 1};
        return {
            id, position,
            querySelector: selector => selector === '.course-name' ? {textContent: ` ${id} `} : position,
        };
    });
    const list = target({
        querySelectorAll: () => cards.slice(),
        insertBefore(card, before) {
            cards.splice(cards.indexOf(card), 1);
            cards.splice(before ? cards.indexOf(before) : cards.length, 0, card);
        },
    });
    const reset = target({dataset: {confirm: 'whole list?'}});
    const form = target({
        querySelector: selector => selector === '[data-confirm]' ? reset : status,
    });
    const found = {'[data-course-sortable]': list, '[data-course-sort-form]': form};
    vm.runInNewContext(source, {
        window: {addEventListener() {}, confirm: text => { asked.push(text); return confirm(); }},
        document: {querySelectorAll: () => [], querySelector: selector => found[selector] || null},
    });
    return {
        focused, asked, status,
        order: () => cards.map(card => card.id).join(''),
        positions: () => cards.map(card => card.position.value),
        press(id, step) {
            const button = {
                dataset: {courseSortMove: String(step)},
                closest: selector => selector === '.course-item' ? cards.find(card => card.id === id)
                    : selector === '[data-course-sort-move]' ? button : null,
                focus: () => focused.push(id + step),
            };
            list.fire('click', {target: button});
        },
        clickElsewhere: () => list.fire('click', {target: {closest: () => null}}),
        reset() {
            let prevented = false;
            reset.fire('click', {preventDefault: () => { prevented = true; }});
            return prevented;
        },
    };
}

test('up and down buttons move a card, announce it and keep the focus', () => {
    const page = arrange();
    page.press('a', 1);
    assert.equal(page.order(), 'bac');
    assert.deepEqual(page.positions(), [1, 2, 3]);
    assert.equal(page.status.textContent, 'a: 2/3');
    page.press('c', -1);
    assert.equal(page.order(), 'bca');
    assert.deepEqual(page.focused, ['a1', 'c-1']);
});

test('buttons stop at the ends and other clicks move nothing', () => {
    const page = arrange();
    page.press('a', -1);
    page.press('c', 1);
    page.clickElsewhere();
    assert.equal(page.order(), 'abc');
    assert.equal(page.status.textContent, 'c: 3/3');
});

test('resetting the whole list asks first', () => {
    const refused = arrange({confirm: () => false});
    assert.equal(refused.reset(), true);
    assert.deepEqual(refused.asked, ['whole list?']);
    assert.equal(arrange().reset(), false);
});
