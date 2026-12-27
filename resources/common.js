// IE 8
if (!Array.prototype.indexOf) {
    Array.prototype.indexOf = function (obj) {
        for (var i = 0; i < this.length; i++) {
            if (this[i] == obj) {
                return i;
            }
        }
        return -1;
    }
}

if (!String.prototype.startsWith) {
    String.prototype.startsWith = function (searchString, position) {
        return this.substr(position || 0, searchString.length) === searchString;
    };
}

if (!String.prototype.endsWith) {
    String.prototype.endsWith = function (searchString, position) {
        var subjectString = this.toString();
        if (typeof position !== 'number' || !isFinite(position) || Math.floor(position) !== position || position > subjectString.length) {
            position = subjectString.length;
        }
        position -= searchString.length;
        var lastIndex = subjectString.lastIndexOf(searchString, position);
        return lastIndex !== -1 && lastIndex === position;
    };
}


function register_all_toggles() {
    if (window._toggleInitialized) return;
    window._toggleInitialized = true;

    $(document).on('click', '.toggle', function() {
        var $link = $(this);
        var toggled = $link.next('.toggled');
        if (toggled.is(':visible')) {
            toggled.hide(400);
            $link.removeClass('open').addClass('closed');
        } else {
            toggled.show(400);
            $link.addClass('open').removeClass('closed');
        }
    });
}

function featureTest(property, value, noPrefixes) {
    var prop = property + ':',
        el = document.createElement('test'),
        mStyle = el.style;

    if (!noPrefixes) {
        mStyle.cssText = prop + ['-webkit-', '-moz-', '-ms-', '-o-', ''].join(value + ';' + prop) + value + ';';
    } else {
        mStyle.cssText = prop + value;
    }
    return !!mStyle[property];
}

if (!Date.now) {
    Date.now = function () {
        return new Date().getTime();
    };
}

// confirm() for code a proctored contestant can reach. A native dialog takes
// focus and fullscreen from the page, which strict mode counts as leaving, so a
// running session answers in-page instead (contest-strict.js). Resolves to the
// answer; outside a session it is just window.confirm().
window.hnConfirm = function (message) {
    if (window.hnStrictConfirm) return window.hnStrictConfirm(message);
    return Promise.resolve(window.confirm(message));
};

// For `onsubmit="return confirm(...)"` and submit-button click handlers that
// returned confirm(): `return hn_confirm_submit(event, message)`. Outside a
// session this is exactly confirm(); in one, the submit is held and replayed
// once the in-page question is answered yes.
function hn_confirm_submit(e, message) {
    if (!window.hnStrictConfirm) return window.confirm(message);
    var el = e.currentTarget || e.target;
    var form = el.tagName === 'FORM' ? el : (el.form || $(el).closest('form')[0]);
    if (form && form.getAttribute('data-hn-confirmed') === '1') return true;
    e.preventDefault();
    window.hnStrictConfirm(message).then(function (ok) {
        if (!ok || !form) return;
        var submitter = el !== form && el.type === 'submit' ? el : undefined;
        form.setAttribute('data-hn-confirmed', '1');
        try {
            if (form.requestSubmit) form.requestSubmit(submitter);
            else form.submit();
        } finally {
            form.removeAttribute('data-hn-confirmed');
        }
    });
    return false;
}

function count_down(label) {
    var given = new Date(label.attr('data-secs').replace(' ', 'T'));
    var end_time = given;
    var held = false;
    // Strict mode moves a deadline in place (the contest was extended or
    // shortened) instead of reloading the page: every countdown that was
    // given the same end -- the header clock, the contest info and problems
    // pages -- follows it.
    $(document).on('hn:set-end', function (e, value, from) {
        var next = new Date(value);
        var shown = new Date(from).getTime();
        // Either the end this countdown was rendered with, or the one it
        // follows now after an earlier move.
        if (isNaN(next.getTime()) || (shown !== given.getTime() && shown !== end_time.getTime())) return;
        end_time = next;
        if (end_time > Date.now()) held = false;
    });

    function format(num) {
        var s = "0" + num;
        return s.substr(s.length - 2);
    }

    var timer = setInterval(function () {
        var time = Math.round((end_time - Date.now()) / 1000);
        if (time <= 0) {
            // A running proctored session must not reload itself: that counts
            // as leaving the contest, and if the end was just extended the
            // contestant is still in it. Hold at zero and let strict mode ask
            // the server: it either brings the new end time or reports the
            // contest over, and once strict mode has stood down (or if it is
            // only showing a locked, banned or unsupported screen) the next
            // tick reloads as usual.
            if (typeof window.hnStrictHoldsClock === 'function' && window.hnStrictHoldsClock()) {
                time = 0;
                if (!held) {
                    held = true;
                    $(document).trigger('hn:countdown-ended');
                }
            } else {
                clearInterval(timer);
                setTimeout(function() {
                    window.location.reload();
                }, 2000);
            }
        }
        var d = Math.floor(time / 86400);
        var h = Math.floor(time % 86400 / 3600);
        var m = Math.floor(time % 3600 / 60);
        var s = time % 60;
        if (d > 0)
            label.text(npgettext('time format with day', '%d day %h:%m:%s', '%d days %h:%m:%s', d)
                .replace('%d', d).replace('%h', format(h)).replace('%m', format(m)).replace('%s', format(s)));
        else
            label.text(pgettext('time format without day', '%h:%m:%s')
                .replace('%h', format(h)).replace('%m', format(m)).replace('%s', format(s)));
    }, 1000);
}

