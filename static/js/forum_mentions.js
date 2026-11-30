document.querySelectorAll('.forum-mention-picker').forEach((picker) => {
    const input = document.getElementById(picker.dataset.input);
    const suggestions = picker.querySelector('.list-group');
    const members = JSON.parse(picker.dataset.members);
    const form = input.form;
    const submittedBody = document.createElement('input');
    submittedBody.type = 'hidden';
    submittedBody.name = input.name;
    input.removeAttribute('name');
    form.appendChild(submittedBody);
    const mentions = [];
    const tokenPattern = /@\[([^\]\r\n]{1,200})\]\(([0-9]+)\)/g;
    let display = '';
    let cursor = 0;
    for (const match of input.value.matchAll(tokenPattern)) {
        display += input.value.slice(cursor, match.index);
        const label = '@' + match[1];
        mentions.push({ start: display.length, end: display.length + label.length, token: match[0] });
        display += label;
        cursor = match.index + match[0].length;
    }
    display += input.value.slice(cursor);
    input.value = display;
    let previousValue = display;
    let selection = null;
    let editSelection = null;

    function updateMentions(changeSelection) {
        const value = input.value;
        let start = 0;
        const prefixLimit = changeSelection ? changeSelection.start : previousValue.length;
        const suffixLimit = changeSelection ? changeSelection.end : 0;
        while (start < prefixLimit && start < previousValue.length && start < value.length && previousValue[start] === value[start]) {
            start++;
        }
        let oldEnd = previousValue.length;
        let newEnd = value.length;
        while (oldEnd > start && oldEnd > suffixLimit && newEnd > start && previousValue[oldEnd - 1] === value[newEnd - 1]) {
            oldEnd--;
            newEnd--;
        }
        const delta = newEnd - oldEnd;
        for (let index = mentions.length - 1; index >= 0; index--) {
            const mention = mentions[index];
            if (mention.end <= start) continue;
            if (mention.start >= oldEnd) {
                mention.start += delta;
                mention.end += delta;
            } else {
                mentions.splice(index, 1);
            }
        }
        previousValue = value;
    }

    form.addEventListener('submit', () => {
        let value = input.value;
        [...mentions].sort((a, b) => b.start - a.start).forEach((mention) => {
            value = value.slice(0, mention.start) + mention.token + value.slice(mention.end);
        });
        submittedBody.value = value;
    });

    function updateSuggestions() {
        const cursor = input.selectionStart;
        const before = input.value.slice(0, cursor);
        const match = /(?:^|\s)@([^@\n]{0,80})$/.exec(before);
        suggestions.replaceChildren();
        selection = null;
        if (!match) {
            suggestions.hidden = true;
            return;
        }
        const query = match[1].toLocaleLowerCase();
        const matches = members.filter((member) => member.name.toLocaleLowerCase().includes(query));
        selection = { start: cursor - match[1].length - 1, end: cursor };
        matches.forEach((member) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'list-group-item list-group-item-action';
            const sameName = members.filter((item) => item.name.toLocaleLowerCase() === member.name.toLocaleLowerCase());
            const duplicate = sameName.length > 1 ? ' (same name, ' + (sameName.indexOf(member) + 1) + ' of ' + sameName.length + ')' : '';
            button.textContent = '@' + member.name + duplicate;
            button.addEventListener('click', () => {
                if (!selection) return;
                const name = member.name.replace(/[\]\r\n]/g, ' ').trim() || 'Member';
                const label = '@' + name;
                const start = selection.start;
                for (let index = mentions.length - 1; index >= 0; index--) {
                    if (mentions[index].start < selection.end && mentions[index].end > start) mentions.splice(index, 1);
                }
                input.setRangeText(label + ' ', selection.start, selection.end, 'end');
                updateMentions(selection);
                mentions.push({ start: start, end: start + label.length, token: '@[' + name + '](' + member.id + ')' });
                input.focus();
                suggestions.replaceChildren();
                suggestions.hidden = true;
                selection = null;
            });
            suggestions.appendChild(button);
        });
        if (!matches.length) {
            const message = document.createElement('div');
            message.className = 'list-group-item text-muted';
            message.textContent = 'No household members found.';
            suggestions.appendChild(message);
        }
        suggestions.hidden = false;
    }

    input.addEventListener('beforeinput', () => {
        editSelection = { start: input.selectionStart, end: input.selectionEnd };
    });
    input.addEventListener('input', () => {
        updateMentions(editSelection);
        editSelection = null;
        updateSuggestions();
    });
    input.addEventListener('click', updateSuggestions);
    input.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') {
            suggestions.hidden = true;
            selection = null;
        }
    });
});
