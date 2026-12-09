/**
 * Quiz System JavaScript
 * Reusable utilities for quiz functionality
 */

// Quiz Timer Class
class QuizTimer {
    constructor(timeLimit, onExpire, displayElement) {
        this.timeLimit = timeLimit; // seconds
        this.onExpire = onExpire;
        this.displayElement = displayElement;
        this.startTime = Date.now();
        this.interval = null;
    }

    start() {
        this.tick(); // Initial display
        this.interval = setInterval(() => this.tick(), 1000);
    }

    tick() {
        const elapsed = Math.floor((Date.now() - this.startTime) / 1000);
        const remaining = this.timeLimit - elapsed;

        if (remaining <= 0) {
            this.expire();
        } else {
            this.updateDisplay(remaining);
        }
    }

    updateDisplay(seconds) {
        const hours = Math.floor(seconds / 3600);
        const mins = Math.floor((seconds % 3600) / 60);
        const secs = seconds % 60;

        let display;
        if (hours > 0) {
            display = hours + ':' + String(mins).padStart(2, '0') + ':' + String(secs).padStart(2, '0');
        } else {
            display = mins + ':' + String(secs).padStart(2, '0');
        }

        $(this.displayElement).text(display);

        // Warning colors
        if (seconds <= 60) {
            $(this.displayElement).removeClass('timer-warning').addClass('timer-danger');
        } else if (seconds <= 300) {
            $(this.displayElement).addClass('timer-warning');
        }
    }

    expire() {
        clearInterval(this.interval);
        this.onExpire();
    }

    stop() {
        if (this.interval) {
            clearInterval(this.interval);
        }
    }
}

// Quiz Navigator Class for prev/next navigation
class QuizNavigator {
    constructor(config) {
        this.questions = config.questions;
        this.currentIndex = config.currentIndex || 0;
        this.saveUrl = config.saveUrl;
        this.csrfToken = config.csrfToken;
        this.onQuestionChange = config.onQuestionChange || function() {};

        this.init();
    }

    init() {
        this.showQuestion(this.currentIndex);
        this.updateButtons();
        this.updateProgress();
    }

    next() {
        if (this.currentIndex < this.questions.length - 1) {
            this.saveCurrent();
            this.currentIndex++;
            this.showQuestion(this.currentIndex);
            this.updateButtons();
            this.updateProgress();
        }
    }

    prev() {
        if (this.currentIndex > 0) {
            this.saveCurrent();
            this.currentIndex--;
            this.showQuestion(this.currentIndex);
            this.updateButtons();
            this.updateProgress();
        }
    }

    goTo(index) {
        if (index >= 0 && index < this.questions.length && index !== this.currentIndex) {
            this.saveCurrent();
            this.currentIndex = index;
            this.showQuestion(this.currentIndex);
            this.updateButtons();
            this.updateProgress();
        }
    }

    showQuestion(index) {
        $('.question-card').hide();
        $('#question-' + this.questions[index].id).show();
        this.onQuestionChange(index, this.questions[index]);
    }

    updateButtons() {
        $('#prev-btn').prop('disabled', this.currentIndex === 0);
        $('#next-btn').prop('disabled', this.currentIndex === this.questions.length - 1);

        // Show/hide submit button on last question
        if (this.currentIndex === this.questions.length - 1) {
            $('#next-btn').hide();
            $('#submit-btn').show();
        } else {
            $('#next-btn').show();
            $('#submit-btn').hide();
        }
    }

    updateProgress() {
        var current = this.currentIndex + 1;
        var total = this.questions.length;
        $('#question-progress').text(current + ' / ' + total);

        // Update progress bar if exists
        var percent = (current / total) * 100;
        $('#progress-bar').css('width', percent + '%');

        // Update question indicators
        $('.question-indicator').removeClass('current');
        $('.question-indicator[data-index="' + this.currentIndex + '"]').addClass('current');
    }

    saveCurrent() {
        var questionId = this.questions[this.currentIndex].id;
        var answer = this.collectAnswer(questionId);
        this.saveAnswer(questionId, answer);
    }

    collectAnswer(questionId) {
        var $card = $('#question-' + questionId);
        var answer;

        // Radio buttons (MC/TF)
        var $radio = $card.find('input[type="radio"]:checked');
        if ($radio.length) {
            return $radio.val();
        }

        // Checkboxes (MA)
        var $checkboxes = $card.find('input[type="checkbox"]:checked');
        if ($card.find('input[type="checkbox"]').length) {
            var checked = [];
            $checkboxes.each(function() {
                checked.push($(this).val());
            });
            return JSON.stringify(checked);
        }

        // Blanks (FB) — one input per blank, saved as a JSON array in blank order
        var $blanks = $card.find('input.fb-blank');
        if ($blanks.length) {
            return collectBlankValues($blanks);
        }

        // Text input (SA)
        var $textInput = $card.find('input[type="text"].question-text');
        if ($textInput.length) {
            return $textInput.val();
        }

        // Textarea (ES)
        var $textarea = $card.find('textarea.question-text');
        if ($textarea.length) {
            return $textarea.val();
        }

        return '';
    }

    saveAnswer(questionId, answer) {
        if (!this.saveUrl) return;

        $.ajax({
            url: this.saveUrl,
            method: 'POST',
            contentType: 'application/json',
            data: JSON.stringify({
                question_id: questionId,
                answer: answer
            }),
            headers: {
                'X-CSRFToken': this.csrfToken
            }
        });
    }

    saveAll() {
        for (var i = 0; i < this.questions.length; i++) {
            var questionId = this.questions[i].id;
            var answer = this.collectAnswer(questionId);
            this.saveAnswer(questionId, answer);
        }
    }
}

// Serialize a set of FB blank inputs into the stored JSON-array format.
// Order is document order, which matches the question's blank order.
function collectBlankValues($blanks) {
    var values = [];
    $blanks.each(function() {
        values.push($(this).val() || '');
    });
    return JSON.stringify(values);
}