var _relTimeSeq = 0;

function register_time(elems, limit) { // in hours
    if ('limit_time' in window) limit = window.limit_time;
    else limit = limit || 300 * 24;
    elems.each(function () {
        var $this = $(this);
        // Callers re-run this over the whole document after every AJAX
        // navigation and comment load. Without this guard each call started
        // another 10 s ticker and bound another window handler for the same
        // element, forever (A03 / #98).
        if ($this.data('rel-time-registered')) return;
        $this.data('rel-time-registered', true);

        var outdated = false;
        var el = this;
        var ns = 'dmoj:window-visible.reltime' + (++_relTimeSeq);
        var time = moment($this.attr('data-iso'));
        var rel_format = $this.attr('data-format');
        var abs = $this.text();

        function update() {
            // The element was replaced by an AJAX navigation: stop ticking and
            // release the window handler instead of updating a detached node.
            if (!document.documentElement.contains(el)) {
                $(window).off(ns);
                return;
            }
            if ($('body').hasClass('window-hidden'))
                return outdated = true;
            outdated = false;
            if (moment().diff(time, 'hours') > limit) {
                $this.text(abs);
                $(window).off(ns);
                return;
            }
            $this.text(rel_format.replace('{time}', time.fromNow()));
            setTimeout(update, 10000);
        }

        $(window).on(ns, function () {
            if (outdated)
                update();
        });

        update();
    });
}

window.notification_template = {
    icon: '/logo.svg'
};
window.notification_timeout = 5000;

window.notify = function (type, title, data, timeout) {
    if (localStorage[type + '_notification'] != 'true') return;
    var template = window[type + '_notification_template'] || window.notification_template;
    var data = (typeof data !== 'undefined' ? $.extend({}, template, data) : template);
    var object = new Notification(title, data);
    if (typeof timeout === 'undefined')
        timeout = window.notification_timeout;
    if (timeout)
        setTimeout(function () {
            object.close();
        }, timeout);
    return object;
};

window.register_notify = function (type, options) {
    if (typeof options === 'undefined')
        options = {};

    function status_change() {
        if ('change' in options)
            options.change(localStorage[key] == 'true');
    }

    var key = type + '_notification';
    if ('Notification' in window) {
        if (!(key in localStorage) || Notification.permission !== 'granted')
            localStorage[key] = 'false';

        if ('$checkbox' in options) {
            options.$checkbox.change(function () {
                var status = $(this).is(':checked');
                if (status) {
                    if (Notification.permission === 'granted') {
                        localStorage[key] = 'true';
                        notify(type, 'Notification enabled!');
                        status_change();
                    } else
                        Notification.requestPermission(function (permission) {
                            if (permission === 'granted') {
                                localStorage[key] = 'true';
                                notify(type, 'Notification enabled!');
                            } else localStorage[key] = 'false';
                            status_change();
                        });
                } else {
                    localStorage[key] = 'false';
                    status_change();
                }
            }).prop('checked', localStorage[key] == 'true');
        }

        $(window).on('storage', function (e) {
            e = e.originalEvent;
            if (e.key === key) {
                if ('$checkbox' in options)
                    options.$checkbox.prop('checked', e.newValue == 'true');
                status_change();
            }
        });
    } else {
        if ('$checkbox' in options) options.$checkbox.hide();
        localStorage[key] = 'false';
    }
    status_change();
};

window.notify_clarification = function(msg) {
    var targetLabel = msg.target_label;
    if (!targetLabel) {
        targetLabel = msg.contest_wide ? msg.problem__name : `Problem ${msg.order} (${msg.problem__name})`;
    }
    var message = targetLabel + ':\n' + msg.description;
    alert(message);
}

window.register_contest_notification = function(url) {
    function get_clarifications() {
        $.get(url)
            .fail(function() {
                console.log("Fail to update clarification");
            })
            .done(function(data) {
                for (i of data) {
                    window.notify_clarification(i);
                }
                if (data.status == 403) {
                    console.log("Fail to retrieve data");
                }
            })
    }
    get_clarifications();
    setInterval(get_clarifications, 60 * 1000);
}

