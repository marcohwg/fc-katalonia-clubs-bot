"""Kleine Hilfen, die mehrere Module brauchen."""


def ist_manager(member):
    """Manager = Recht "Nachrichten verwalten"/Admin oder eine Rolle mit "Manager" im Namen."""
    rechte = getattr(member, "guild_permissions", None)
    if rechte and (rechte.manage_messages or rechte.administrator):
        return True
    return any("manager" in r.name.lower() for r in getattr(member, "roles", []))
