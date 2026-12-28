const assert = require('node:assert/strict');
const {test} = require('node:test');
const vm = require('node:vm');
const {sourceFunction} = require('./helpers/source.cjs');
const flush = () => new Promise(resolve => setImmediate(resolve));

function strict(names, extra) {
    const notices = [];
    const context = vm.createContext({
        config: {key: 'exam', profile: 3, otherAccount: 'sign in again'},
        gettext: msg => msg, flashNotice: text => notices.push(text),
        teardown() { context.tornDown = true; }, ...extra,
    });
    for (const name of names) {
        vm.runInContext(sourceFunction('resources/contest-strict.js', name), context);
    }
    return {context, notices};
}

test('a beat refused for another account warns but keeps the page armed', () => {
    const state = {armed: true, violations: 1};
    const {context, notices} = strict(['applyState'], {state});
    context.applyState({ok: false, state: 'other_account'});
    assert.deepEqual(notices, ['sign in again']);
    assert.equal(context.tornDown, undefined);
    assert.deepEqual(state, {armed: true, violations: 1});
});

test('beats and events name the account the page was rendered for', () => {
    const sent = [];
    const request = {done() { return this; }, fail() { return this; }};
    const {context} = strict(['beat', 'report'], {
        state: {lastReport: {}}, document: {hidden: false, hasFocus: () => true},
        fullscreenElement: () => ({}), resumeFocus() {}, csrfToken: () => '', nonce: () => 'n',
        applyState() {}, handleLoginRequired() {},
        $: {ajax(options) { sent.push(JSON.parse(options.data)); return request; }},
    });
    context.beat();
    context.report('paste', '');
    assert.deepEqual(sent.map(data => data.profile), [3, 3]);
    // Without one in the page's config the requests look as they used to.
    delete context.config.profile;
    context.beat();
    assert.deepEqual(sent[2], {fullscreen: true});
});

test('arming under another account explains itself', async () => {
    const messages = [];
    const buttons = {find() { return this; }, add() { return this; }, prop() { return this; }};
    const {context} = strict(['onArmClick'], {
        state: {armed: false}, $arm: buttons, $overlay: buttons,
        fullscreenElement: () => ({}), stopCountdown() {},
        report: () => Promise.resolve({ok: false, state: 'other_account'}),
        showArm: message => messages.push(message),
    });
    context.onArmClick();
    await flush();
    assert.deepEqual(messages, ['sign in again']);
    assert.equal(context.state.armed, false);
});

test('a screen refused for another account shows that reason, not "try again"', async () => {
    let page;
    const {context, notices} = strict(['acceptContestScreen', 'openContestScreen'], {
        screenRefusal: null, screenGeneration: 0, onIDEPage: () => true, isIDEUrl: () => true,
        isContestScreen: () => true, rememberIDE() {}, refreshBackLink() {},
        window: {
            location: {href: '/contest/exam'}, history: {replaceState() {}},
            HNIDE: {switchTo: () => Promise.reject(Object.assign(new Error('x'), {notice: 'from the IDE'}))},
        },
        navigateTo(href, _container, _full, options) {
            const node = {textContent: JSON.stringify(page)};
            if (!options.accepts(href, {find: () => [node]})) options.onError();
        },
    });
    context.openContestScreen('/contest/exam/ide/a');
    await flush();
    assert.deepEqual(notices.splice(0), ['from the IDE']);

    context.isIDEUrl = () => false;
    page = {key: 'exam', profile: 4};
    context.openContestScreen('/contest/exam/ranking/');
    assert.deepEqual(notices.splice(0), ['sign in again']);
    page = {key: 'other', profile: 3};
    context.openContestScreen('/contest/exam/ranking/');
    assert.deepEqual(notices.splice(0), ['Could not open that contest screen. Try again.']);
    for (page of [{key: 'exam', profile: 3}, {key: 'exam'}]) {
        context.openContestScreen('/contest/exam/ranking/');
        assert.deepEqual(notices, []);
    }
});