$.fn.textWidth = function () {
    var html_org = $(this).html();
    var html_calc = '<span style="white-space: nowrap;">' + html_org + '</span>';
    $(this).html(html_calc);
    var width = $(this).find('span:first').width();
    $(this).html(html_org);
    return width;
};

function registerPopper($trigger, $dropdown) {
    // Guard: check if elements exist
    if (!$trigger || !$trigger.length || !$dropdown || !$dropdown.length) {
        return;
    }

    // Guard: check if Popper is available
    if (typeof Popper === 'undefined') {
        console.warn('Popper.js not loaded, dropdown will not work');
        return;
    }

    // Prevent double initialization
    if ($trigger.data('popper-initialized')) {
        return;
    }
    $trigger.data('popper-initialized', true);

    // AJAX navigation swaps #nav-container for fresh elements, so the guard
    // above never sees the old trigger and every navigation used to leave a
    // live Popper behind, each with its own window scroll + resize listeners
    // (A03 / #98). Destroy the previous instance for this dropdown first.
    var registryKey = $dropdown.attr('id') || $trigger.attr('id');
    window._dmojPoppers = window._dmojPoppers || {};
    if (registryKey && window._dmojPoppers[registryKey]) {
        window._dmojPoppers[registryKey].destroy();
    }

    const popper = Popper.createPopper($trigger[0], $dropdown[0], {
        placement: 'bottom-end',
        modifiers: [
            {
                name: 'offset',
                options: {
                    offset: [0, 8],
                },
            },
            // Scroll/resize tracking is only needed while the menu is open.
            {name: 'eventListeners', enabled: false},
        ],
    });
    if (registryKey) window._dmojPoppers[registryKey] = popper;

    function setListening(on) {
        popper.setOptions(function (options) {
            return Object.assign({}, options, {
                modifiers: options.modifiers.filter(function (m) {
                    return m.name !== 'eventListeners';
                }).concat([{name: 'eventListeners', enabled: on}]),
            });
        });
    }

    $trigger.on('click.popper', function(e) {
        e.stopPropagation();
        $dropdown.toggle();
        setListening($dropdown.is(':visible'));
        popper.update();
    });

    $dropdown.css("min-width", $trigger.width() + 'px');

    // Use namespaced event to prevent duplicate handlers
    var dropdownId = $dropdown.attr('id') || Math.random().toString(36).substr(2, 9);
    $(document).off('click.popper-' + dropdownId + ' touchend.popper-' + dropdownId)
        .on('click.popper-' + dropdownId + ' touchend.popper-' + dropdownId, function(e) {
            var target = $(e.target);
            if (target.closest($trigger).length === 0 && target.closest($dropdown).length === 0) {
                if ($dropdown.is(':visible')) setListening(false);
                $dropdown.hide();
            }
        });
}

function populateCopyButton() {
    if (window._copyButtonInitialized) return;
    window._copyButtonInitialized = true;

    // Copy functionality for filename headers (only on copy button click)
    $(document).on('click.copy', '.highlight span.filename', function(e) {
        var rect = this.getBoundingClientRect();
        var clickX = e.clientX - rect.left;
        var clickY = e.clientY - rect.top;

        // Check if click is on the copy button area (right side of filename)
        var isCopyButtonArea = (clickX > rect.width - 60 && clickY > rect.height * 0.25 && clickY < rect.height * 0.75);

        if (isCopyButtonArea) {
            var codeElement = $(this).next('pre').find('code');
            if (codeElement.length === 0) {
                codeElement = $(this).next('pre');
            }

            var textToCopy = codeElement.text();
            copyToClipboard(textToCopy, this);
        }
    });

    // Copy functionality for code blocks without filename (click on copy button area)
    $(document).on('click.copy', '.content-description pre', function(e) {
        // Skip if this pre follows a visible filename header (handled above)
        var $filename = $(this).prev('.filename');
        if ($filename.length > 0 && $filename.is(':visible')) return;

        var rect = this.getBoundingClientRect();
        var clickX = e.clientX - rect.left;
        var clickY = e.clientY - rect.top;

        // Check if click is on the copy button (small area in top-right)
        var isButtonArea = (clickX > rect.width - 40 && clickY < 32);

        if (isButtonArea) {
            var codeElement = $(this).find('code');
            if (codeElement.length === 0) {
                codeElement = $(this);
            }

            var textToCopy = codeElement.text();
            copyToClipboard(textToCopy, this);
        }
    });
}