// Markdown toolbar helper - inserts text around selection
function insertMarkdown($textarea, before, after, placeholder) {
    var textarea = $textarea[0];
    var start = textarea.selectionStart;
    var end = textarea.selectionEnd;
    var text = textarea.value;
    var selected = text.substring(start, end) || placeholder || '';

    var newText = text.substring(0, start) + before + selected + after + text.substring(end);
    textarea.value = newText;
    $textarea.trigger('input');

    // Set cursor position
    var newCursorPos = start + before.length + selected.length;
    textarea.setSelectionRange(newCursorPos, newCursorPos);
    textarea.focus();
}

// Create markdown toolbar for choice/answer editors
function createMarkdownToolbar($textarea) {
    var $toolbar = $('<div class="markdown-toolbar-mini"></div>');

    // Toolbar buttons with their markdown syntax
    var buttons = [
        { icon: 'fa-bold', title: 'Bold', before: '**', after: '**', placeholder: 'bold text' },
        { icon: 'fa-italic', title: 'Italic', before: '*', after: '*', placeholder: 'italic text' },
        { icon: 'fa-code', title: 'Inline Code', before: '`', after: '`', placeholder: 'code' },
        { icon: 'fa-superscript', title: 'Math (inline)', before: '~', after: '~', placeholder: 'x^2' },
        { icon: 'fa-square-root-alt', title: 'Math (block)', before: '$$\n', after: '\n$$', placeholder: '\\sum_{i=1}^n i' },
        { icon: 'fa-terminal', title: 'Code Block', before: '```\n', after: '\n```', placeholder: 'code' },
        { icon: 'fa-link', title: 'Link', before: '[', after: '](url)', placeholder: 'link text' },
    ];

    buttons.forEach(function(btn) {
        var $btn = $('<button type="button" class="toolbar-btn" title="' + btn.title + '"><i class="fa ' + btn.icon + '"></i></button>');
        $btn.on('click', function(e) {
            e.preventDefault();
            insertMarkdown($textarea, btn.before, btn.after, btn.placeholder);
        });
        $toolbar.append($btn);
    });

    return $toolbar;
}

// Inline Expandable Text Editor for quiz choices/answers
// Replaces input with expanded textarea inline (like comment editor)
function expandInlineEditor($input, onCollapse) {
    // Already expanded?
    if ($input.hasClass('expanded-editor')) return;

    var originalValue = $input.val();
    var $container = $input.closest('.choice-item, .sa-answer-row');

    // Create expanded editor wrapper
    var $wrapper = $('<div class="inline-expanded-wrapper"></div>');
    var $textarea = $('<textarea class="inline-expanded-textarea" rows="5" placeholder="' + gettext('Enter your text here...') + '"></textarea>');
    $textarea.val(originalValue);

    // Add markdown toolbar
    var $toolbar = createMarkdownToolbar($textarea);

    var $actions = $('<div class="inline-expanded-actions"></div>');
    var $collapseBtn = $('<button type="button" class="btn btn-sm collapse-editor-btn" title="' + gettext('Collapse') + '"><i class="fa fa-compress"></i></button>');

    $actions.append($collapseBtn);
    $wrapper.append($toolbar);
    $wrapper.append($textarea);
    $wrapper.append($actions);

    // Hide original input and expand button, show expanded editor
    $input.addClass('expanded-editor').hide();
    $input.siblings('.expand-choice-btn, .expand-sa-btn').hide();
    $input.after($wrapper);

    // Focus textarea
    $textarea.focus();
    $textarea[0].setSelectionRange($textarea.val().length, $textarea.val().length);

    // Sync on input
    $textarea.on('input', function() {
        $input.val($textarea.val());
        $input.trigger('input');
    });

    // Collapse function
    function collapse() {
        $input.val($textarea.val());
        $input.trigger('input');
        $wrapper.remove();
        $input.removeClass('expanded-editor').show();
        $input.siblings('.expand-choice-btn, .expand-sa-btn').show();
        if (typeof onCollapse === 'function') {
            onCollapse();
        }
    }

    // Collapse button
    $collapseBtn.on('click', function(e) {
        e.preventDefault();
        collapse();
    });

    // Collapse on Escape
    $textarea.on('keydown', function(e) {
        if (e.key === 'Escape') {
            e.preventDefault();
            collapse();
        }
    });
}

// Helper function to get expandable editor (for compatibility with existing code)
function getExpandableTextEditor() {
    return {
        open: function(inputElement, title, onSave) {
            expandInlineEditor($(inputElement), onSave);
        }
    };
}

// Choice Editor for question creation/editing
// Uses inline PageDown editor for each choice text field with expand/collapse
class ChoiceEditor {
    constructor(config) {
        this.container = config.container;
        this.inputField = config.inputField; // Hidden input for JSON
        this.questionType = config.questionType;
        this.choices = config.choices || [];
        this.correctAnswers = config.correctAnswers || [];
        this.expandedEditors = {}; // Track expanded state by index
        this.radioName = 'correct_choice_' + (ChoiceEditor._nextId = (ChoiceEditor._nextId || 0) + 1);
        this.previewUrl = config.previewUrl || '/widgets/preview/blog';

        this.init();
    }

    init() {
        this.render();
        this.bindEvents();
    }

    render() {
        var html = '<div class="choice-editor">';
        html += '<div class="choice-list" id="choice-list">';

        for (var i = 0; i < this.choices.length; i++) {
            html += this.renderChoice(this.choices[i], i);
        }

        html += '</div>';
        html += '<button type="button" class="btn btn-sm btn-success add-choice-btn">';
        html += '<i class="fa fa-plus"></i> ' + gettext('Add Choice') + '</button>';
        html += '</div>';

        $(this.container).html(html);

        // Initialize auto-resize for all textareas
        $(this.container).find('.choice-text-input').each(function() {
            initAutoResizeTextarea($(this));
        });
    }

