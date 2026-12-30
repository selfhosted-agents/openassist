"""Which of an installed plugin's secrets the owner may type a value for (`docs/specs/plugins.md`).

The plugin's sealed `spec.json` decides, as it decides what its room is lent: only a secret it declares as a `token` takes a typed value,
a name it does not declare is refused, and a grant (`oauth`) is connected from the plugin's page and never typed. A spec sealed before its
secrets had rows names them in `secret_names`, and each is a token (`pages` reads it so). The value is hostd's to hold; nothing here sees one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.plugins.app.postures import Refusal
from core.plugins.domain.origin import recorded
from core.plugins.domain.secret import Secret, SecretKind

if TYPE_CHECKING:
    from core.plugins.adapters.policystore import PolicyStore

__all__ = ["typed_row"]


def typed_row(store: PolicyStore, plugin: str, name: str) -> tuple[Secret, str]:
    """The `token` row of `plugin`'s sealed spec named `name` and the source the plugin was installed from (`origin.recorded`), which hostd keeps the
    value for with its name; or the `Refusal` that says why a value for it is not taken."""
    held = store.read(plugin)
    if held is None:
        if plugin not in store.names():
            raise Refusal("missing", "no_such_plugin", "No connector by that name.")
        raise Refusal("state", "plugin_off", f"{plugin} is off: its files are missing, torn or not from one install, and a secret does not "
                                              "bring it back. Add it again.")
    spec = held.spec
    rows = spec.secrets if spec.secrets is not None else tuple(Secret(each, SecretKind.TOKEN) for each in spec.secret_names)
    for row in rows:
        if row.name != name:
            continue
        if row.kind is not SecretKind.TOKEN:
            raise Refusal("state", "not_a_typed_secret", f"{name} is a sign-in the connector asks for, not a value you type: connect it from the "
                                                          "connector's page.")
        return row, recorded(spec.origin, plugin).text
    raise Refusal("missing", "no_such_secret", f"{plugin} does not declare a secret named {name[:64]}.")