function initTabbedSets() {
    // Initialize any uninitialized tabbed sets
    $('.content-description .tabbed-set').not('[data-tabbed-init]').each(function() {
        var $set = $(this);
        $set.attr('data-tabbed-init', '1');
        var $labels = $set.find('.tabbed-labels label');
        var $blocks = $set.find('.tabbed-content .tabbed-block');

        // Activate first tab by default
        $labels.first().addClass('tabbed-label--active');
        $blocks.first().addClass('tabbed-block--active');
    });

    // Delegated click handler (set up once)
    if (!window._tabbedClickBound) {
        window._tabbedClickBound = true;

        $(document).on('click', '.tabbed-set .tabbed-labels label', function() {
            var $label = $(this);
            var $set = $label.closest('.tabbed-set');
            var $labels = $set.find('.tabbed-labels label');
            var $blocks = $set.find('.tabbed-content .tabbed-block');
            var $inputs = $set.find('> input[type="radio"]');
            var index = $labels.index($label);

            $labels.removeClass('tabbed-label--active');
            $blocks.removeClass('tabbed-block--active');
            $label.addClass('tabbed-label--active');
            $blocks.eq(index).addClass('tabbed-block--active');
            $inputs.eq(index).prop('checked', true);
        });
    }
}

// Observe DOM for dynamically added content (e.g., AJAX preview)
// Shared observer for all features that need re-init on dynamic content
function initDynamicContentObserver() {
    if (window._dynamicObserverBound) return;
    window._dynamicObserverBound = true;

    if (window.MutationObserver) {
        var _debounce = null;
        new MutationObserver(function() {
            if (_debounce) return;
            _debounce = setTimeout(function() {
                _debounce = null;
                initTabbedSets();
            }, 100);
        }).observe(document.body, { childList: true, subtree: true });
    }
}

function copyToClipboard(text, target) {
    // Use modern Clipboard API if available
    if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(function() {
            showCopyFeedback(target, 'Copied!');
        }).catch(function(err) {
            fallbackCopy(text, target);
        });
    } else {
        fallbackCopy(text, target);
    }
}

function fallbackCopy(text, target) {
    // Fallback for older browsers
    var textArea = document.createElement('textarea');
    textArea.value = text;
    textArea.style.position = 'fixed';
    textArea.style.left = '-999999px';
    textArea.style.top = '-999999px';
    document.body.appendChild(textArea);
    textArea.focus();
    textArea.select();
    
    try {
        document.execCommand('copy');
        showCopyFeedback(target, 'Copied!');
    } catch (err) {
        showCopyFeedback(target, 'Copy failed');
    }
    
    document.body.removeChild(textArea);
}

function showCopyFeedback(target, message) {
    // Get the position of the copy button relative to the viewport
    var container = $(target).closest('pre, .filename');
    var containerRect = container[0].getBoundingClientRect();
    var copyButtonTop = containerRect.top + (container.hasClass('filename') ? container.height() / 2 : 8);
    var copyButtonRight = containerRect.right - 12;
    
    // Create a temporary feedback element positioned fixed to viewport
    var feedback = $('<div>', {
        class: 'copy-feedback',
        text: message
    }).css({
        position: 'fixed',
        top: copyButtonTop + 25 + 'px', // Position below the copy button
        left: copyButtonRight - 45 + 'px', // Align with copy button, adjust for tooltip width
        background: 'rgba(0, 0, 0, 0.9)',
        color: '#fff',
        padding: '6px 12px',
        borderRadius: '6px',
        fontSize: '12px',
        fontFamily: 'system-ui, sans-serif',
        zIndex: '10000', // Higher z-index to appear above everything
        pointerEvents: 'none',
        transform: 'translateY(-10px)',
        opacity: '0',
        transition: 'all 0.3s ease',
        whiteSpace: 'nowrap',
        boxShadow: '0 2px 8px rgba(0, 0, 0, 0.2)',
        maxWidth: '120px',
        textAlign: 'center'
    });

    
    // Append to body to avoid affecting parent containers
    $('body').append(feedback);
    
    // Check if tooltip would go off-screen and adjust position
    var feedbackRect = feedback[0].getBoundingClientRect();
    if (feedbackRect.right > window.innerWidth) {
        feedback.css('left', (window.innerWidth - feedbackRect.width - 10) + 'px');
    }
    if (feedbackRect.left < 0) {
        feedback.css('left', '10px');
    }
    if (feedbackRect.bottom > window.innerHeight) {
        feedback.css('top', (copyButtonTop - 45) + 'px'); // Show above instead
    }
    
    // Animate in
    setTimeout(function() {
        feedback.css({
            opacity: '1',
            transform: 'translateY(0)'
        });
    }, 10);
    
    // Remove after delay
    setTimeout(function() {
        feedback.css({
            opacity: '0',
            transform: 'translateY(-10px)'
        });
        setTimeout(function() {
            feedback.remove();
        }, 300);
    }, 1500);
}

/**
 * Register clipboard image paste handler for simple textareas.
 * Note: For full PageDown editors, use MarkdownEditor class instead,
 * which handles clipboard paste internally.
 */
