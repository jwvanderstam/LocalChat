/*
 * Settings → Account: a signed-in user changes their own password.
 *
 * POST /api/users/me/password decides; the checks here only save a round trip for
 * the mistakes a user can see for themselves. A wrong current password comes back
 * as 400, not 401, so auth.js does not mistake it for an expired session.
 *
 * API keys outlive the change, so the ones this user created are listed to review.
 */
import { escapeHtml } from './ui.js';

// Mirrors config.USER_PASSWORD_MIN_LENGTH. The server enforces it either way; this
// only lets the form say so before sending.
const MIN_LENGTH = 12;

function renderKeys(keys) {
    if (!keys.length) return '';
    const day = (value) => new Date(value).toLocaleDateString();
    return `
    <p class="small mt-3 mb-2">API keys you created still work. Revoke any you do not recognise.</p>
    <ul class="list-group">${keys.map((key) => `
      <li class="list-group-item d-flex justify-content-between align-items-center">
        <div>
          ${escapeHtml(key.name)} <code class="small">${escapeHtml(key.key_prefix)}…</code>
          <div class="small text-muted">
            ${escapeHtml(key.workspace_name)}, created ${day(key.created_at)},
            ${key.last_used_at ? `last used ${day(key.last_used_at)}` : 'never used'}
          </div>
        </div>
        <button type="button" class="btn btn-sm btn-outline-danger" data-revoke-key="${escapeHtml(key.id)}"
                data-ws="${escapeHtml(key.workspace_id)}" data-name="${escapeHtml(key.name)}">Revoke</button>
      </li>`).join('')}
    </ul>`;
}

function initAccount() {
    const form = document.getElementById('change-password-form');
    if (!form) return;
    const current = document.getElementById('current-password');
    const fresh = document.getElementById('new-password');
    const confirmation = document.getElementById('confirm-password');
    const status = document.getElementById('password-status');
    const keyList = document.getElementById('password-keys');
    let keys = [];

    function say(message, ok) {
        status.textContent = message;
        status.className = 'small ms-2 ' + (ok ? 'text-success' : 'text-danger');
    }

    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (!current.value || !fresh.value) {
            say('Fill in your current and your new password.', false);
            return;
        }
        if (fresh.value.length < MIN_LENGTH) {
            say(`The new password needs at least ${MIN_LENGTH} characters.`, false);
            return;
        }
        if (fresh.value !== confirmation.value) {
            say('The new passwords do not match.', false);
            return;
        }
        try {
            const resp = await fetch('/api/users/me/password', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    current_password: current.value,
                    new_password: fresh.value,
                }),
            });
            const data = await resp.json();
            if (!data.success) {
                say(data.message || 'The password was not changed.', false);
                return;
            }
            keys = data.keys;
        } catch (err) {
            say('The password was not changed: the server could not be reached.', false);
            return;
        }
        current.value = '';
        fresh.value = '';
        confirmation.value = '';
        keyList.innerHTML = renderKeys(keys || []);
        if (keys) {
            say('Password changed.', true);
        } else {
            say('Password changed, but the API keys you created could not be loaded. '
                + 'Ask an admin to review them.', false);
        }
    });

    keyList.addEventListener('click', async (event) => {
        const button = event.target.closest('[data-revoke-key]');
        if (!button) return;
        if (!await window.localchatConfirm({
            title: `Revoke ${button.dataset.name}?`,
            body: 'Anything using this key stops working immediately.',
            confirmText: 'Revoke',
        })) return;
        try {
            const resp = await fetch(
                `/api/workspaces/${button.dataset.ws}/keys/${button.dataset.revokeKey}`,
                { method: 'DELETE' });
            const data = await resp.json();
            if (!data.success) {
                say(resp.status === 403
                    ? 'You no longer own this workspace. Ask an owner or an admin to revoke the key.'
                    : data.message || 'The key was not revoked.', false);
                return;
            }
        } catch (err) {
            say('The key was not revoked: the server could not be reached.', false);
            return;
        }
        keys = keys.filter((key) => key.id !== button.dataset.revokeKey);
        keyList.innerHTML = renderKeys(keys);
        say('Key revoked.', true);
    });
}

initAccount();
