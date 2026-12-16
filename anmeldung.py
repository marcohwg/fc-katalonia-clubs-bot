"""Anmeldung für neue Mitglieder.

Ablauf:
  1. Im Anmelde-Channel steht eine Nachricht mit dem Knopf "Jetzt anmelden" (!anmeldung postet sie).
  2. Formular: Name, Alter, PSN-Name.
  3. Hauptposition wählen (genau eine) -> bestehende Positions-Rolle (z. B. "🎯 ST"),
     nach der die Mitgliederliste gruppiert ist.
  4. Nebenpositionen wählen (beliebig viele) -> Rollen "TW (Neben)" usw. ohne Farbe/Gruppe.
  5. Bot vergibt die Rollen + "Member", nimmt "Nicht Verifiziert" weg
     und postet die Angaben in den Manager-Channel (#verwaltung).

Neue werden beim Join in #verifizieren angepingt (Knopf direkt in der Nachricht) und bekommen
eine DM mit Link dorthin. Der Ping wird nach der Anmeldung (spätestens nach 24 h) gelöscht.

/positionen: Haupt- und Nebenpositionen später ändern (für alle Mitglieder).
"""

import asyncio
import re
from datetime import datetime, timezone

import discord
from discord import app_commands

POSITIONEN = [  # Kürzel, Beschreibung, Emoji (wie bei den Rollen)
    ("TW", "Torwart", "🧤"),
    ("IV", "Innenverteidiger", "🛡️"),
    ("LV", "Linker Verteidiger", "🏃"),
    ("RV", "Rechter Verteidiger", "🏃"),
    ("ZDM", "Defensives Mittelfeld", "⚙️"),
    ("ZM", "Zentrales Mittelfeld", "🔄"),
    ("ZOM", "Offensives Mittelfeld", "🎨"),
    ("LF", "Linker Flügel", "⚡"),
    ("RF", "Rechter Flügel", "🌪️"),
    ("ST", "Stürmer", "🎯"),
]
ANMELDE_CHANNEL = "verifizieren"   # hier steht der Knopf, hier wird gepingt
MANAGER_CHANNEL = "verwaltung"   # Channelname darf Emojis davor haben


def neben_name(kuerzel):
    return f"{kuerzel} (Neben)"


# ==========================================
#  ROLLEN FINDEN
# ==========================================

def haupt_rolle(guild, kuerzel):
    """Bestehende Positions-Rolle: letztes Wort im Namen ist genau das Kürzel ("🧤 TW")."""
    for rolle in guild.roles:
        teile = rolle.name.split()
        if teile and teile[-1] == kuerzel:
            return rolle
    return None


def neben_rolle(guild, kuerzel):
    return discord.utils.get(guild.roles, name=neben_name(kuerzel))


def rolle_endet_auf(guild, text):
    for rolle in guild.roles:
        if rolle.name.strip().lower().endswith(text.lower()):
            return rolle
    return None


def member_rolle(guild):
    return rolle_endet_auf(guild, "member")


def unverifiziert_rolle(guild):
    return rolle_endet_auf(guild, "nicht verifiziert")


def anmelde_channel(guild):
    for ch in guild.text_channels:
        if ch.name.lower().endswith(ANMELDE_CHANNEL):
            return ch
    return None


# Begrüßungs-Pings, die nach der Anmeldung wieder gelöscht werden: member_id -> Nachricht
BEGRUESSUNGEN = {}


async def begruessung_loeschen(member_id):
    nachricht = BEGRUESSUNGEN.pop(member_id, None)
    if nachricht:
        try:
            await nachricht.delete()
        except discord.HTTPException:
            pass