function register_copy_clipboard($elements, callback) {
    $elements.on('paste', function(event) {
        const items = (event.clipboardData || event.originalEvent.clipboardData).items;
        const textarea = this;
        const $textarea = $(textarea);
        for (const index in items) {
            const item = items[index];
            if (item.kind === 'file' && item.type.indexOf('image') !== -1) {
                const blob = item.getAsFile();
                $textarea.prop('disabled', true);

                const uploader = (typeof DjangoPagedown !== 'undefined' && DjangoPagedown.uploadImage)
                    ? DjangoPagedown.uploadImage(blob)
                    : (function () {
                        const formData = new FormData();
                        formData.append('image', blob);
                        return fetch('/pagedown/image-upload/', { method: 'POST', body: formData })
                            .then(r => r.json())
                            .then(d => d.url);
                    })();

                uploader
                    .then(function (imageUrl) {
                        let currentMarkdown = $textarea.val();
                        const markdownImageText = '![](' + imageUrl + ')';
                        if (currentMarkdown) currentMarkdown += "\n";
                        currentMarkdown += markdownImageText;
                        $textarea.val(currentMarkdown);
                        callback?.();
                    })
                    .catch(function () {
                        alert('There was an error uploading the image.');
                    })
                    .finally(function () {
                        $textarea.prop('disabled', false).focus();
                    });

                // We only handle the first image in the clipboard data
                break;
            }
        }
    });
}

function activateBlogBoxOnClick() {
    $('.blog-box').on('click', function (e) {
        if ($(e.target).closest('.actionbar-box, .inline-comments-container, .comment-area, a, button, select, input').length) {
            return;
        }
        var $description = $(this).children('.blog-description');
        var max_height = $description.css('max-height');
        if (max_height !== 'fit-content') {
            $description.css('max-height', 'fit-content');
            $(this).css('cursor', 'auto');
            $(this).removeClass('pre-expand-blog');
            $(this).children().children('.show-more').hide();
        }
    });

    $('.blog-box').each(function () {
        var $precontent = $(this).children('.blog-description').height();
        var $content = $(this).children().children('.content-description').height();
        if ($content == undefined) {
            $content = $(this).children().children('.md-typeset').height()
        }
        if ($content > $precontent - 30) {
            $(this).addClass('pre-expand-blog');
            $(this).css('cursor', 'pointer');
        } else {
            $(this).children().children('.show-more').hide();
        }
    });
}

function changeTabParameter(newTab) {
    const url = new URL(window.location);
    const searchParams = new URLSearchParams(url.search);
    searchParams.set('tab', newTab);
    searchParams.delete('page');
    url.search = searchParams.toString();
    return url.href;
}

function submitFormWithParams($form, method) {
    const currentUrl = new URL(window.location.href);
    const searchParams = new URLSearchParams(currentUrl.search);
    const formData = $form.serialize();

    const params = new URLSearchParams(formData);

    if (searchParams.has('tab')) {
        params.set('tab', searchParams.get('tab'));
    }

    const fullUrl = currentUrl.pathname + '?' + params.toString();

    if (method === "GET") {
        window.location.href = fullUrl;
    }
    else {
        var $formToSubmit = $('<form>')
            .attr('action', fullUrl)
            .attr('method', 'POST')
            .appendTo('body');

        $formToSubmit.append($('<input>').attr({
            type: 'hidden',
            name: 'csrfmiddlewaretoken',
            value: $.cookie('csrftoken')
        }));

        $formToSubmit.submit();
    }
}

function initPagedown(maxRetries=5) {
    // There's a race condition so we want to retry several times
    let attempts = 0;

    function tryInit() {
        try {
            // make sure pagedown_init.js was loaded
            if ('DjangoPagedown' in window) {
                DjangoPagedown.init();
            } else if (attempts < maxRetries) {
                attempts++;
                setTimeout(tryInit, 1000);
            }
        } catch (error) {
            // this may happen if Markdown.xyz.js was not loaded
            if (attempts < maxRetries) {
                attempts++;
                setTimeout(tryInit, 1000);
            }
        }
    }

    setTimeout(tryInit, 100);
}