    renderChoice(choice, index) {
        var isCorrect = this.isCorrect(choice.id);
        var inputType = (this.questionType === 'MA') ? 'checkbox' : 'radio';

        var html = '<div class="choice-item" data-id="' + choice.id + '" data-index="' + index + '">';
        // Row 1: Controls and minimal textarea
        html += '<div class="choice-row-controls">';
        html += '<span class="drag-handle"><i class="fa fa-bars"></i></span>';
        html += '<input type="' + inputType + '" name="' + this.radioName + '" value="' + choice.id + '"';
        if (isCorrect) html += ' checked';
        html += ' class="correct-checkbox">';
        html += '<input type="text" class="choice-id" value="' + this.escapeHtml(choice.id) + '" title="' + gettext('Choice ID (e.g., A, B, C)') + '">';
        html += '<textarea class="choice-text-input auto-resize-textarea" rows="1" placeholder="' + gettext('Choice text') + '">' + this.escapeHtml(choice.text) + '</textarea>';
        html += '<button type="button" class="btn btn-sm expand-choice-btn" title="' + gettext('Expand with toolbar') + '"><i class="fa fa-expand"></i></button>';
        html += '<button type="button" class="btn btn-sm btn-danger remove-choice-btn"><i class="fa fa-times"></i></button>';
        html += '</div>';
        // Row 2: Expanded editor (hidden by default)
        html += '<div class="choice-expanded-editor" style="display: none;"></div>';
        html += '</div>';

        return html;
    }

    bindEvents() {
        var self = this;
        var $container = $(this.container);

        // Unbind previous events to prevent duplicates
        $container.off('click', '.add-choice-btn');
        $container.off('click', '.remove-choice-btn');
        $container.off('click', '.expand-choice-btn');
        $container.off('click', '.collapse-choice-btn');
        $container.off('input', '.choice-id');
        $container.off('input', '.choice-text-input');
        $container.off('change', '.correct-checkbox');

        // Add choice
        $container.on('click', '.add-choice-btn', function() {
            self.addChoice();
        });

        // Remove choice
        $container.on('click', '.remove-choice-btn', function() {
            var $item = $(this).closest('.choice-item');
            self.removeChoice($item.data('id'));
        });

        // Expand editor with markdown toolbar
        $container.on('click', '.expand-choice-btn', function() {
            var $item = $(this).closest('.choice-item');
            self.expandEditor($item);
        });

        // Collapse editor
        $container.on('click', '.collapse-choice-btn', function() {
            var $item = $(this).closest('.choice-item');
            self.collapseEditor($item);
        });

        // Update on ID change
        $container.on('input', '.choice-id', function() {
            self.updateFromUI();
        });

        // Update on text change
        $container.on('input', '.choice-text-input', function() {
            self.updateFromUI();
        });

        // Update on correct answer change
        $container.on('change', '.correct-checkbox', function() {
            self.updateFromUI();
        });

        // Make sortable if jQuery UI is available
        if ($.fn.sortable) {
            $container.find('.choice-list').sortable({
                handle: '.drag-handle',
                update: function() {
                    self.updateFromUI();
                }
            });
        }
    }

    expandEditor($item) {
        var $controls = $item.find('.choice-row-controls');
        var $expandedContainer = $item.find('.choice-expanded-editor');
        var $textarea = $controls.find('.choice-text-input');
        var $expandBtn = $controls.find('.expand-choice-btn');
        var index = $item.data('index');

        // Already expanded?
        if ($expandedContainer.is(':visible')) return;

        // Create the expanded editor with PageDown toolbar + preview
        var editorId = 'choice-editor-' + index + '-' + Date.now();
        var previewId = editorId + '-preview';
        var currentValue = $textarea.val();

        var expandedHtml = '<div class="wmd-wrapper choice-wmd-wrapper">';
        expandedHtml += '<div class="choice-expanded-header">';
        expandedHtml += '<div id="wmd-button-bar-' + editorId + '" class="wmd-button-bar"></div>';
        expandedHtml += '<button type="button" class="btn btn-sm collapse-choice-btn" title="' + gettext('Collapse') + '"><i class="fa fa-compress"></i></button>';
        expandedHtml += '</div>';
        expandedHtml += '<textarea id="wmd-input-' + editorId + '" class="wmd-input choice-expanded-textarea">' + this.escapeHtml(currentValue) + '</textarea>';
        expandedHtml += '</div>';
        // Preview panel
        expandedHtml += '<div id="' + previewId + '" class="dmmd-preview choice-preview" data-preview-url="' + this.previewUrl + '" data-textarea-id="wmd-input-' + editorId + '">';
        expandedHtml += '<div class="dmmd-preview-update"><i class="fa fa-refresh"></i> ' + gettext('Update Preview') + '</div>';
        expandedHtml += '<div class="dmmd-preview-content content-description"></div>';
        expandedHtml += '</div>';

        $expandedContainer.html(expandedHtml);
        $expandedContainer.show();

        // Hide the minimal textarea row but keep choice controls visible
        $textarea.hide();
        $expandBtn.hide();

        // Initialize PageDown editor if available
        var self = this;
        if (typeof Markdown !== 'undefined') {
            var converter = Markdown.getSanitizingConverter();
            if (typeof Markdown.Extra !== 'undefined') {
                Markdown.Extra.init(converter, { extensions: 'all' });
            }
            var editor = new Markdown.Editor(converter, '-' + editorId, {});
            editor.run();
            this.expandedEditors[index] = editor;
        }

        // Register preview panel
        var $preview = $('#' + previewId);
        if ($preview.length && typeof register_dmmd_preview === 'function') {
            register_dmmd_preview($preview);
        }

        // Sync expanded textarea with the minimal one
        var $expandedTextarea = $expandedContainer.find('.choice-expanded-textarea');
        $expandedTextarea.on('input', function() {
            $textarea.val($(this).val());
            self.updateFromUI();
        });

        // Enable clipboard image paste
        this.registerImagePaste($expandedTextarea[0]);

        // Focus the expanded textarea
        $expandedTextarea.focus();
    }