async def neues_mitglied_begruessen(member):
    """Pingt Neue im Anmelde-Channel (mit Knopf) und schickt eine DM mit Link dorthin."""
    if member.bot:
        return
    ch = anmelde_channel(member.guild)
    if ch is None:
        print(f"[Anmeldung] Channel #{ANMELDE_CHANNEL} nicht gefunden")
        return
    # Ein anderer Bot vergibt "Nicht Verifiziert" erst kurz nach dem Join. Erst pingen, wenn der
    # Neue den Channel sehen kann - sonst kommt der Ping bei ihm nicht an.
    for _ in range(12):
        await asyncio.sleep(5)
        member = member.guild.get_member(member.id) or member
        rolle = member_rolle(member.guild)
        if rolle and rolle in member.roles:
            return  # schon angemeldet
        if ch.permissions_for(member).view_channel:
            break
    try:
        nachricht = await ch.send(
            f"👋 {member.mention} **Willkommen bei FC Katalonia!** Klick auf **Jetzt anmelden**, "
            "um freigeschaltet zu werden.",
            view=AnmeldeStart(), allowed_mentions=discord.AllowedMentions(users=True))
        BEGRUESSUNGEN[member.id] = nachricht
        # Spätestens nach 24 Stunden aufräumen, auch wenn die Anmeldung nie abgeschlossen wird
        asyncio.get_running_loop().call_later(
            24 * 3600, lambda: asyncio.ensure_future(begruessung_loeschen(member.id)))
    except discord.HTTPException as fehler:
        print(f"[Anmeldung] Begrüßung fehlgeschlagen: {fehler!r}")
    try:
        embed = discord.Embed(
            title=f"👋 Willkommen bei {member.guild.name}!", color=discord.Color.gold(),
            description=f"Damit du alle Channels siehst, melde dich kurz an:\n\n"
                        f"**➡️ [Hier klicken – zur Anmeldung]({ch.jump_url})**\n\n"
                        "Dort auf **Jetzt anmelden** klicken, Name, Alter, PSN-Name eintragen "
                        "und deine Positionen wählen. Dauert 1 Minute.")
        await member.send(embed=embed)
    except discord.HTTPException:
        pass  # DMs vom Server ausgeschaltet


def manager_channel(guild):
    for ch in guild.text_channels:
        if ch.name.lower().endswith(MANAGER_CHANNEL):
            return ch
    return None


async def neben_rollen_anlegen(guild):
    """Legt fehlende "XY (Neben)"-Rollen an: keine Rechte, keine Farbe, nicht getrennt angezeigt."""
    neu = []
    for kuerzel, _, _ in POSITIONEN:
        if neben_rolle(guild, kuerzel) is None:
            await guild.create_role(name=neben_name(kuerzel), permissions=discord.Permissions.none(),
                                    hoist=False, mentionable=False,
                                    reason="Nebenpositionen für die Anmeldung")
            neu.append(neben_name(kuerzel))
    return neu


async def positionen_setzen(member, haupt, neben):
    """Entfernt alle alten Positions-Rollen und setzt Haupt- und Nebenpositionen neu."""
    guild = member.guild
    alle = set()
    for kuerzel, _, _ in POSITIONEN:
        for rolle in (haupt_rolle(guild, kuerzel), neben_rolle(guild, kuerzel)):
            if rolle:
                alle.add(rolle)
    soll = {haupt_rolle(guild, haupt)} | {neben_rolle(guild, k) for k in neben}
    fehlend = [k for k in [haupt] + list(neben)
               if (haupt_rolle(guild, k) if k == haupt else neben_rolle(guild, k)) is None]
    soll.discard(None)
    weg = [r for r in member.roles if r in alle and r not in soll]
    dazu = [r for r in soll if r not in member.roles]
    if weg:
        await member.remove_roles(*weg, reason="Positionen geändert")
    if dazu:
        await member.add_roles(*dazu, reason="Positionen gewählt")
    return fehlend


# ==========================================
#  POSITIONS-AUSWAHL (2 Schritte)
# ==========================================

def _optionen(ausser=None):
    return [discord.SelectOption(label=f"{k} – {text}", value=k, emoji=emoji)
            for k, text, emoji in POSITIONEN if k != ausser]