function navigateTo(url, reload_container, force_new_page=false, contestNavigation=null) {
    if (url === '#') return;
    function loadPage() {
        if (contestNavigation) {
            contestNavigation.onError();
            return;
        }
        if (window.hnStrictNavigate && !window.hnStrictNavigate(url)) return;
        window.location.href = url;
    }
    if (window.flushSubmitDraft) window.flushSubmitDraft();
    if (force_new_page) {
        loadPage();
        return;
    }

    if (!reload_container || !$(reload_container).length) {
       reload_container = "#content";
    }

    const sequence = (window.hnNavigationSequence || 0) + 1;
    window.hnNavigationSequence = sequence;
    const rail = document.querySelector('.left-sidebar[data-navigation-context]');
    const railContext = rail && rail.getAttribute('data-navigation-context');
    const railCollapsed = rail && rail.classList.contains('is-collapsed');
    if (window.currentRequest) {
        window.currentRequest.abort();
    }

    $(window).off("scroll");

    replaceLoadingPage(reload_container);

    const toUpdateElementsBeforeContent = [
        "#nav-container",
        "#media",
        ".left-sidebar",
        "#bodyend",
    ];

    let browserRequest;
    const request = {
        url: url,
        method: 'GET',
        dataType: 'html',
        success: function (data) {
            if (sequence !== window.hnNavigationSequence) return;
            // Two parses, not one per lookup: the grades pages are up to ~1 MB
            // of HTML and each $(data) re-parsed all of it. Two, not one,
            // because .left-sidebar lives inside #content, so moving it out of
            // a shared tree would gut reload_content when it falls back there.
            const $content_doc = $(data);
            const $page_doc = $(data);
            const destination = contestNavigation ? browserRequest.responseURL || url : url;
            if (contestNavigation && !contestNavigation.accepts(destination, $page_doc)) {
                loadPage();
                return;
            }
            let reload_content = $content_doc.find(reload_container).first();
            if (!reload_content.length) {
                reload_container = "#content";
                reload_content = $content_doc.find(reload_container).first();
            }

            if (reload_content.length) {
                if (!contestNavigation || !contestNavigation.fromHistory) {
                    window.history.pushState("", "", destination);
                }
                $(window).scrollTop(0);
                $("#loading-bar").stop(true, true);
                $("#loading-bar").hide().css({ width: 0});
                
                for (let elem of toUpdateElementsBeforeContent) {
                    if (contestNavigation && (elem === '#nav-container' || elem === '.left-sidebar')) continue;
                    $(elem).replaceWith($page_doc.find(elem).first());
                }

                $(reload_container).replaceWith(reload_content);
                const freshRail = document.querySelector('.left-sidebar[data-navigation-context]');
                if (freshRail && railContext === freshRail.getAttribute('data-navigation-context')) {
                    freshRail.classList.toggle('is-collapsed', !!railCollapsed);
                    const toggle = freshRail.querySelector('.hn-rail-toggle');
                    if (toggle) {
                        toggle.setAttribute('aria-expanded', String(!railCollapsed));
                        toggle.title = railCollapsed ? 'Mở rộng danh sách bài' : 'Thu gọn danh sách bài';
                        toggle.setAttribute('aria-label', toggle.title);
                    }
                }
                $("#js_media").replaceWith($page_doc.find("#js_media").first());
                if (window.initializeDjangoAce) window.initializeDjangoAce();

                $(document).prop('title', $page_doc.filter('title').text());
                renderKatex($(reload_container)[0]);
                initPagedown();
                onWindowReady();
                registerNavList();
                $('.xdsoft_datetimepicker').hide();
                if (contestNavigation) contestNavigation.onReady();
            } else {
                loadPage();
            }
        },
        error: function (xhr, status, error) {
            if (sequence === window.hnNavigationSequence && status !== 'abort') {
                loadPage();
            }
        },
        complete: function () {
            if (sequence === window.hnNavigationSequence) {
                window.currentRequest = null;
                $(reload_container).removeAttr('aria-busy');
            }
        }
    };
    if (contestNavigation) {
        request.xhr = function () {
            browserRequest = $.ajaxSettings.xhr();
            return browserRequest;
        };
    }
    window.currentRequest = $.ajax(request);
}

function isEligibleLinkToRegister($e) {
    if ($e.attr('target') === '_blank') {
        return false;
    }
    if ($e.data('initialized_navigation')) {
        return false;
    }
    const href = $e.attr('href');
    if (!href) return false;
    return (
        href.startsWith('http')
        || href.startsWith('/')
        || href.startsWith('#')
        || href.startsWith('?')
    );
};

function replaceLoadingPage(reload_container) {
    // Keep readable content until its replacement is ready.
    $(reload_container).attr('aria-busy', 'true');
}

function registerNavigation() {
    const containerMap = {
        '.left-sidebar-item': '.middle-right-content',
        '.pagination li a': '.middle-content',
        '.tabs li a': '.middle-content',
        '#control-panel a': '.middle-content',
    };

    $.each(containerMap, function(selector, target) {
        $(selector).each(function() {
            const href = $(this).attr('href');
            const force_new_page = $(this).data('force_new_page');

            if (isEligibleLinkToRegister($(this))) {
                $(this).data('initialized_navigation', true);

                $(this).on('click', function(e) {
                    // Leave modified clicks (Ctrl/Cmd/Shift/Alt, middle button)
                    // to the browser so "open in new tab" keeps working.
                    if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button !== 0) {
                        return;
                    }
                    e.preventDefault();
                    let containerSelector = null;
                    for (let key in containerMap) {
                        if ($(this).is(key)) {
                            containerSelector = containerMap[key];
                            break;
                        }
                    }
                    navigateTo(href, containerSelector, force_new_page);
                });
            }
        });
    });
}

