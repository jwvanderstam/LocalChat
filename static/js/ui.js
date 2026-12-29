/**
 * ui.js — Pure rendering utilities. No mutable state; no side-effects beyond
 * building DOM nodes. Import this from conversation.js, streaming.js, and chat.js.
 */

export function escapeHtml(str) {
    return String(str).replace(/[<>&"']/g, (char) => {
        switch (char) {
            case '<': return '&lt;';
            case '>': return '&gt;';
            case '&': return '&amp;';
            case '"': return '&quot;';
            case "'": return '&#39;';
            default:  return char;
        }
    });
}

export function formatTime(timestamp) {
    const date = timestamp instanceof Date ? timestamp : new Date(timestamp);
    // An unparseable value is worse than none: new Date(undefined) yields Invalid
    // Date, whose toLocale* output is the literal string "Invalid Date".
    if (isNaN(date.getTime())) return '';

    const time = date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    const now = new Date();
    const sameDay = date.getFullYear() === now.getFullYear()
        && date.getMonth() === now.getMonth()
        && date.getDate() === now.getDate();
    // Time alone made every message in a month-old conversation read as today's:
    // the hour was right, the day was simply never shown.
    return sameDay ? time : `${date.toLocaleDateString([], { day: '2-digit', month: 'short' })} ${time}`;
}

export function scrollToBottom() {
    const el = document.getElementById('chat-messages');
    if (el) el.scrollTop = el.scrollHeight;
}

function isTableSeparator(line) {
    return /^[\s|:\-]+$/.test(line) && line.includes('-') && line.includes('|');
}

function renderTable(lines) {
    const rows = lines.map(l =>
        l.replace(/^\s*\|/, '').replace(/\|\s*$/, '').split('|').map(c => c.trim())
    );
    const ths = rows[0].map(h => `<th>${formatInline(h)}</th>`).join('');
    const trs = rows.slice(2)
        .map(row => `<tr>${row.map(c => `<td>${formatInline(c)}</td>`).join('')}</tr>`)
        .join('');
    return `<div class="message-table"><table><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table></div>`;
}

// Escapes first, so the only tags in the result are the ones added here. Code spans are
// split off before emphasis: `a ** b` is code, not bold.
function formatInline(text) {
    return escapeHtml(text).split(/(`[^`]+`)/).map((part, i) => (i % 2
        ? `<code>${part.slice(1, -1)}</code>`
        : part.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/\*(.+?)\*/g, '<em>$1</em>')
    )).join('');
}

const HEADING   = /^\s{0,3}(#{1,6})\s+(.*)$/;
const FENCE     = /^(\s*)```/;
const RULE      = /^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$/;
const LIST_ITEM = /^(\s*)(?:[-*+]|(\d{1,9})[.)])\s+(.*)$/;

function startsTable(lines, i) {
    return lines[i].includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1]);
}

function startsBlock(lines, i) {
    return [HEADING, FENCE, RULE, LIST_ITEM].some(re => re.test(lines[i])) || startsTable(lines, i);
}

// Deeper indentation than the first item nests under the item above it.
function renderList(items) {
    const { indent, number } = items[0];
    let html = '';
    for (let i = 0, next; i < items.length; i = next) {
        next = i + 1;
        while (next < items.length && items[next].indent > indent) next++;
        const children = items.slice(i + 1, next);
        html += `<li>${items[i].lines.map(formatInline).join('<br>')}`
            + `${children.length ? renderList(children) : ''}</li>`;
    }
    // The model's own numbering survives a list interrupted by a paragraph or a code block.
    return number === undefined ? `<ul>${html}</ul>` : `<ol start="${Number(number)}">${html}</ol>`;
}

// Returns the items of the list that starts at lines[i], and the first line after it.
function readList(lines, i) {
    const items = [];
    while (i < lines.length) {
        const match = !RULE.test(lines[i]) && lines[i].match(LIST_ITEM);
        if (match) {
            const [, space, number, text] = match;
            const first = items[0];
            if (first && space.length <= first.indent && (number === undefined) !== (first.number === undefined)) break;
            items.push({ indent: space.length, number, lines: [text] });
        } else if (/^\s+\S/.test(lines[i]) && !FENCE.test(lines[i])) {
            items[items.length - 1].lines.push(lines[i].trim());
        } else if (lines[i].trim() !== '' || !LIST_ITEM.test(lines[i + 1] ?? '')) {
            break;
        }
        i++;
    }
    return [items, i];
}

