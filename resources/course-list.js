// Course list: the exam/division tag bar, the "Arrange" mode and small cards.
// Runs from a script tag at the end of the list, so it also runs after the
// AJAX navigation swaps the list in. Each part marks what it has set up.
(function () {
    'use strict';

    // One resize listener for the whole session: navigation replaces the
    // rows but never the window, so drop rows that left the page.
    var resizeUpdates = window.courseTagRowUpdates;
    if (!resizeUpdates) {
        resizeUpdates = window.courseTagRowUpdates = [];
        window.addEventListener('resize', function () {
            for (var i = resizeUpdates.length - 1; i >= 0; i--) {
                if (document.contains(resizeUpdates[i].row)) resizeUpdates[i].update();
                else resizeUpdates.splice(i, 1);
            }
        });
    }

    function initTagRow(row) {
        if (row.dataset.ready) return;
        row.dataset.ready = '1';
        var list = row.querySelector('[data-tagbar-list]');
        var arrows = row.querySelectorAll('[data-scroll]');
        var more = row.querySelector('.course-tagbar-more');

        function update() {
            var expanded = row.classList.contains('expanded');
            var overflow = list.scrollWidth > list.clientWidth + 1;
            more.hidden = !overflow && !expanded;
            Array.prototype.forEach.call(arrows, function (arrow) {
                var back = arrow.dataset.scroll === '-1';
                var atEdge = back
                    ? list.scrollLeft <= 0
                    : list.scrollLeft + list.clientWidth >= list.scrollWidth - 1;
                arrow.hidden = expanded || !overflow;
                arrow.disabled = atEdge;
            });
        }

        Array.prototype.forEach.call(arrows, function (arrow) {
            arrow.addEventListener('click', function () {
                var step = Math.max(list.clientWidth * 0.8, 120);
                list.scrollBy({left: step * Number(arrow.dataset.scroll), behavior: 'smooth'});
            });
        });
        more.addEventListener('click', function () {
            var expanded = row.classList.toggle('expanded');
            more.textContent = expanded ? more.dataset.less : more.dataset.more;
            more.setAttribute('aria-expanded', String(expanded));
            update();
        });
        list.addEventListener('scroll', update, {passive: true});
        resizeUpdates.push({row: row, update: update});
        // Show the chosen chip even when it sits far along the row.
        var active = list.querySelector('.course-chip.active');
        if (active) {
            var right = active.getBoundingClientRect().right - list.getBoundingClientRect().left;
            if (right > list.clientWidth) {
                list.scrollLeft += right - list.clientWidth * 2 / 3;
            }
        }
        update();
    }

    function initSorting(list) {
        if (!list || list.dataset.ready) return;
        list.dataset.ready = '1';
        var form = document.querySelector('[data-course-sort-form]');
        var status = form.querySelector('[data-course-sort-status]');
        var dragged = null;

        function items() {
            return Array.prototype.slice.call(list.querySelectorAll('.course-item'));
        }

        function renumber() {
            items().forEach(function (item, index) {
                item.querySelector('[data-course-sort-position]').value = index + 1;
            });
        }

        function announce(item) {
            var all = items();
            var name = item.querySelector('.course-name');
            status.textContent = (name ? name.textContent.trim() + ': ' : '') +
                (all.indexOf(item) + 1) + '/' + all.length;
        }

        function moveTo(item, index) {
            var all = items();
            index = Math.max(0, Math.min(all.length - 1, index));
            all.splice(all.indexOf(item), 1);
            list.insertBefore(item, all[index] || null);
            renumber();
            announce(item);
        }

        list.addEventListener('dragstart', function (event) {
            dragged = event.target.closest('.course-item');
            if (!dragged) return;
            dragged.classList.add('dragging');
            event.dataTransfer.effectAllowed = 'move';
            event.dataTransfer.setData('text/plain', dragged.dataset.courseId);
        });
        list.addEventListener('dragover', function (event) {
            if (!dragged) return;
            event.preventDefault();
            var target = event.target.closest('.course-item');
            if (!target || target === dragged) return;
            var all = items();
            var after = all.indexOf(dragged) < all.indexOf(target);
            list.insertBefore(dragged, after ? target.nextSibling : target);
        });
        list.addEventListener('drop', function (event) {
            event.preventDefault();
        });
        list.addEventListener('dragend', function () {
            if (!dragged) return;
            dragged.classList.remove('dragging');
            renumber();
            announce(dragged);
            dragged = null;
        });

        list.addEventListener('keydown', function (event) {
            var handle = event.target.closest('[data-course-sort-handle]');
            if (!handle) return;
            var item = handle.closest('.course-item');
            var index = items().indexOf(item);
            var moves = {
                ArrowUp: index - 1, ArrowLeft: index - 1,
                ArrowDown: index + 1, ArrowRight: index + 1,
                Home: 0, End: items().length - 1,
            };
            if (!(event.key in moves)) return;
            event.preventDefault();
            moveTo(item, moves[event.key]);
            handle.focus();
        });

        // Touch screens cannot drag, so each card also has up and down buttons.
        list.addEventListener('click', function (event) {
            var button = event.target.closest('[data-course-sort-move]');
            if (!button) return;
            var item = button.closest('.course-item');
            moveTo(item, items().indexOf(item) + Number(button.dataset.courseSortMove));
            button.focus();
        });

        list.addEventListener('change', function (event) {
            var input = event.target.closest('[data-course-sort-position]');
            if (!input) return;
            var item = input.closest('.course-item');
            var position = parseInt(input.value, 10);
            if (isNaN(position)) {
                // Cleared or not a number: put the box back, move nothing.
                renumber();
                return;
            }
            moveTo(item, position - 1);
            input.focus();
        });
        list.addEventListener('keydown', function (event) {
            // Enter in a position box moves the card instead of doing nothing.
            if (event.key === 'Enter' && event.target.matches('[data-course-sort-position]')) {
                event.preventDefault();
                event.target.dispatchEvent(new Event('change', {bubbles: true}));
            }
        });

        var reset = form.querySelector('[data-confirm]');
        if (reset) {
            reset.addEventListener('click', function (event) {
                if (!window.confirm(reset.dataset.confirm)) event.preventDefault();
            });
        }

        form.addEventListener('submit', function () {
            Array.prototype.forEach.call(form.querySelectorAll('input[name=course]'), function (input) {
                input.remove();
            });
            items().forEach(function (item) {
                var input = document.createElement('input');
                input.type = 'hidden';
                input.name = 'course';
                input.value = item.dataset.courseId;
                form.appendChild(input);
            });
        });
    }

    // Featured tab with no exam chosen: every few seconds show the courses of
    // the next exam (then "All" again) without reloading or changing the URL.
    // Hovering or focusing the list pauses it; touching or clicking stops it.
    function initAutoplay(bar) {
        if (!bar || bar.dataset.autoplayReady) return;
        bar.dataset.autoplayReady = '1';
        var delay = Number(bar.dataset.autoplay);
        var page = bar.closest('.course-list-page');
        var results = page && page.querySelector('[data-course-results]');
        var list = bar.querySelector('[data-tagbar-list]');
        var chips = Array.prototype.slice.call(bar.querySelectorAll('.course-chip'));
        if (!delay || !results || chips.length < 3) return;
        var reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

        var cache = {};
        cache[chips[0].href] = results.innerHTML;
        var index = 0, paused = false, stopped = false, timer = null;

        function stop() {
            stopped = true;
            clearTimeout(timer);
        }

        function show(chip) {
            chips.forEach(function (other) {
                var on = other === chip;
                other.classList.toggle('active', on);
                if (on) other.setAttribute('aria-current', 'true');
                else other.removeAttribute('aria-current');
            });
            var left = chip.getBoundingClientRect().left - list.getBoundingClientRect().left;
            if (left < 0 || left + chip.offsetWidth > list.clientWidth) {
                list.scrollTo({left: list.scrollLeft + left - 24, behavior: reduced ? 'auto' : 'smooth'});
            }
        }

        function load(url) {
            if (cache[url] !== undefined) return Promise.resolve(cache[url]);
            return fetch(url, {credentials: 'same-origin'}).then(function (response) {
                if (!response.ok) throw new Error(response.status);
                return response.text();
            }).then(function (html) {
                var part = new DOMParser().parseFromString(html, 'text/html')
                    .querySelector('[data-course-results]');
                if (!part) throw new Error('no results');
                cache[url] = part.innerHTML;
                return cache[url];
            });
        }

        function step() {
            if (stopped) return;
            if (!document.contains(bar)) return stop();
            if (paused || document.hidden) return schedule();
            index = (index + 1) % chips.length;
            var chip = chips[index];
            load(chip.href).then(function (html) {
                if (stopped || !document.contains(bar)) return;
                results.innerHTML = html;
                show(chip);
                schedule();
            }).catch(stop);
        }

        function schedule() {
            clearTimeout(timer);
            timer = setTimeout(step, delay);
        }

        page.addEventListener('mouseenter', function () { paused = true; });
        page.addEventListener('mouseleave', function () { paused = false; });
        page.addEventListener('focusin', function () { paused = true; });
        page.addEventListener('focusout', function () { paused = false; });
        page.addEventListener('touchstart', stop, {passive: true});
        page.addEventListener('click', stop);
        schedule();
    }

    // Small cards without covers. The choice is a cookie on this device, so the
    // server renders the right cards at once and puts more of them on a page.
    function initCompact(button) {
        if (!button || button.dataset.ready) return;
        button.dataset.ready = '1';
        var page = button.closest('.course-list-page');
        button.addEventListener('click', function () {
            var on = !page.classList.contains('is-compact');
            document.cookie = 'course_list_compact=' + (on ? '1' : '') +
                ';path=/;samesite=lax;max-age=' + (on ? 31536000 : 0);
            page.classList.toggle('is-compact', on);
            button.setAttribute('aria-pressed', String(on));
            if (button.dataset.reload) window.location.assign(button.dataset.reload);
        });
    }

    Array.prototype.forEach.call(document.querySelectorAll('[data-tagbar-row]'), initTagRow);
    initCompact(document.querySelector('[data-course-compact]'));
    initAutoplay(document.querySelector('.course-tagbar[data-autoplay]'));
    initSorting(document.querySelector('[data-course-sortable]'));
})();