    collapseEditor($item) {
        var $controls = $item.find('.choice-row-controls');
        var $expandedContainer = $item.find('.choice-expanded-editor');
        var $textarea = $controls.find('.choice-text-input');
        var $expandBtn = $controls.find('.expand-choice-btn');
        var $expandedTextarea = $expandedContainer.find('.choice-expanded-textarea');
        var index = $item.data('index');

        // Sync value back
        if ($expandedTextarea.length) {
            $textarea.val($expandedTextarea.val());
            this.updateFromUI();
        }

        // Clear expanded editor
        $expandedContainer.html('').hide();
        delete this.expandedEditors[index];

        // Show minimal textarea
        $textarea.show();
        $expandBtn.show();

        // Resize the textarea
        autoResizeTextarea($textarea[0]);
    }

    addChoice() {
        var newId = this.generateId();
        this.choices.push({ id: newId, text: '' });
        this.render();
        this.bindEvents();
        this.updateHiddenField();
    }

    removeChoice(choiceId) {
        this.choices = this.choices.filter(function(c) { return c.id !== choiceId; });
        this.correctAnswers = this.correctAnswers.filter(function(id) { return id !== choiceId; });
        this.render();
        this.bindEvents();
        this.updateHiddenField();
    }

    updateFromUI() {
        var newChoices = [];
        var newCorrect = [];

        $(this.container).find('.choice-item').each(function() {
            var $item = $(this);
            // Read ID from the input field (user can edit it)
            var id = $item.find('.choice-id').val() || $item.data('id');
            var isChecked = $item.find('.correct-checkbox').is(':checked');

            // Get text from the textarea (either minimal or expanded)
            var $expandedTextarea = $item.find('.choice-expanded-textarea');
            var $minimalTextarea = $item.find('.choice-text-input');
            var text = '';
            if ($expandedTextarea.length && $expandedTextarea.is(':visible')) {
                text = $expandedTextarea.val();
            } else {
                text = $minimalTextarea.val();
            }

            // Update data-id and checkbox value to match edited ID
            $item.data('id', id);
            $item.find('.correct-checkbox').val(id);

            newChoices.push({ id: String(id), text: text });
            if (isChecked) {
                newCorrect.push(String(id));
            }
        });

        this.choices = newChoices;
        this.correctAnswers = newCorrect;
        this.updateHiddenField();
    }

    updateHiddenField() {
        var choicesJson = JSON.stringify(this.choices);
        var correctJson;

        if (this.questionType === 'MA') {
            correctJson = JSON.stringify({ answers: this.correctAnswers });
        } else {
            correctJson = JSON.stringify({ answers: this.correctAnswers[0] || '' });
        }

        $(this.inputField + '_choices').val(choicesJson);
        $(this.inputField + '_correct').val(correctJson);
    }

    isCorrect(choiceId) {
        return this.correctAnswers.indexOf(String(choiceId)) !== -1;
    }

    generateId() {
        // Generate sequential letter IDs (A, B, C, ...)
        var existingIds = this.choices.map(function(c) { return c.id.toUpperCase(); });
        var letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';

        for (var i = 0; i < letters.length; i++) {
            var letter = letters[i];
            if (existingIds.indexOf(letter) === -1) {
                return letter;
            }
        }

        // If all letters used, fallback to numbered format
        return 'A' + (this.choices.length + 1);
    }

    registerImagePaste(element) {
        element.addEventListener('paste', function(event) {
            var clipboardData = event.clipboardData || window.clipboardData;
            if (!clipboardData || !clipboardData.items) return;

            for (var i = 0; i < clipboardData.items.length; i++) {
                var item = clipboardData.items[i];
                if (item.kind === 'file' && item.type.indexOf('image/') === 0) {
                    event.preventDefault();
                    var blob = item.getAsFile();
                    var formData = new FormData();
                    formData.append('image', blob);

                    element.disabled = true;
                    var xhr = new XMLHttpRequest();
                    xhr.open('POST', '/pagedown/image-upload/', true);
                    xhr.onload = function() {
                        element.disabled = false;
                        element.focus();
                        if (xhr.status === 200) {
                            try {
                                var response = JSON.parse(xhr.responseText);
                                var markdownImg = '![](' + response.url + ')';
                                var start = element.selectionStart;
                                var end = element.selectionEnd;
                                var before = element.value.slice(0, start);
                                var after = element.value.slice(end);
                                if (before) before += '\n';
                                if (after) markdownImg += '\n';
                                element.value = before + markdownImg + after;
                                var pos = before.length + markdownImg.length;
                                element.setSelectionRange(pos, pos);
                                $(element).trigger('input');
                            } catch (e) {}
                        }
                    };
                    xhr.onerror = function() {
                        element.disabled = false;
                        element.focus();
                    };
                    xhr.send(formData);
                    break;
                }
            }
        });
    }

    escapeHtml(text) {
        var div = document.createElement('div');
        div.textContent = text || '';
        return div.innerHTML;
    }

    destroy() {
        // Clean up expanded editors
        this.expandedEditors = {};
        $(this.container).find('.choice-expanded-editor').html('');
    }
}

// Editor for Fill in the Blanks (FB) questions.
//
// An FB question is a list of independent blanks; each blank carries its own list
// of accepted answers, which keep SA's OR semantics (equivalent forms of that one
// blank). Writes {type, case_sensitive, blanks} into the hidden correct_answers
// field, which is what grade_fill_blank() reads back.
var FB_MAX_BLANKS = 20;

// Percent awarded for 1/2/3/4 correct blanks in the Vietnamese graduation-exam
// format. Mirrors FILL_LADDER_THPT in judge/models/quiz.py.
var FB_LADDER_THPT = [10, 25, 50, 100];

// Scoring modes, in the order they are offered. Values are stored in the
// question's grading_strategy field; see fill_blank_score_ratio().
var FB_STRATEGY_OPTIONS = ['all_or_nothing', 'correct_only', 'blank_weighted', 'blank_ladder'];

