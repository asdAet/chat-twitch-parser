from __future__ import annotations

DEFAULT_FILTERS: dict = {
    "name_query": "",
    "name_list": [],
    "only_owner": False,
    "only_mod": False,
    "only_vip": False,
    "only_sub": False,
    "hide_bots": False,
}


def passes_filters(msg: dict, filters: dict | None = None) -> bool:
    """Return whether a chat message passes the shared UI/relay filter set."""
    active = filters or DEFAULT_FILTERS
    display = (msg.get("display") or msg.get("user") or "").lower()

    name_query = (active.get("name_query") or "").strip().lower()
    if name_query and name_query not in display:
        return False

    names = {str(name).lower() for name in (active.get("name_list") or [])}
    if names and display not in names:
        return False

    role_flags = []
    if active.get("only_owner"):
        role_flags.append(bool(msg.get("is_owner")))
    if active.get("only_mod"):
        role_flags.append(bool(msg.get("is_mod") or msg.get("is_owner")))
    if active.get("only_vip"):
        role_flags.append(bool(msg.get("is_vip")))
    if active.get("only_sub"):
        role_flags.append(bool(msg.get("is_sub")))
    if role_flags and not any(role_flags):
        return False

    if active.get("hide_bots"):
        username = (msg.get("user") or "").lower()
        if "bot" in username or username.endswith("bot"):
            return False

    return True