// onWindowReady() runs on first load AND after every AJAX navigation
// (navigateTo). Anything it binds to window, document, <html> or <body> -- which
// navigation never replaces -- must therefore be bound once, or it piles up one
// copy per navigation (A03 / #98). Bind per-element things freely.
function bindWindowVisibilityOnce() {
    if (window._dmojVisibilityBound) return;
    window._dmojVisibilityBound = true;

    // http://stackoverflow.com/a/1060034/1090657
    var hidden = 'hidden';

    // Standards:
    if (hidden in document)
        document.addEventListener('visibilitychange', onchange);
    else if ((hidden = 'mozHidden') in document)
        document.addEventListener('mozvisibilitychange', onchange);
    else if ((hidden = 'webkitHidden') in document)
        document.addEventListener('webkitvisibilitychange', onchange);
    else if ((hidden = 'msHidden') in document)
        document.addEventListener('msvisibilitychange', onchange);
    // IE 9 and lower:
    else if ('onfocusin' in document)
        document.onfocusin = document.onfocusout = onchange;
    // All others:
    else
        window.onpageshow = window.onpagehide
            = window.onfocus = window.onblur = onchange;

    function onchange(evt) {
        var v = 'window-visible', h = 'window-hidden', evtMap = {
            focus: v, focusin: v, pageshow: v, blur: h, focusout: h, pagehide: h
        };

        evt = evt || window.event;
        var state;
        if (evt.type in evtMap)
            state = evtMap[evt.type];
        else
            state = document[hidden] ? h : v;

        // Toggle, do not overwrite: other code adds its own body classes.
        document.body.classList.remove(v, h);
        document.body.classList.add(state);

        if ('$' in window)
            $(window).trigger('dmoj:' + state);
    }

    // set the initial state (but only if browser supports the Page Visibility API)
    if (document[hidden] !== undefined)
        onchange({type: document[hidden] ? 'blur' : 'focus'});
}

// Bind `handler` to `event` on each matched element that does not have it yet.
// Elements that survive an AJAX navigation keep exactly one copy; elements
// inserted later by other scripts are left alone, as before.
function bindOncePerElement($elems, key, event, handler) {
    $elems.each(function () {
        var $el = $(this);
        if ($el.data(key)) return;
        $el.data(key, true).on(event, handler);
    });
}

function onWindowReady() {
    if (!document.querySelector('.contest-ranking-page') && window._hnRankingRequest) {
        const state = window._hnRankingRequest;
        state.seq++;
        if (state.xhr) state.xhr.abort();
        window._hnRankingRequest = null;
        clearInterval(window.rankingInterval);
    }
    bindWindowVisibilityOnce();

    bindOncePerElement($('form'), 'dmoj-submit-guard', 'submit', function () {
        // Prevent multiple submissions of forms, see #565
        $("input[type='submit']").prop('disabled', true);
    });

    bindOncePerElement($('a'), 'dmoj-loading-bar', 'click', function () {
        var href = $(this).attr('href');
        var target = $(this).attr('target');
        if (!href || href === '#' || href.startsWith("javascript") ||
            $(this).attr("data-featherlight") ||
            target === "_blank" ||
            href.startsWith("#")
        ) {
            return;
        }

        $("#loading-bar").show();
        $("#loading-bar").animate({ width: "100%" }, 2000, function() {
            $(this).stop(true, true);
            $(this).hide().css({ width: 0});
        });
    });

    bindOncePerElement($('a.close'), 'dmoj-close', 'click', function () {
        $(this).parent().fadeOut(200);
    });

    // One namespaced resize handler for the .tabs currently on the page,
    // replaced (not added to) on every call.
    var tabHandlers = [];
    $('.tabs').each(function () {
        var $this = $(this), $h2 = $(this).find('h2'), $ul = $(this).find('ul');
        if (!$h2.length) return;
        var cutoff = ($h2.textWidth() || 400) + 20;
        $ul.children().each(function () {
            cutoff += $(this).width();
        });
        var handler = function () {
            $this.toggleClass('tabs-no-flex', $this.width() < cutoff);
        };
        tabHandlers.push(handler);
        handler();
    });
    $(window).off('resize.dmojTabs');
    if (tabHandlers.length) {
        $(window).on('resize.dmojTabs', function () {
            tabHandlers.forEach(function (h) { h(); });
        });
    }

    register_time($('.time-with-rel'));

    if (typeof window.orientation !== 'undefined') {
        $(window).resize(function () {
            var width = Math.max(document.documentElement.clientWidth, window.innerWidth || 0);
            // $('#viewport').attr('content', width > 480 ? 'initial-scale=1' : 'width=480');
        });
    }

    $.ajaxSetup({
        beforeSend: function (xhr, settings) {
            if (!(/^(GET|HEAD|OPTIONS|TRACE)$/.test(settings.type)) && !this.crossDomain)
                xhr.setRequestHeader('X-CSRFToken', $.cookie('csrftoken'));
        }
    });

    $('.lang-dropdown-item').click(function() {
        // Scoped to the form: other pages have their own language selects
        // (submission filters, problem editors) that must not be touched.
        $('#form-lang [name="language"]').val($(this).attr('value'));
        $('#form-lang').submit();
    })
    $('#logout').on('click', () => $('#logout-form').submit());

    populateCopyButton();
    initTabbedSets();
    initDynamicContentObserver();

    $('.errorlist').each(function() {
        var errorList = $(this);
        errorList.nextAll('input, select, textarea').first().after(errorList);
    });
    register_all_toggles();
    activateBlogBoxOnClick();
    registerNavigation();
    registerPopper($('#nav-lang-icon'), $('#lang-dropdown'));
    registerPopper($('#user-links'), $('#userlink_dropdown'));
}