// English fallbacks for the editor's own copy. The templates pass translated
// strings in through `labels` — quiz.js cannot use gettext() for these, because
// statici18n only ships django.conf's djangojs catalog to the browser, so every
// gettext() call in this file resolves to its English msgid.
var FB_DEFAULT_LABELS = {
    help: 'Each blank is graded on its own. Within a blank, list only equivalent forms of the same answer (e.g. "5" and "five") — the student needs to match any one of them.',
    strategy: 'How points are awarded',
    strategyAllOrNothing: 'All blanks must be correct',
    strategyCorrectOnly: 'Only correct blanks (split evenly)',
    strategyWeighted: 'Only correct blanks (custom %)',
    strategyLadder: 'Graduation-exam ratio',
    helpAllOrNothing: 'Full points only when every blank is right; otherwise 0.',
    helpCorrectOnly: 'Every blank is worth the same share of the points.',
    helpWeighted: 'Each blank is worth the share you enter below. The shares are scaled to their own total, so they do not have to add up to 100.',
    helpLadder: 'The score depends on HOW MANY blanks are right, not which ones. A four-blank question is pre-filled with the graduation-exam ratio.',
    ladder: 'Points awarded by number of correct blanks',
    ladderRow: '%s correct',
    total: 'Total share',
    weightTitle: 'Share of the points for this blank',
    caseSensitive: 'Case Sensitive',
    addBlank: 'Add Blank',
    blankLabel: 'Blank label (optional)',
    removeBlank: 'Remove blank',
    acceptedAnswer: 'Accepted answer',
    addAlternative: 'Add alternative',
    removeAlternative: 'Remove alternative'
};

var FB_STRATEGY_LABEL_KEYS = {
    all_or_nothing: 'strategyAllOrNothing',
    correct_only: 'strategyCorrectOnly',
    blank_weighted: 'strategyWeighted',
    blank_ladder: 'strategyLadder'
};

// Default ladder for a question with `count` blanks: the graduation-exam ratio at
// four blanks, an even split otherwise. Mirrors get_fill_ladder() on the server.
function fbDefaultLadder(count) {
    if (count === FB_LADDER_THPT.length) return FB_LADDER_THPT.slice();
    var ladder = [];
    for (var i = 1; i <= count; i++) {
        ladder.push(Math.round(100 * i / count * 100) / 100);
    }
    return ladder;
}

class FillBlankEditor {
    constructor(config) {
        this.container = config.container;
        this.inputField = config.inputField; // hidden correct_answers input selector
        this.strategyField = config.strategyField; // the question's grading_strategy select
        this.blanks = (config.blanks && config.blanks.length) ? config.blanks : [{ label: '', answers: [''] }];
        this.caseSensitive = !!config.caseSensitive;
        this.answerType = config.answerType || 'exact';
        this.strategy = FB_STRATEGY_OPTIONS.indexOf(config.strategy) !== -1
            ? config.strategy : 'all_or_nothing';
        this.ladder = (config.ladder && config.ladder.length) ? config.ladder.slice() : [];
        this.labels = $.extend({}, FB_DEFAULT_LABELS, config.labels || {});

        this.render();
        this.bindEvents();
        this.updateHiddenField();
    }

    t(key) {
        return this.labels[key] || FB_DEFAULT_LABELS[key] || key;
    }

    // The ladder always has exactly one entry per blank, so the author never sees
    // a row that cannot happen and grading never falls off the end.
    resizedLadder() {
        var count = this.blanks.length;
        var fallback = fbDefaultLadder(count);
        var ladder = [];
        for (var i = 0; i < count; i++) {
            var value = parseFloat(this.ladder[i]);
            ladder.push(isNaN(value) ? fallback[i] : Math.min(100, Math.max(0, value)));
        }
        return ladder;
    }

    render() {
        var html = '<div class="fb-editor">';

        html += '<div class="fb-field">';
        html += '<span class="fb-help">' + this.escapeHtml(this.t('help')) + '</span>';
        html += '</div>';

        html += '<div class="fb-field fb-strategy-field">';
        html += '<label for="fb-strategy-select">' + this.escapeHtml(this.t('strategy')) + '</label>';
        html += '<select id="fb-strategy-select" class="fb-strategy">';
        for (var s = 0; s < FB_STRATEGY_OPTIONS.length; s++) {
            var value = FB_STRATEGY_OPTIONS[s];
            html += '<option value="' + value + '"' + (value === this.strategy ? ' selected' : '') + '>';
            html += this.escapeHtml(this.t(FB_STRATEGY_LABEL_KEYS[value])) + '</option>';
        }
        html += '</select>';
        html += '<span class="fb-help fb-strategy-help">' + this.escapeHtml(this.strategyHelp()) + '</span>';
        html += '</div>';

        html += this.renderLadder();

        html += '<div class="fb-field"><label>';
        html += '<input type="checkbox" class="fb-case-sensitive"' + (this.caseSensitive ? ' checked' : '') + '>';
        html += ' ' + this.escapeHtml(this.t('caseSensitive'));
        html += '</label></div>';

        html += '<div class="fb-blank-list">';
        for (var i = 0; i < this.blanks.length; i++) {
            html += this.renderBlank(this.blanks[i], i);
        }
        html += '</div>';

        html += '<button type="button" class="btn btn-sm btn-success fb-add-blank">';
        html += '<i class="fa fa-plus"></i> ' + this.escapeHtml(this.t('addBlank')) + '</button>';

        html += this.renderWeightTotal();
        html += '</div>';

        $(this.container).html(html);
    }

    strategyHelp() {
        switch (this.strategy) {
            case 'all_or_nothing': return this.t('helpAllOrNothing');
            case 'correct_only': return this.t('helpCorrectOnly');
            case 'blank_weighted': return this.t('helpWeighted');
            case 'blank_ladder': return this.t('helpLadder');
        }
        return '';
    }

    renderLadder() {
        if (this.strategy !== 'blank_ladder') return '';

        var ladder = this.resizedLadder();
        var html = '<div class="fb-field fb-ladder">';
        html += '<label>' + this.escapeHtml(this.t('ladder')) + '</label>';
        for (var i = 0; i < ladder.length; i++) {
            html += '<div class="fb-ladder-row">';
            html += '<span class="fb-ladder-label">' + this.escapeHtml(this.t('ladderRow').replace('%s', i + 1)) + '</span>';
            html += '<input type="number" class="fb-ladder-input" min="0" max="100" step="0.01" value="' + ladder[i] + '">';
            html += '<span class="fb-unit">%</span>';
            html += '</div>';
        }
        html += '</div>';
        return html;
    }