// The Markdown that models actually write: headings, lists, tables, code blocks and rules.
export function formatMessageText(text) {
    const lines = text.replace(/\r\n?/g, '\n').split('\n');
    const output = [];
    let i = 0;

    while (i < lines.length) {
        const line = lines[i];
        const heading = line.match(HEADING);
        const fence = line.match(FENCE);
        if (line.trim() === '') {
            i++;
        } else if (fence) {
            // An unclosed fence runs to the end, which is what a streaming answer looks like.
            const code = [];
            for (i++; i < lines.length && !FENCE.test(lines[i]); i++) {
                code.push(lines[i].startsWith(fence[1]) ? lines[i].slice(fence[1].length) : lines[i]);
            }
            i++;
            output.push(`<pre><code>${escapeHtml(code.join('\n'))}</code></pre>`);
        } else if (heading) {
            const level = Math.min(heading[1].length, 3) + 2;
            output.push(`<h${level}>${formatInline(heading[2].trim())}</h${level}>`);
            i++;
        } else if (RULE.test(line)) {
            output.push('<hr>');
            i++;
        } else if (startsTable(lines, i)) {
            const tableLines = [];
            while (i < lines.length) {
                if (lines[i].includes('|')) {
                    tableLines.push(lines[i++]);
                } else if (lines[i].trim() === '' && i + 1 < lines.length && lines[i + 1].includes('|')) {
                    i++;
                } else {
                    break;
                }
            }
            output.push(renderTable(tableLines));
        } else if (LIST_ITEM.test(line)) {
            const [items, next] = readList(lines, i);
            output.push(renderList(items));
            i = next;
        } else {
            const paragraph = [];
            do {
                paragraph.push(formatInline(lines[i++]));
            } while (i < lines.length && lines[i].trim() !== '' && !startsBlock(lines, i));
            output.push(`<p>${paragraph.join('<br>')}</p>`);
        }
    }

    return output.join('');
}

export function updateModeBadge() {
    const modeBadge    = document.getElementById('mode-badge');
    const ragToggle    = document.getElementById('rag-toggle');
    const enhanceToggle = document.getElementById('enhance-toggle');
    if (!modeBadge || !ragToggle) return;

    const isRag      = ragToggle.checked;
    const isEnhanced = enhanceToggle && enhanceToggle.checked;

    if (isEnhanced) {
        modeBadge.textContent = 'RAG + Web Enhanced';
        modeBadge.className   = 'badge bg-success';
    } else if (isRag) {
        modeBadge.textContent = 'RAG Mode: ON';
        modeBadge.className   = 'badge bg-primary';
    } else {
        modeBadge.textContent = 'Direct LLM Mode';
        modeBadge.className   = 'badge bg-secondary';
    }
}

// One entry per cited document, in first-cited order. Keyed by tier as well as name: with
// "Workspace + shared" a contribution can share its filename with a workspace document,
// and the two are different documents (GKB-3).
export function groupSources(sources) {
    const byFile = new Map();
    sources.forEach(src => {
        const shared = src.knowledge_tier === 'global';
        const key = (shared ? 'global:' : '') + src.filename;
        if (!byFile.has(key)) {
            byFile.set(key, { filename: src.filename, shared, chunk_id: src.chunk_id, url: src.url, pages: new Set() });
        }
        if (src.page_number) byFile.get(key).pages.add(src.page_number);
    });
    return byFile;
}

