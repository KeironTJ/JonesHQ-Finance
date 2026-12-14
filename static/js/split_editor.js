// Split editor for bank and credit-card transaction forms (templates/transactions/_split_editor.html).
// Each editor exposes element.splitEditor.reset({category, blockedReason}) for reusable modals.
(function () {
function initSplitEditor(editor) {
    const form = editor.closest('form');
    const toggle = editor.querySelector('[name="split_enabled"]');
    const body = editor.querySelector('[data-split-body]');
    const list = editor.querySelector('[data-split-list]');
    const template = editor.querySelector('[data-split-template]');
    const remainingBadge = editor.querySelector('[data-split-remaining]');
    const saveError = editor.querySelector('[data-split-save-error]');
    const blockedNote = editor.querySelector('[data-split-blocked]');
    const amountInput = document.getElementById(editor.dataset.amountInput);
    const categorySelect = document.getElementById(editor.dataset.categorySelect);
    const typeSelect = editor.dataset.typeSelect ? document.getElementById(editor.dataset.typeSelect) : null;
    const planSection = form.querySelector('.transaction-plan-link-section');
    const blockedText = editor.querySelector('[data-split-blocked-text]');
    let serverBlocked = toggle.disabled;
    const categoryWasRequired = categorySelect && categorySelect.required;

    const toPence = value => Math.round(Math.abs(parseFloat(String(value).replace(/[^0-9.\-]/g, ''))) * 100) || 0;
    const formatPounds = pence => '£' + (pence / 100).toFixed(2);

    function addLine(prefill) {
        const fragment = template.content.cloneNode(true);
        const row = fragment.querySelector('[data-split-line]');
        if (prefill) {
            if (prefill.category) row.querySelector('[name="split_category_id"]').value = prefill.category;
            if (prefill.amount) row.querySelector('[name="split_amount"]').value = prefill.amount;
        }
        list.appendChild(fragment);
        return row;
    }

    function remainingPence() {
        const allocated = Array.from(list.querySelectorAll('[data-split-amount]'))
            .reduce((sum, input) => sum + toPence(input.value), 0);
        return toPence(amountInput ? amountInput.value : 0) - allocated;
    }

    function saveErrorMessage(remaining) {
        if (list.children.length < 2) return 'Add at least two split lines before saving.';
        if (remaining > 0) return `Allocate ${formatPounds(remaining)} more before saving.`;
        if (remaining < 0) return `Reduce the split total by ${formatPounds(-remaining)} before saving.`;
        return '';
    }

    function displaySaveError(message) {
        saveError.hidden = !message;
        if (saveError.textContent !== message) saveError.textContent = message;
    }

    function updateRemaining() {
        if (!toggle.checked) return;
        const remaining = remainingPence();
        remainingBadge.className = 'badge fs-6 ' + (remaining === 0 ? 'bg-success' : 'bg-warning text-dark');
        remainingBadge.textContent = remaining === 0
            ? 'Fully allocated'
            : remaining > 0 ? formatPounds(remaining) + ' left to allocate' : formatPounds(-remaining) + ' over';
        if (!saveError.hidden) displaySaveError(saveErrorMessage(remaining));
        list.querySelectorAll('[data-split-remove]').forEach(button => {
            button.disabled = list.children.length <= 2;
        });
    }

    function setInputsEnabled(container, enabled) {
        if (!container) return;
        container.querySelectorAll('input, select, textarea, button').forEach(element => {
            element.disabled = !enabled;
        });
    }

    function render() {
        const typeBlocked = typeSelect && typeSelect.value !== 'Purchase';
        toggle.disabled = serverBlocked || typeBlocked;
        if (toggle.disabled) toggle.checked = false;
        if (blockedNote) blockedNote.hidden = !toggle.disabled;

        const enabled = toggle.checked;
        body.hidden = !enabled;
        setInputsEnabled(list, enabled);
        if (categorySelect) {
            categorySelect.disabled = enabled;
            categorySelect.required = !enabled && categoryWasRequired;
        }
        if (planSection) {
            planSection.hidden = enabled;
            setInputsEnabled(planSection, !enabled);
        }
        if (enabled) {
            if (list.children.length === 0) {
                // Start with the current category on the first line and an empty second line.
                addLine({ category: categorySelect ? categorySelect.value : '' });
                addLine();
            }
            updateRemaining();
        } else {
            displaySaveError('');
        }
    }

    toggle.addEventListener('change', render);
    if (typeSelect) typeSelect.addEventListener('change', render);
    if (amountInput) amountInput.addEventListener('input', updateRemaining);
    list.addEventListener('input', updateRemaining);
    editor.querySelector('[data-split-add]').addEventListener('click', () => {
        const remaining = remainingPence();
        addLine({ amount: remaining > 0 ? (remaining / 100).toFixed(2) : '' });
        updateRemaining();
    });
    list.addEventListener('click', event => {
        const button = event.target.closest('[data-split-remove]');
        if (!button || list.children.length <= 2) return;
        button.closest('[data-split-line]').remove();
        updateRemaining();
    });
    function validateSplit(event) {
        if (!toggle.checked) return;
        const message = saveErrorMessage(remainingPence());
        if (!message) return;
        event.preventDefault();
        displaySaveError(message);
        saveError.focus();
    }

    // Required fields can block submission before the submit event fires.
    form.addEventListener('invalid', validateSplit, true);
    form.addEventListener('submit', validateSplit);

    if (window.location.hash === '#' + editor.id && !toggle.disabled && !toggle.checked) {
        toggle.checked = true;
    }
    render();

    editor.splitEditor = {
        reset(options) {
            const settings = options || {};
            if (categorySelect) categorySelect.disabled = false;
            if (categorySelect && settings.category !== undefined) categorySelect.value = settings.category;
            list.replaceChildren();
            toggle.checked = false;
            serverBlocked = Boolean(settings.blockedReason);
            if (blockedText && settings.blockedReason) blockedText.textContent = settings.blockedReason;
            render();
        },
    };
}

document.querySelectorAll('[data-split-editor]').forEach(initSplitEditor);
})();