    // Shown only for blank_weighted: authors need to see the total they are
    // dividing by, since the shares are normalized rather than required to be 100.
    renderWeightTotal() {
        if (this.strategy !== 'blank_weighted') return '';
        var total = 0;
        for (var i = 0; i < this.blanks.length; i++) {
            var weight = parseFloat(this.blanks[i].weight);
            if (!isNaN(weight) && weight > 0) total += weight;
        }
        total = Math.round(total * 100) / 100;
        return '<div class="fb-weight-total">' + this.escapeHtml(this.t('total')) + ': ' + total + '%</div>';
    }

    renderBlank(blank, index) {
        var answers = (blank.answers && blank.answers.length) ? blank.answers : [''];

        var html = '<div class="fb-blank-item" data-index="' + index + '">';
        html += '<div class="fb-blank-head">';
        html += '<span class="drag-handle"><i class="fa fa-bars"></i></span>';
        html += '<span class="fb-blank-number">' + (index + 1) + '</span>';
        html += '<input type="text" class="fb-blank-label-input" placeholder="' + this.escapeHtml(this.t('blankLabel')) + '" value="' + this.escapeHtml(blank.label) + '">';
        if (this.strategy === 'blank_weighted') {
            var weight = parseFloat(blank.weight);
            html += '<input type="number" class="fb-blank-weight-input" min="0" step="0.01" title="' + this.escapeHtml(this.t('weightTitle')) + '" value="' + (isNaN(weight) ? '' : weight) + '">';
            html += '<span class="fb-unit">%</span>';
        }
        html += '<button type="button" class="btn btn-sm btn-danger fb-remove-blank" title="' + this.escapeHtml(this.t('removeBlank')) + '"><i class="fa fa-times"></i></button>';
        html += '</div>';

        html += '<div class="fb-answer-list">';
        for (var i = 0; i < answers.length; i++) {
            html += '<div class="fb-answer-row">';
            html += '<input type="text" class="fb-answer-input" placeholder="' + this.escapeHtml(this.t('acceptedAnswer')) + '" value="' + this.escapeHtml(answers[i]) + '">';
            html += '<button type="button" class="btn btn-sm btn-danger fb-remove-answer" title="' + this.escapeHtml(this.t('removeAlternative')) + '"><i class="fa fa-times"></i></button>';
            html += '</div>';
        }
        html += '</div>';

        html += '<button type="button" class="btn btn-sm fb-add-answer">';
        html += '<i class="fa fa-plus"></i> ' + this.escapeHtml(this.t('addAlternative')) + '</button>';
        html += '</div>';

        return html;
    }

    bindEvents() {
        var self = this;
        var $container = $(this.container);

        $container.off('.fbeditor');

        $container.on('click.fbeditor', '.fb-add-blank', function() {
            self.readFromUI();
            if (self.blanks.length >= FB_MAX_BLANKS) return;
            self.blanks.push({ label: '', answers: [''] });
            self.refresh();
        });

        $container.on('click.fbeditor', '.fb-remove-blank', function() {
            self.readFromUI();
            var index = $(this).closest('.fb-blank-item').data('index');
            if (self.blanks.length <= 1) {
                self.blanks = [{ label: '', answers: [''] }];
            } else {
                self.blanks.splice(index, 1);
            }
            self.refresh();
        });

        $container.on('click.fbeditor', '.fb-add-answer', function() {
            self.readFromUI();
            var index = $(this).closest('.fb-blank-item').data('index');
            self.blanks[index].answers.push('');
            self.refresh();
        });

        $container.on('click.fbeditor', '.fb-remove-answer', function() {
            var $row = $(this).closest('.fb-answer-row');
            var $list = $row.closest('.fb-answer-list');
            if ($list.find('.fb-answer-row').length <= 1) {
                $row.find('.fb-answer-input').val('');
            } else {
                $row.remove();
            }
            self.readFromUI();
            self.refresh();
        });

        // Changing the mode changes which controls exist, so re-render.
        $container.on('change.fbeditor', '.fb-strategy', function() {
            self.readFromUI();
            self.strategy = $(this).val();
            self.refresh();
        });

        $container.on('input.fbeditor change.fbeditor',
            '.fb-blank-label-input, .fb-answer-input, .fb-case-sensitive, .fb-ladder-input', function() {
                self.readFromUI();
                self.updateHiddenField();
            });

        // The weight total is displayed, so it has to be redrawn as weights change.
        $container.on('input.fbeditor change.fbeditor', '.fb-blank-weight-input', function() {
            self.readFromUI();
            self.updateHiddenField();
            $container.find('.fb-weight-total').replaceWith(self.renderWeightTotal());
        });

        if ($.fn.sortable) {
            $container.find('.fb-blank-list').sortable({
                handle: '.drag-handle',
                update: function() {
                    self.readFromUI();
                    self.refresh();
                }
            });
        }
    }

    refresh() {
        this.render();
        this.bindEvents();
        this.updateHiddenField();
    }

    // Read the DOM back into this.blanks. Called before any structural change so
    // nothing the author has typed is lost by the re-render.
    readFromUI() {
        var $container = $(this.container);
        var weighted = this.strategy === 'blank_weighted';
        var previous = this.blanks;

        var blanks = [];
        $container.find('.fb-blank-item').each(function(index) {
            var $item = $(this);
            var answers = [];
            $item.find('.fb-answer-input').each(function() {
                answers.push($(this).val() || '');
            });

            // The weight input only exists in blank_weighted mode; in the others
            // keep whatever was stored so switching modes does not discard it.
            var weight;
            if (weighted) {
                weight = parseFloat($item.find('.fb-blank-weight-input').val());
                if (isNaN(weight) || weight < 0) weight = 0;
            } else {
                weight = previous[index] ? previous[index].weight : undefined;
            }

            blanks.push({
                label: $item.find('.fb-blank-label-input').val() || '',
                answers: answers.length ? answers : [''],
                weight: weight
            });
        });
        if (blanks.length) {
            this.blanks = blanks;
        }

        var $ladderInputs = $container.find('.fb-ladder-input');
        if ($ladderInputs.length) {
            var ladder = [];
            $ladderInputs.each(function() {
                var value = parseFloat($(this).val());
                ladder.push(isNaN(value) ? 0 : Math.min(100, Math.max(0, value)));
            });
            this.ladder = ladder;
        }

        this.caseSensitive = $container.find('.fb-case-sensitive').is(':checked');
    }