class PositionsWahl(discord.ui.View):
    """Schritt 1: Hauptposition, Schritt 2: Nebenpositionen. angaben=None -> nur /positionen."""

    def __init__(self, nutzer_id, angaben=None):
        super().__init__(timeout=600)
        self.nutzer_id = nutzer_id
        self.angaben = angaben
        self.haupt = None
        self.neben = []
        self.schritt_haupt()

    def text(self):
        if self.haupt is None:
            return "**Schritt 1/2: Was ist deine Hauptposition?**\nNach ihr wirst du in der Mitgliederliste einsortiert."
        return (f"Hauptposition: **{self.haupt}**\n\n**Schritt 2/2: Welche Positionen spielst du noch?**\n"
                "Mehrere möglich. Keine? Dann direkt auf **Fertig** klicken.")

    def schritt_haupt(self):
        self.clear_items()
        auswahl = discord.ui.Select(placeholder="Hauptposition wählen …", min_values=1, max_values=1,
                                    options=_optionen())
        auswahl.callback = self.haupt_gewaehlt
        self.add_item(auswahl)

    def schritt_neben(self):
        self.clear_items()
        optionen = _optionen(ausser=self.haupt)
        for o in optionen:
            o.default = o.value in self.neben
        auswahl = discord.ui.Select(placeholder="Nebenpositionen wählen (optional) …", min_values=0,
                                    max_values=len(optionen), options=optionen)
        auswahl.callback = self.neben_gewaehlt
        self.add_item(auswahl)
        zurueck = discord.ui.Button(label="Zurück", emoji="↩️", style=discord.ButtonStyle.secondary)
        zurueck.callback = self.zurueck
        fertig = discord.ui.Button(label="Fertig", emoji="✅", style=discord.ButtonStyle.success)
        fertig.callback = self.fertig
        self.add_item(zurueck)
        self.add_item(fertig)

    async def interaction_check(self, interaction):
        return interaction.user.id == self.nutzer_id

    async def haupt_gewaehlt(self, interaction):
        self.haupt = interaction.data["values"][0]
        self.neben = [k for k in self.neben if k != self.haupt]
        self.schritt_neben()
        await interaction.response.edit_message(content=self.text(), view=self)

    async def neben_gewaehlt(self, interaction):
        self.neben = list(interaction.data["values"])
        await interaction.response.defer()

    async def zurueck(self, interaction):
        self.haupt = None
        self.schritt_haupt()
        await interaction.response.edit_message(content=self.text(), view=self)

    async def fertig(self, interaction):
        self.stop()
        await interaction.response.edit_message(content="⏳ Einen Moment …", view=None)
        member = interaction.user
        guild = interaction.guild
        reihenfolge = [k for k, _, _ in POSITIONEN]
        neben = sorted(self.neben, key=reihenfolge.index)
        try:
            fehlend = await positionen_setzen(member, self.haupt, neben)
            if self.angaben is not None:
                rolle = member_rolle(guild)
                if rolle and rolle not in member.roles:
                    await member.add_roles(rolle, reason="Anmeldung abgeschlossen")
                alt = unverifiziert_rolle(guild)
                if alt and alt in member.roles:
                    await member.remove_roles(alt, reason="Anmeldung abgeschlossen")
        except discord.Forbidden:
            await interaction.edit_original_response(
                content="❌ Der Bot darf die Rollen nicht vergeben. Bitte einem Manager Bescheid sagen "
                        "(die Bot-Rolle muss in den Servereinstellungen über den Positions-Rollen stehen).")
            print("[Anmeldung] Forbidden: Bot-Rolle steht zu tief")
            return
        if fehlend:
            print(f"[Anmeldung] Rollen nicht gefunden: {fehlend} – !anmeldung ausführen")

        neben_text = ", ".join(neben) or "keine"
        if self.angaben is None:
            await interaction.edit_original_response(
                content=f"✅ Gespeichert! Hauptposition: **{self.haupt}** · Nebenpositionen: **{neben_text}**")
            return

        await interaction.edit_original_response(
            content=f"✅ **Willkommen bei FC Katalonia, {self.angaben['name']}!**\n"
                    f"Hauptposition: **{self.haupt}** · Nebenpositionen: **{neben_text}**\n"
                    "Du siehst jetzt alle Channels. Positionen ändern geht jederzeit mit `/positionen`.")
        await bericht_an_manager(member, self.angaben, self.haupt, neben)
        await begruessung_loeschen(member.id)


