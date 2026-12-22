"""Settings → Account, run under node: the change-password form in `account.js`.

The server decides; the form only catches what the user can see for themselves, and
must show the server's own reason when it refuses. Asserted on what the module did:
the request it sent (or did not send), the message it showed, and the fields it left.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from tests.utils.js_harness import NODE_MISSING, run_js, run_js_snippet

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(NODE_MISSING, reason="node is not installed"),
]

_URL = "/api/users/me/password"
_STATUS = "password-status"


def _submit(current: str, new: str, confirm: str, answer: dict[str, Any] | None = None):
    return run_js(
        "account.js",
        fields={"current-password": current, "new-password": new, "confirm-password": confirm},
        routes=[(_URL, answer if answer is not None else {"success": True, "keys": []})],
    )


def _posts(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [json.loads(c["body"]) for c in result["calls"] if c["url"] == _URL and c["method"] == "POST"]


def test_a_valid_change_sends_both_passwords_once():
    result = _submit("old secret", "a new password!", "a new password!")
    assert _posts(result) == [{"current_password": "old secret", "new_password": "a new password!"}]


def test_success_clears_the_form_and_says_so():
    result = _submit("old secret", "a new password!", "a new password!")
    fields = [result["values"][k] for k in ("current-password", "new-password", "confirm-password")]
    assert (fields, result["html"][_STATUS]) == (["", "", ""], "Password changed.")


def test_a_mismatched_repeat_sends_nothing():
    result = _submit("old secret", "a new password!", "a new passw0rd!")
    assert (_posts(result), result["html"][_STATUS]) == ([], "The new passwords do not match.")


@pytest.mark.parametrize(("new", "sent"), [("x" * 11, 0), ("x" * 12, 1)], ids=["11", "12"])
def test_the_length_check_sits_exactly_at_twelve(new, sent):
    assert len(_posts(_submit("old secret", new, new))) == sent


def test_an_empty_current_password_sends_nothing():
    result = _submit("", "a new password!", "a new password!")
    assert (_posts(result), result["html"][_STATUS]) == (
        [], "Fill in your current and your new password.")


def test_a_refusal_shows_the_servers_reason_and_keeps_the_form():
    result = _submit("wrong", "a new password!", "a new password!",
                     {"success": False, "message": "Current password is incorrect"})
    assert (result["html"][_STATUS], result["values"]["new-password"]) == (
        "Current password is incorrect", "a new password!")


def _key(key_id: str, name: str) -> dict[str, Any]:
    return {"id": key_id, "workspace_id": f"ws-of-{key_id}", "workspace_name": f"Space {key_id}",
            "name": name, "key_prefix": "lcw_AAAA", "created_at": "2026-08-08T10:00:00Z",
            "last_used_at": None}


_KEYS = [_key("k1", "n8n"), _key("k2", "<img src=x>")]


def _listed(html: str) -> list[str]:
    return re.findall(r'data-revoke-key="([^"]+)"', html)


def test_success_lists_every_key_the_user_created_with_its_workspace_escaped():
    html = _submit("old secret", "a new password!", "a new password!",
                   {"success": True, "keys": _KEYS})["html"]["password-keys"]
    assert (_listed(html), "Space k1" in html, "Space k2" in html, "<img" in html) == (
        ["k1", "k2"], True, True, False)


def test_a_user_without_keys_sees_no_list():
    html = _submit("old secret", "a new password!", "a new password!")["html"]["password-keys"]
    assert html == ""


def test_keys_that_could_not_be_loaded_are_not_passed_over_in_silence():
    status = _submit("old secret", "a new password!", "a new password!",
                     {"success": True, "keys": None})["html"][_STATUS]
    assert status == ("Password changed, but the API keys you created could not be loaded. "
                      "Ask an admin to review them.")


def test_a_second_change_without_keys_clears_the_first_list():
    """Left in place, its Revoke button would act on a list the page no longer has."""
    first, second = {"success": True, "keys": _KEYS}, {"success": True, "keys": None}
    html = run_js_snippet(f"""
        const route = ['{_URL}', {json.dumps(first)}];
        ROUTES.push(route);
        const fill = () => ['current-password', 'new-password', 'confirm-password']
            .forEach((id) => {{ el(id).value = 'a new password!'; }});
        const submit = () => submitted.submit[0]({{ preventDefault() {{}} }});
        await import('./account.js');
        fill(); await submit();
        const listed = el('password-keys').innerHTML;
        route[1] = {json.dumps(second)};
        fill(); await submit();
        globalThis.result = [listed, el('password-keys').innerHTML];
    """)
    assert (_listed(html[0]), html[1]) == (["k1", "k2"], "")


def _revoke_first_key(*, confirmed: bool, code: int, answer: dict[str, Any]) -> dict[str, Any]:
    """Change the password, then press Revoke on the first key listed; the server answers *code*."""
    return run_js_snippet(f"""
        ROUTES.push(['/keys/', {json.dumps(answer)}],
                    ['{_URL}', {json.dumps({"success": True, "keys": _KEYS})}]);
        for (const id of ['current-password', 'new-password', 'confirm-password'])
            el(id).value = 'a new password!';
        globalThis.localchatConfirm = async () => {json.dumps(confirmed)};
        await import('./account.js');
        await submitted.submit[0]({{ preventDefault() {{}} }});
        const stub = globalThis.fetch;
        globalThis.fetch = async (...args) => ({{ ...await stub(...args), status: {code} }});
        const button = {{ dataset: {{ revokeKey: 'k1', ws: 'ws-of-k1', name: 'n8n' }} }};
        await submitted.click[0]({{ target: {{ closest: () => button }} }});
        globalThis.result = {{
            deleted: calls.filter((c) => c.method === 'DELETE').map((c) => c.url),
            html: el('password-keys').innerHTML,
            status: el('{_STATUS}').textContent,
        }};
    """)


@pytest.mark.parametrize(("confirmed", "code", "answer", "deleted", "listed", "status"), [
    (True, 200, {"success": True}, ["/api/workspaces/ws-of-k1/keys/k1"], ["k2"], "Key revoked."),
    (True, 403, {"success": False, "message": "Access denied"},
     ["/api/workspaces/ws-of-k1/keys/k1"], ["k1", "k2"],
     "You no longer own this workspace. Ask an owner or an admin to revoke the key."),
    (True, 404, {"success": False, "message": "Key not found"},
     ["/api/workspaces/ws-of-k1/keys/k1"], ["k1", "k2"], "Key not found"),
    (True, 500, {"success": False},
     ["/api/workspaces/ws-of-k1/keys/k1"], ["k1", "k2"], "The key was not revoked."),
    (False, 200, {"success": True}, [], ["k1", "k2"], "Password changed."),
], ids=["confirmed", "not-owner", "already-revoked", "no-message", "dismissed"])
def test_revoking_a_key_takes_only_that_key_off_the_list(
        confirmed, code, answer, deleted, listed, status):
    result = _revoke_first_key(confirmed=confirmed, code=code, answer=answer)
    assert (result["deleted"], _listed(result["html"]), result["status"]) == (deleted, listed, status)