    // Only blanks that actually have an answer are persisted — an empty row is an
    // in-progress edit, not a blank the student must fill.
    updateHiddenField() {
        var blanks = [];
        for (var i = 0; i < this.blanks.length; i++) {
            var answers = [];
            for (var j = 0; j < this.blanks[i].answers.length; j++) {
                var value = (this.blanks[i].answers[j] || '').trim();
                if (value) answers.push(value);
            }
            if (!answers.length) continue;

            var blank = {
                label: (this.blanks[i].label || '').trim(),
                answers: answers
            };
            var weight = parseFloat(this.blanks[i].weight);
            if (!isNaN(weight) && weight >= 0) blank.weight = weight;
            blanks.push(blank);
        }

        var payload = {
            type: this.answerType,
            case_sensitive: this.caseSensitive,
            blanks: blanks
        };

        // The ladder is stored against the blanks that survived, so its length
        // always matches what the grader will iterate.
        if (this.strategy === 'blank_ladder' || this.ladder.length) {
            var ladder = this.resizedLadder().slice(0, blanks.length);
            var fallback = fbDefaultLadder(blanks.length);
            while (ladder.length < blanks.length) ladder.push(fallback[ladder.length]);
            payload.ladder = ladder;
        }

        $(this.inputField).val(JSON.stringify(payload));
        if (this.strategyField) {
            $(this.strategyField).val(this.strategy);
        }
    }

    escapeHtml(text) {
        var div = document.createElement('div');
        div.textContent = text || '';
        return div.innerHTML;
    }
}

// Parse a question's stored correct_answers into FillBlankEditor config.
function parseFillBlankConfig(rawJson) {
    var config = { blanks: [], caseSensitive: false, answerType: 'exact', ladder: [] };
    if (!rawJson) return config;
    try {
        var parsed = JSON.parse(rawJson);
        if (parsed && typeof parsed === 'object') {
            config.caseSensitive = !!parsed.case_sensitive;
            config.answerType = parsed.type || 'exact';
            if (Array.isArray(parsed.ladder)) {
                config.ladder = parsed.ladder;
            }
            if (Array.isArray(parsed.blanks)) {
                config.blanks = parsed.blanks.map(function(blank) {
                    var answers = blank && blank.answers;
                    if (typeof answers === 'string') answers = [answers];
                    if (!Array.isArray(answers)) answers = [];
                    return {
                        label: (blank && blank.label) || '',
                        answers: answers.length ? answers : [''],
                        weight: blank ? blank.weight : undefined
                    };
                });
            }
        }
    } catch (e) { }
    return config;
}

// Navigation prevention
function preventNavigation(message) {
    message = message || 'You have unsaved answers. Are you sure you want to leave?';
    window.onbeforeunload = function(e) {
        e.preventDefault();
        e.returnValue = message;
        return message;
    };
}

function allowNavigation() {
    window.onbeforeunload = null;
}

// Auto-save functionality
//
// A18: an answer that cannot be saved -- offline, server hiccup, or a strict
// contest refusing it while the contestant is locked out or out of fullscreen
// -- is never dropped. It stays queued in localStorage, is retried every few
// seconds, and is put back into the page (and re-sent) after a reload, so a
// lock, a refresh or a lost connection does not lose what was typed.
function initAutoSave(config) {
    var DEBOUNCE_MS = 500;
    var RETRY_MS = 10000;
    var storageKey = 'quiz-pending:' + (config.saveUrl || '');
    var saveTimeout = null;
    var retryTimer = null;
    var pending = loadPending();
    var inflight = {};

    function loadPending() {
        try {
            return JSON.parse(window.localStorage.getItem(storageKey) || '{}') || {};
        } catch (e) {
            return {};
        }
    }

    function persist() {
        try {
            if (Object.keys(pending).length) {
                window.localStorage.setItem(storageKey, JSON.stringify(pending));
            } else {
                window.localStorage.removeItem(storageKey);
            }
        } catch (e) { /* private mode or full: the in-memory queue still retries */ }
    }

    function status(qId, text, cls) {
        $('#save-status-' + qId).text(text).removeClass('saving saved error').addClass(cls);
    }

    function scheduleRetry() {
        if (retryTimer || !Object.keys(pending).length) return;
        retryTimer = setTimeout(function() {
            retryTimer = null;
            flush();
        }, RETRY_MS);
    }

    function send(qId) {
        if (inflight[qId] || !(qId in pending)) return;
        var answer = pending[qId];
        inflight[qId] = true;
        status(qId, config.savingText || 'Saving...', 'saving');
        $.ajax({
            url: config.saveUrl,
            method: 'POST',
            contentType: 'application/json',
            data: JSON.stringify({question_id: qId, answer: answer}),
            headers: {'X-CSRFToken': config.csrfToken},
            success: function(data) {
                inflight[qId] = false;
                if (data && data.expired) {
                    delete pending[qId];
                    persist();
                    var expired = config.expiredText || 'Time expired. Your quiz will be submitted.';
                    var leave = function () { window.location.href = config.resultUrl; };
                    // In a proctored contest alert() is an in-page panel that
                    // does not block: wait for it, or the message is never seen.
                    if (window.hnStrictAlert) {
                        window.hnStrictAlert(expired).then(leave);
                    } else {
                        alert(expired);
                        leave();
                    }
                    return;
                }
                // Only forget it if nothing newer was typed meanwhile.
                if (pending[qId] === answer) delete pending[qId];
                persist();
                if (qId in pending) {
                    send(qId);
                } else {
                    status(qId, config.savedText || 'Saved', 'saved');
                }
            },
            error: function(xhr) {
                inflight[qId] = false;
                var data = null;
                try { data = JSON.parse(xhr.responseText); } catch (e) { /* not JSON */ }
                if (data && data.expired) {
                    delete pending[qId];
                    persist();
                    window.location.href = config.resultUrl;
                    return;
                }
                // Kept for later: the strict-contest gate says why, anything
                // else is a network or server problem.
                var text = (data && data.strict && data.error) ||
                    config.errorText || 'Not saved yet -- will retry';
                status(qId, text, 'error');
                scheduleRetry();
            }
        });
    }

    function flush() {
        Object.keys(pending).forEach(send);
    }

    function applyToPage(qId, answer) {
        var $card = $('#question-' + qId);
        if (!$card.length) return;
        var $radios = $card.find('input[type="radio"]');
        if ($radios.length) {
            $radios.each(function() { this.checked = this.value === answer; });
            return;
        }
        var parsed = [];
        try { parsed = JSON.parse(answer); } catch (e) { parsed = []; }
        var $boxes = $card.find('input[type="checkbox"]');
        if ($boxes.length) {
            $boxes.each(function() { this.checked = parsed.indexOf(this.value) !== -1; });
            return;
        }
        var $blanks = $card.find('input.fb-blank');
        if ($blanks.length) {
            $blanks.each(function(i) { $(this).val(parsed[i] || ''); });
            return;
        }
        $card.find('input[type="text"].question-text, textarea.question-text').first().val(answer);
    }

    function saveAnswer(questionId, answer) {
        pending[questionId] = answer;
        persist();
        clearTimeout(saveTimeout);
        saveTimeout = setTimeout(flush, DEBOUNCE_MS);
    }

    // Answers left over from an earlier page load: show them, then send them.
    Object.keys(pending).forEach(function(qId) { applyToPage(qId, pending[qId]); });
    if (Object.keys(pending).length) $(flush);

    return {
        saveAnswer: saveAnswer,
        hasPending: function() { return Object.keys(pending).length > 0; }
    };
}

