// Course list: the exam/division tag bar and the admins' "Arrange" mode.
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

        list.addEventListener('change', function (event) {
            var input = event.target.closest('[data-course-sort-position]');
            if (!input) return;
            var item = input.closest('.course-item');
            moveTo(item, parseInt(input.value, 10) - 1);
            input.focus();
        });
        list.addEventListener('keydown', function (event) {
            // Enter in a position box moves the card instead of doing nothing.
            if (event.key === 'Enter' && event.target.matches('[data-course-sort-position]')) {
                event.preventDefault();
                event.target.dispatchEvent(new Event('change', {bubbles: true}));
            }
        });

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

    Array.prototype.forEach.call(document.querySelectorAll('[data-tagbar-row]'), initTagRow);
    initSorting(document.querySelector('[data-course-sortable]'));
})();