async def bericht_an_manager(member, angaben, haupt, neben):
    ch = manager_channel(member.guild)
    if ch is None:
        print(f"[Anmeldung] Channel #{MANAGER_CHANNEL} nicht gefunden")
        return
    embed = discord.Embed(title="🆕 Neues Mitglied", color=discord.Color.green(),
                          timestamp=datetime.now(timezone.utc))
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="Discord", value=f"{member.mention}\n`{member}`", inline=True)
    embed.add_field(name="Name", value=angaben["name"], inline=True)
    embed.add_field(name="Alter", value=angaben["alter"], inline=True)
    embed.add_field(name="PSN-Name", value=angaben["psn"], inline=True)
    embed.add_field(name="Hauptposition", value=haupt, inline=True)
    embed.add_field(name="Nebenpositionen", value=", ".join(neben) or "keine", inline=True)
    embed.set_footer(text=f"Discord-Konto erstellt am {member.created_at:%d.%m.%Y}")
    try:
        await ch.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException as fehler:
        print(f"[Anmeldung] Bericht fehlgeschlagen: {fehler!r}")


# ==========================================
#  FORMULAR
# ==========================================

class AnmeldeFormular(discord.ui.Modal, title="Anmeldung FC Katalonia"):
    name = discord.ui.TextInput(label="Name", placeholder="z. B. Marco", max_length=40)
    alter = discord.ui.TextInput(label="Alter", placeholder="z. B. 21", max_length=3)
    psn = discord.ui.TextInput(label="PSN-Name (genau wie im Spiel)", placeholder="z. B. DaIMiIR",
                               min_length=3, max_length=20)

    async def on_submit(self, interaction: discord.Interaction):
        alter = self.alter.value.strip()
        if not re.fullmatch(r"\d{1,2}", alter) or not 6 <= int(alter) <= 99:
            await interaction.response.send_message(
                "❌ Bitte gib dein Alter als Zahl ein (z. B. 21).", view=NochmalView(), ephemeral=True)
            return
        angaben = {"name": self.name.value.strip(), "alter": alter, "psn": self.psn.value.strip()}
        view = PositionsWahl(interaction.user.id, angaben)
        await interaction.response.send_message(view.text(), view=view, ephemeral=True)


class NochmalView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=600)

    @discord.ui.button(label="Nochmal ausfüllen", emoji="📝", style=discord.ButtonStyle.primary)
    async def nochmal(self, interaction, button):
        await interaction.response.send_modal(AnmeldeFormular())