// Mobile submenus need an actual button: :hover is unreliable on touch screens,
// and the parent link must still navigate normally. Property handlers are
// replaced on AJAX navigation instead of accumulating listeners.
function registerMobileSubmenus() {
    document.querySelectorAll('.hn-nav-submenu-toggle').forEach(function (button) {
        button.onclick = function (event) {
            event.preventDefault();
            event.stopPropagation();
            if (!window.matchMedia('(max-width: 799.98px)').matches) return;
            var expanded = button.getAttribute('aria-expanded') !== 'true';
            button.setAttribute('aria-expanded', String(expanded));
            button.parentElement.classList.toggle('is-submenu-open', expanded);
        };
    });
}

function closeMobileNavigation(restoreFocus) {
    var toggle = document.getElementById('navicon');
    var list = document.getElementById('nav-list');
    if (!toggle || !list) return;
    list.style.display = 'none';
    toggle.setAttribute('aria-expanded', 'false');
    toggle.classList.remove('hover');
    list.querySelectorAll('.hn-nav-submenu-toggle').forEach(function (button) {
        button.setAttribute('aria-expanded', 'false');
        button.parentElement.classList.remove('is-submenu-open');
    });
    if (restoreFocus) toggle.focus();
}

function registerNavList() {
    registerMobileSubmenus();
    var $nav_list = $('#nav-list');
    $('#navicon').off('.hn-nav').on('click.hn-nav', function (event) {
        event.stopPropagation();
        if ($nav_list.is(':visible')) {
            closeMobileNavigation(false);
            this.blur();
            return;
        }
        $nav_list.show();
        $(this).attr('aria-expanded', String($nav_list.is(':visible')));
        if ($nav_list.is(':hidden'))
            $(this).blur().removeClass('hover');
        else {
            $(this).addClass('hover');
            $nav_list.find('li ul').css('left', $('#nav-list').width()).hide();
        }
    }).on('mouseenter.hn-nav', function () {
        $(this).addClass('hover');
    }).on('mouseleave.hn-nav', function () {
        $(this).removeClass('hover');
    });
    $nav_list.find('li a .nav-expand').click(function (event) {
        event.preventDefault();
        $(this).parent().siblings('ul').css('display', 'block');
    });

    $nav_list.find('li a').each(function () {
        if (!$(this).siblings('ul').length)
            return;
        $(this).on('contextmenu', function (event) {
            event.preventDefault();
        }).on('taphold', function () {
            $(this).siblings('ul').css('display', 'block');
        });
    });

    $nav_list.click(function (event) {
        event.stopPropagation();
    });

    // <html> is never replaced, so rebind rather than add (A03 / #98).
    $('html').off('click.navlist').on('click.navlist', function (event) {
        closeMobileNavigation(false);
        const picker = document.querySelector('.nav-appearance[open]');
        if (picker && !picker.contains(event.target)) picker.open = false;
    }).off('keydown.navlist').on('keydown.navlist', function (event) {
        if (event.key !== 'Escape') return;
        const picker = event.target.closest('.nav-appearance[open]');
        if (picker) {
            event.preventDefault();
            picker.open = false;
            picker.querySelector('summary').focus();
        } else if ($('#navicon').attr('aria-expanded') === 'true') {
            event.preventDefault();
            closeMobileNavigation(true);
        }
    });
}

$(function() {
    if (typeof window.currentRequest === 'undefined') {
        window.currentRequest = null;
    }
    onWindowReady();
    registerNavList();
   
    let leaving = false;
    window.addEventListener('popstate', (e) => {
        if (window.hnStrictHistory && window.hnStrictHistory()) return;
        // With a #hash this assignment fires popstate again, synchronously.
        if (leaving) return;
        leaving = true;
        window.location.href = e.currentTarget.location.href;
        leaving = false;
    });
});