export function buildSourcesPanel(sources) {
    const byFile = groupSources(sources);

    // Every document source was judged weakly relevant. Saying so is the difference
    // between a citation and a coincidence: an arithmetic question used to come back
    // citing a tender document, with nothing to suggest the match meant nothing.
    const docSources = sources.filter(s => !s.url);
    const lowRelevance = docSources.length > 0 && docSources.every(s => s.low_relevance);

    const fileCount = byFile.size;

    // Footnotes rather than a disclosure. Sourcing is what separates a grounded
    // answer from a plausible one, so it is shown instead of folded behind an
    // "N sources" summary the reader has to think to open. Numbered so a source
    // can be referred to; the numbers are positional, and the answer text
    // carries no matching markers — the model does not emit them.
    const panel = document.createElement('div');
    panel.className = 'sources-panel mt-2';

    const heading = document.createElement('div');
    heading.className   = 'sources-panel-label';
    heading.textContent = fileCount === 1 ? 'Source' : 'Sources';
    panel.appendChild(heading);

    if (lowRelevance) {
        const note = document.createElement('div');
        note.className = 'small text-warning-emphasis mt-1';
        // textContent, not innerHTML: filenames reach this panel and are not ours.
        note.textContent =
            'Low relevance — nothing in your documents closely matched this question.';
        panel.appendChild(note);
    }

    const list = document.createElement('ul');
    list.className = 'list-unstyled mb-0 mt-1';

    let ordinal = 0;
    byFile.forEach(({ filename, shared, chunk_id, url, pages }) => {
        ordinal += 1;
        const li = document.createElement('li');
        li.className = 'sources-panel-item';

        const marker = document.createElement('span');
        marker.className   = 'sources-panel-marker';
        marker.textContent = String(ordinal);
        li.appendChild(marker);

        let label = escapeHtml(filename);
        if (pages.size > 0) {
            const sorted = [...pages].sort((a, b) => a - b);
            label += ` <span class="opacity-75">p.${sorted.join(', ')}</span>`;
        }
        // The same tag the Documents page uses: this citation is another project's
        // contribution, not a document in this workspace.
        if (shared) {
            label += ' <span class="badge bg-info text-dark ms-1" data-shared-globally>'
                + '<i class="bi bi-globe"></i> shared globally</span>';
        }
        const text = document.createElement('span');
        text.innerHTML = label;
        li.appendChild(text);

        // Web sources carry a url instead of a chunk_id — link out to the page
        // they were quoted from, so the citation is verifiable.
        if (url) {
            text.innerHTML = '';
            const a = document.createElement('a');
            a.href = url;
            a.target = '_blank';
            a.rel = 'noopener noreferrer';
            a.className = 'text-decoration-none';
            a.innerHTML = label;
            text.appendChild(a);
        }

        if (chunk_id) {
            const link       = document.createElement('a');
            link.href        = '#';
            link.className   = 'ms-2 text-decoration-none opacity-75';
            link.textContent = 'view';

            const contextDiv       = document.createElement('div');
            contextDiv.className   = 'chunk-context mt-1 d-none';

            link.addEventListener('click', async (e) => {
                e.preventDefault();
                if (!contextDiv.classList.contains('d-none')) {
                    contextDiv.classList.add('d-none');
                    link.textContent = 'view';
                    return;
                }
                link.textContent = '…';
                try {
                    const resp = await fetch(`/api/documents/chunks/${chunk_id}/context?window=1`);
                    const data = await resp.json();
                    if (data.success && data.chunks.length > 0) {
                        const pre = document.createElement('pre');
                        pre.className   = 'chunk-context-text p-2 rounded';
                        pre.textContent = data.chunks.map(c => c.chunk_text).join('\n\n---\n\n');
                        contextDiv.innerHTML = '';
                        contextDiv.appendChild(pre);
                        contextDiv.classList.remove('d-none');
                        link.textContent = 'hide';
                    } else {
                        link.textContent = 'view';
                    }
                } catch (_) {
                    link.textContent = 'view';
                }
            });

            li.appendChild(link);
            li.appendChild(contextDiv);
        }
        list.appendChild(li);
    });

    panel.appendChild(list);
    return panel;
}

// Drawn rather than typed. An emoji thumb renders in the reader's system font —
// a different shape, weight and colour on every platform, ignoring the theme and
// sitting at whatever size the font decides. This one inherits currentColor and
// scales with the button like every other icon in the app.
function thumbIcon(down) {
    const flip = down ? ' transform="translate(0,16) scale(1,-1)"' : '';
    return (
        '<svg width="15" height="15" viewBox="0 0 16 16" fill="none" ' +
        'stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" ' +
        'aria-hidden="true">' +
        `<g${flip}>` +
        '<path d="M5.4 7.6 8.1 1.9a1.55 1.55 0 0 1 2.25 1.9L9.7 6.4h3.05a1.4 1.4 0 0 1 1.34 1.8' +
        'l-1.28 4.3a1.55 1.55 0 0 1-1.49 1.1H5.4"/>' +
        '<rect x="1.5" y="7.1" width="3.9" height="7.1" rx="1"/>' +
        '</g></svg>'
    );
}