class AnmeldeStart(discord.ui.View):
    """Dauerhafter Knopf im Anmelde-Channel (funktioniert auch nach Bot-Neustarts)."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Jetzt anmelden", emoji="📝", style=discord.ButtonStyle.success,
                       custom_id="anmeldung_start")
    async def start(self, interaction: discord.Interaction, button):
        rolle = member_rolle(interaction.guild)
        if rolle and rolle in interaction.user.roles:
            await interaction.response.send_message(
                "Du bist schon angemeldet ✅ Positionen ändern: `/positionen`", ephemeral=True)
            return
        await interaction.response.send_modal(AnmeldeFormular())


def anmelde_embed():
    embed = discord.Embed(
        title="👋 Willkommen bei FC Katalonia!",
        color=discord.Color.gold(),
        description=("Bevor es losgeht, melde dich kurz an:\n\n"
                     "**1.** Klick auf **Jetzt anmelden**\n"
                     "**2.** Name, Alter und PSN-Name eintragen\n"
                     "**3.** Haupt- und Nebenpositionen wählen\n\n"
                     "Danach siehst du alle Channels. Deine Angaben sehen nur die Manager."))
    return embed


# ==========================================
#  EINBINDEN
# ==========================================

def richte_anmeldung_ein(bot):
    """Aus bot.py aufrufen, bevor bot.run(...) kommt."""
    registriert = False

    @bot.listen("on_ready")
    async def knopf_registrieren():
        nonlocal registriert
        if not registriert:
            bot.add_view(AnmeldeStart())
            registriert = True

    @bot.listen("on_member_join")
    async def begruessen(member):
        await neues_mitglied_begruessen(member)

    @bot.listen("on_member_remove")
    async def verlassen(member):
        await begruessung_loeschen(member.id)

    @bot.command(name="anmeldung")
    @commands_has_manage_guild()
    async def anmeldung(ctx):
        """Postet die Anmelde-Nachricht in diesen Channel und legt die Neben-Rollen an."""
        try:
            await ctx.message.delete()
        except discord.HTTPException:
            pass
        neu = await neben_rollen_anlegen(ctx.guild)
        await ctx.send(embed=anmelde_embed(), view=AnmeldeStart())
        fehlend = [k for k, _, _ in POSITIONEN if haupt_rolle(ctx.guild, k) is None]
        hinweise = []
        if neu:
            hinweise.append(f"Neue Rollen angelegt: {', '.join(neu)}")
        if fehlend:
            hinweise.append(f"⚠️ Positions-Rollen nicht gefunden: {', '.join(fehlend)}")
        if member_rolle(ctx.guild) is None:
            hinweise.append("⚠️ Rolle „Member“ nicht gefunden")
        if manager_channel(ctx.guild) is None:
            hinweise.append(f"⚠️ Channel #{MANAGER_CHANNEL} fehlt – dort landen die Anmeldungen")
        if hinweise:
            try:
                await ctx.author.send("**Anmeldung eingerichtet**\n" + "\n".join(hinweise))
            except discord.HTTPException:
                print("[Anmeldung] " + " | ".join(hinweise))

    @bot.command(name="aufraeumen")
    @commands_has_manage_guild()
    async def aufraeumen(ctx):
        """Nimmt "Nicht Verifiziert" bei allen weg, die schon Member sind."""
        guild = ctx.guild
        alt, mitglied = unverifiziert_rolle(guild), member_rolle(guild)
        if alt is None or mitglied is None:
            await ctx.send("❌ Rolle „Nicht Verifiziert“ oder „Member“ nicht gefunden.")
            return
        if not guild.chunked:
            await guild.chunk()
        betroffen = [m for m in alt.members if mitglied in m.roles]
        status = await ctx.send(f"⏳ Entferne „{alt.name}“ bei {len(betroffen)} Mitgliedern …")
        fehler = 0
        for i, m in enumerate(betroffen, 1):
            try:
                await m.remove_roles(alt, reason=f"!aufraeumen von {ctx.author}")
            except discord.HTTPException:
                fehler += 1
            if i % 25 == 0:
                await status.edit(content=f"⏳ {i}/{len(betroffen)} erledigt …")
        uebrig = len([m for m in alt.members if mitglied not in m.roles])
        await status.edit(content=f"✅ Fertig: „{alt.name}“ bei {len(betroffen) - fehler} Mitgliedern entfernt"
                                  + (f", {fehler} Fehler" if fehler else "")
                                  + f". {uebrig} noch nicht angemeldete behalten die Rolle.")

    @bot.tree.command(name="positionen", description="Haupt- und Nebenpositionen ändern")
    async def positionen(interaction: discord.Interaction):
        view = PositionsWahl(interaction.user.id)
        await interaction.response.send_message(view.text(), view=view, ephemeral=True)


def commands_has_manage_guild():
    from discord.ext import commands
    return commands.has_permissions(manage_guild=True)