// Initialize quiz taking page
function initQuiz(config) {
    var timer = null;
    var navigator = null;
    var autoSaver = null;

    // Initialize timer if time limit exists
    if (config.timeLimit && config.timeLimit > 0) {
        timer = new QuizTimer(
            config.timeLimit,
            function() {
                $('#timer-display').text(config.timeUpText || 'Time is up!');
                allowNavigation();
                $('#submit-form').submit();
            },
            '#timer-display'
        );
        timer.start();
    }

    // Initialize auto-save
    autoSaver = initAutoSave({
        saveUrl: config.saveUrl,
        csrfToken: config.csrfToken,
        resultUrl: config.resultUrl,
        savingText: config.savingText,
        savedText: config.savedText,
        errorText: config.errorText,
        expiredText: config.expiredText
    });

    // Initialize navigator if using prev/next mode
    if (config.useNavigation && config.questions) {
        navigator = new QuizNavigator({
            questions: config.questions,
            currentIndex: 0,
            saveUrl: config.saveUrl,
            csrfToken: config.csrfToken
        });

        $('#prev-btn').click(function() { navigator.prev(); });
        $('#next-btn').click(function() { navigator.next(); });
    }

    // Bind input handlers for auto-save
    $('.question-radio').on('change', function() {
        var questionId = $(this).data('question');
        var answer = $(this).val();
        autoSaver.saveAnswer(questionId, answer);
    });

    $('.question-checkbox').on('change', function() {
        var questionId = $(this).data('question');
        var checked = [];
        $('input.question-checkbox[data-question="' + questionId + '"]:checked').each(function() {
            checked.push($(this).val());
        });
        autoSaver.saveAnswer(questionId, JSON.stringify(checked));
    });

    // SA/ES: the field's own value is the whole answer.
    $('.question-text:not(.fb-blank)').on('input', function() {
        var questionId = $(this).data('question');
        var answer = $(this).val();
        autoSaver.saveAnswer(questionId, answer);
    });

    // FB: every blank of the question is saved together, as one array.
    $('.fb-blank').on('input', function() {
        var questionId = $(this).data('question');
        var $blanks = $('input.fb-blank[data-question="' + questionId + '"]');
        autoSaver.saveAnswer(questionId, collectBlankValues($blanks));
    });

    // Prevent navigation
    preventNavigation(config.leaveWarning);

    // Allow navigation on submit
    $('#submit-form').on('submit', function() {
        allowNavigation();
    });

    return {
        timer: timer,
        navigator: navigator,
        autoSaver: autoSaver
    };
}

// Auto-resize textarea based on content
function autoResizeTextarea(textarea) {
    if (!textarea) return;
    // Reset height to auto to get the correct scrollHeight
    textarea.style.height = 'auto';
    // Set minimum height (1 line)
    var minHeight = 32; // approximately 1 line with padding
    var newHeight = Math.max(textarea.scrollHeight, minHeight);
    textarea.style.height = newHeight + 'px';
}

// Initialize auto-resize for a textarea
function initAutoResizeTextarea($textarea) {
    if (!$textarea || !$textarea.length) return;

    var textarea = $textarea[0];

    // Initial resize
    autoResizeTextarea(textarea);

    // Resize on input
    $textarea.on('input', function() {
        autoResizeTextarea(this);
    });
}

// Initialize all auto-resize textareas in a container
function initAutoResizeInContainer($container) {
    $container.find('.auto-resize-textarea').each(function() {
        initAutoResizeTextarea($(this));
    });
}

// Export for use in templates
window.QuizTimer = QuizTimer;
window.QuizNavigator = QuizNavigator;
window.ChoiceEditor = ChoiceEditor;
window.initQuiz = initQuiz;
window.initAutoSave = initAutoSave;
window.preventNavigation = preventNavigation;
window.allowNavigation = allowNavigation;
window.autoResizeTextarea = autoResizeTextarea;
window.initAutoResizeTextarea = initAutoResizeTextarea;
window.initAutoResizeInContainer = initAutoResizeInContainer;