export function buildFeedbackBar(messageId, conversationId, sourceChunkIds) {
    const bar = document.createElement('div');
    bar.className = 'feedback-bar mt-2';

    const label       = document.createElement('span');
    label.className   = 'text-muted small me-2';
    label.textContent = 'Helpful?';
    bar.appendChild(label);

    const makeBtn = (rating, icon, title) => {
        const btn         = document.createElement('button');
        btn.className     = 'btn btn-sm feedback-btn me-1';
        btn.innerHTML     = icon;
        btn.title         = title;
        btn.dataset.rating = rating;
        btn.addEventListener('click', async () => {
            if (bar.dataset.voted) return;
            bar.dataset.voted = '1';
            btn.classList.add('active');
            try {
                const workspaceId = localStorage.getItem('localchat_active_workspace_id');
                await fetch('/api/feedback', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        ...(workspaceId ? { 'X-Workspace-ID': workspaceId } : {}),
                    },
                    body: JSON.stringify({ rating, message_id: messageId, conversation_id: conversationId, source_chunk_ids: sourceChunkIds }),
                });
            } catch (_) { /* non-critical */ }
            bar.querySelectorAll('.feedback-btn').forEach(b => { if (b !== btn) b.classList.add('dimmed'); });
        });
        return btn;
    };

    bar.appendChild(makeBtn(1,  thumbIcon(false), 'Good answer'));
    bar.appendChild(makeBtn(-1, thumbIcon(true),  'Bad answer'));
    return bar;
}

export function buildPlanTrace(plan) {
    const INTENT_COLORS = {
        factual_lookup: 'bg-primary',
        comparison:     'bg-info text-dark',
        synthesis:      'bg-warning text-dark',
        general:        'bg-secondary',
    };
    const intentColor = INTENT_COLORS[plan.intent] || 'bg-secondary';

    const details     = document.createElement('details');
    details.className = 'plan-trace mb-2';

    const summary   = document.createElement('summary');
    summary.className = 'text-muted small d-flex align-items-center gap-2';
    summary.innerHTML =
        `<span class="badge ${intentColor}" style="font-size:0.65rem">${escapeHtml(plan.intent)}</span>` +
        `<span>Reasoning trace</span>` +
        (plan.estimated_hops > 1
            ? `<span class="badge bg-light text-dark border" style="font-size:0.65rem">${escapeHtml(String(plan.estimated_hops))}-hop</span>`
            : '');
    details.appendChild(summary);

    const body = document.createElement('div');
    body.className = 'plan-trace-body mt-1 ps-2';

    if (plan.sub_questions && plan.sub_questions.length > 0) {
        const ql = document.createElement('ul');
        ql.className = 'list-unstyled mb-1';
        plan.sub_questions.forEach(q => {
            const li = document.createElement('li');
            li.className = 'small text-muted';
            li.innerHTML = `<span class="me-1">→</span>${escapeHtml(q)}`;
            ql.appendChild(li);
        });
        body.appendChild(ql);
    }

    details.appendChild(body);
    return details;
}

export function copyChatToClipboard(chatHistory) {
    if (chatHistory.length === 0) { alert('No chat history to copy'); return; }

    let text = 'LocalChat Conversation\n' + '='.repeat(50) + '\n\n';
    chatHistory.forEach(msg => {
        const ts   = new Date(msg.timestamp).toLocaleString();
        const role = msg.role === 'user' ? 'You' : 'Assistant';
        text += `[${ts}] ${role}:\n${msg.content}\n\n`;
    });
    text += '='.repeat(50) + `\nTotal messages: ${chatHistory.length}\nExported: ${new Date().toLocaleString()}`;

    const btn = document.getElementById('copy-chat-btn');
    navigator.clipboard.writeText(text).then(() => {
        if (!btn) return;
        const orig = btn.innerHTML;
        btn.innerHTML = '<i class="bi bi-check me-1"></i>Copied!';
        btn.classList.replace('btn-outline-primary', 'btn-success');
        setTimeout(() => { btn.innerHTML = orig; btn.classList.replace('btn-success', 'btn-outline-primary'); }, 2000);
    }).catch(() => alert('Failed to copy to clipboard. Please try again.'));
}
