import asyncio
import os
import discord
from discord.ext import commands
import random
import re
from aufstellung_bild import erstelle_bild
from ea_statistik import richte_statistik_ein
from anmeldung import richte_anmeldung_ein
from wochenwertung import richte_wochenwertung_ein
from karten import richte_karten_ein

intents = discord.Intents.default()
intents.message_content = True
intents.members = True 
bot = commands.Bot(command_prefix="!", intents=intents)

# HIER DEINE RICHTIGE ROLLEN-ID FEST EINGETRAGEN
ROLLEN_ID = 1487152872331153448 

POSITIONS = [
    discord.SelectOption(label="Torwart (TW)", value="TW", emoji="🧤"),
    discord.SelectOption(label="Innenverteidiger (IV)", value="IV", emoji="🛡️"),
    discord.SelectOption(label="Außenverteidiger (LV/RV)", value="AV", emoji="🏃"),
    discord.SelectOption(label="Defensives Mittelfeld (ZDM)", value="ZDM", emoji="🧠"),
    discord.SelectOption(label="Zentrales Mittelfeld (ZM)", value="ZM", emoji="🔄"),
    discord.SelectOption(label="Zentrales Offensives Mittelfeld (ZOM)", value="ZOM", emoji="🪄"), # ZOM HIER HINZUGEFÜGT
    discord.SelectOption(label="Flügelspieler (LF/RF)", value="Flügel", emoji="⚡"),
    discord.SelectOption(label="Stürmer (ST)", value="ST", emoji="⚽")
]

# ==========================================
#  GEMEINSAME ELEMENTE (DROPDOWNS)
# ==========================================

# Die Anmelde-Listen werden NUR in der Nachricht selbst gespeichert (Mention + Position).
# So funktionieren die Knöpfe auch nach einem Neustart des Bots weiter.
# Formate einer Zeile: "1. **[Name](https://discord.com/users/ID)** (POS)"  (aktuell)
#                       "1. <@ID> (POS)"  und  "1. **Name** (POS)"   (ältere Nachrichten)
EINTRAG_MUSTER = re.compile(
    r"^\d+\.\s+(?:\*\*\[(?P<lname>.+?)\]\(https://discord\.com/users/(?P<lid>\d+)\)\*\*"
    r"|<@!?(?P<mid>\d+)>|\*\*(?P<bname>.+?)\*\*)\s+\((?P<pos>[^()]*)\)\s*$")


def sauberer_name(name):
    """Zeichen raus, die Fett/Link-Formatierung kaputt machen würden."""
    return re.sub(r"[*\[\]`]", "", name or "").strip() or "?"


def lies_teilnehmer(nachricht):
    """Liest die Teilnehmer aus dem ersten Feld des Embeds: Liste von {id, name, pos}."""
    if not nachricht.embeds or not nachricht.embeds[0].fields:
        return []
    felder = nachricht.embeds[0].fields
    # erstes Feld + Fortsetzungsfelder (bei vielen Anmeldungen, Discord erlaubt nur 1024 Zeichen je Feld)
    text = "\n".join([felder[0].value or ""] + [f.value or "" for f in felder[1:] if f.name.startswith(FORTSETZUNG)])
    teilnehmer = []
    for zeile in text.splitlines():
        t = EINTRAG_MUSTER.match(zeile.strip())
        if t:
            uid = t["lid"] or t["mid"]
            teilnehmer.append({"id": int(uid) if uid else None, "name": t["lname"] or t["bname"], "pos": t["pos"]})
    return teilnehmer


FORTSETZUNG = "↳ Fortsetzung"


def teilnehmer_felder(embed, titel, teilnehmer, leer):
    """Hängt die Teilnehmerliste an – bei Bedarf auf mehrere Felder verteilt (max. 1024 Zeichen je Feld)."""
    if not teilnehmer:
        embed.add_field(name=titel, value=leer, inline=False)
        return
    stueck, laenge, erstes = [], 0, True
    for zeile in teilnehmer_text(teilnehmer).splitlines():
        if stueck and laenge + len(zeile) + 1 > 1000:
            embed.add_field(name=titel if erstes else FORTSETZUNG, value="\n".join(stueck), inline=False)
            stueck, laenge, erstes = [], 0, False
        stueck.append(zeile)
        laenge += len(zeile) + 1
    embed.add_field(name=titel if erstes else FORTSETZUNG, value="\n".join(stueck), inline=False)


def teilnehmer_text(teilnehmer):
    zeilen = []
    for i, t in enumerate(teilnehmer, start=1):
        wer = anzeige(t)
        zeilen.append(f"{i}. {wer} ({t['pos']})")
    return "\n".join(zeilen)


def anzeige(t):
    """Name immer als Text (Mentions zeigt Discord nicht an, wenn die Person nicht geladen ist)."""
    if t["id"] and t["name"]:
        return f"**[{sauberer_name(t['name'])}](https://discord.com/users/{t['id']})**"
    if t["id"]:
        return f"<@{t['id']}>"
    return f"**{t['name']}**"


def namen_auffrischen(teilnehmer, guild):
    """Ältere Einträge, die nur eine ID haben, bekommen ihren Namen (falls noch auf dem Server)."""
    for t in teilnehmer:
        if t["id"] and not t["name"] and guild is not None:
            m = guild.get_member(t["id"])
            if m:
                t["name"] = m.display_name
    return teilnehmer


def ist_person(eintrag, user):
    """Neue Einträge per ID, alte Einträge (vor dem Umbau) per Anzeigename."""
    if eintrag["id"] is not None:
        return eintrag["id"] == user.id
    return eintrag["name"] == user.display_name


ABSAGE_FELD = "Kann nicht:"
ABSAGE_MUSTER = re.compile(r"^•\s+\[(?P<name>.+?)\]\(https://discord\.com/users/(?P<id>\d+)\)\s*$")


def lies_absagen(nachricht):
    """Liste von {id, name} aus dem Feld "Kann nicht:" (nur bei !termin)."""
    if not nachricht.embeds:
        return []
    absagen = []
    for feld in nachricht.embeds[0].fields:
        if feld.name == ABSAGE_FELD:
            for zeile in (feld.value or "").splitlines():
                t = ABSAGE_MUSTER.match(zeile.strip())
                if t:
                    absagen.append({"id": int(t["id"]), "name": t["name"]})
    return absagen


STARTELF_PRAEFIX = "Startelf · "
STARTELF_MUSTER = re.compile(r"^(?P<slot>[A-Za-zÄÖÜäöü]+):\s+(?:\[(?P<name>.+?)\]\(https://discord\.com/users/(?P<id>\d+)\)|–)\s*$")


def lies_startelf(nachricht):
    """(formation, [{slot, id, name}]) aus dem Feld "Startelf · <Formation>" oder None."""
    if not nachricht.embeds:
        return None
    for feld in nachricht.embeds[0].fields:
        if feld.name.startswith(STARTELF_PRAEFIX):
            plaetze = []
            for zeile in (feld.value or "").splitlines():
                t = STARTELF_MUSTER.match(zeile.strip())
                if t:
                    plaetze.append({"slot": t["slot"], "id": int(t["id"]) if t["id"] else None, "name": t["name"]})
            return feld.name[len(STARTELF_PRAEFIX):], plaetze
    return None


def startelf_text(plaetze):
    return "\n".join(f"{p['slot']}: [{sauberer_name(p['name'])}](https://discord.com/users/{p['id']})" if p["id"]
                     else f"{p['slot']}: –" for p in plaetze)


def absagen_text(absagen):
    return "\n".join(f"• [{sauberer_name(a['name'])}](https://discord.com/users/{a['id']})" for a in absagen)


def info_aus_nachricht(nachricht):
    if not nachricht.embeds:
        return ""
    t = re.search(r"\*\*Termin:\*\* (.*?)\n\nKlicke", nachricht.embeds[0].description or "", re.S)
    return t[1] if t else ""


class PositionSelect(discord.ui.Select):
    def __init__(self, nachricht, embed_bauer):
        super().__init__(placeholder="Wähle deine Position...", min_values=1, max_values=1, options=POSITIONS)
        self.nachricht = nachricht
        self.embed_bauer = embed_bauer

    async def callback(self, interaction: discord.Interaction):
        gewaehlte_pos = self.values[0]
        # Frisch laden, damit gleichzeitige Anmeldungen nicht verloren gehen
        nachricht = await self.nachricht.channel.fetch_message(self.nachricht.id)
        teilnehmer = [t for t in namen_auffrischen(lies_teilnehmer(nachricht), interaction.guild)
                      if not ist_person(t, interaction.user)]
        teilnehmer.append({"id": interaction.user.id, "name": interaction.user.display_name, "pos": gewaehlte_pos})
        await nachricht.edit(embed=self.embed_bauer(nachricht, teilnehmer))
        await interaction.response.edit_message(content=f"✅ Du hast dich als **{gewaehlte_pos}** eingetragen!", view=None)


async def anmeldung_abmelden(interaction, embed_bauer):
    nachricht = interaction.message
    teilnehmer = namen_auffrischen(lies_teilnehmer(nachricht), interaction.guild)
    rest = [t for t in teilnehmer if not ist_person(t, interaction.user)]
    if len(rest) == len(teilnehmer):
        await interaction.response.send_message("Du warst gar nicht angemeldet!", ephemeral=True)
        return
    await nachricht.edit(embed=embed_bauer(nachricht, rest))
    await interaction.response.send_message("Du hast dich abgemeldet.", ephemeral=True)


# ==========================================
#  SYSTEM 1: DEIN NORMALER MATCHDAY (!termin)
# ==========================================

def termin_embed(info_text, teilnehmer, absagen=(), startelf=None):
    embed = discord.Embed(
        title="📅 Fc Katalonia Matchday",
        description=f"ℹ️ **Termin:** {info_text}\n\nKlicke unten auf **Teilnehmen**, um dich einzutragen!",
        color=discord.Color.blue()
    )
    teilnehmer_felder(embed, "Aufstellung:", teilnehmer, "*Noch keine Anmeldungen*")
    if absagen:
        embed.add_field(name=ABSAGE_FELD, value=absagen_text(absagen)[:1024], inline=False)
    if startelf and startelf[1]:
        embed.add_field(name=STARTELF_PRAEFIX + startelf[0], value=startelf_text(startelf[1])[:1024], inline=False)
    return embed


def termin_embed_aus(nachricht, teilnehmer, absagen=None, startelf=None):
    """Baut den Termin neu. Wer eingetragen ist, fliegt automatisch aus "Kann nicht".
    Wer sich austrägt, verliert seinen Platz in der Startelf (Platz bleibt leer)."""
    if absagen is None:
        absagen = lies_absagen(nachricht)
    if startelf is None:
        startelf = lies_startelf(nachricht)
    dabei = {t["id"] for t in teilnehmer if t["id"]}
    if startelf:
        startelf = (startelf[0], [p if p["id"] in dabei else {"slot": p["slot"], "id": None, "name": None}
                                  for p in startelf[1]])
    return termin_embed(info_aus_nachricht(nachricht), teilnehmer, [a for a in absagen if a["id"] not in dabei],
                        startelf)


class TurnierAnmeldungView(discord.ui.View):
    """Ohne eigenen Speicher: liest und schreibt die Liste in der Nachricht (neustartfest)."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Teilnehmen", style=discord.ButtonStyle.green, custom_id="join_btn")
    async def teilnehmen(self, interaction: discord.Interaction, button: discord.ui.Button):
        dropdown_view = discord.ui.View()
        dropdown_view.add_item(PositionSelect(interaction.message, termin_embed_aus))
        await interaction.response.send_message("Auf welcher Position spielst du?", view=dropdown_view, ephemeral=True)

    @discord.ui.button(label="Abmelden", style=discord.ButtonStyle.danger, custom_id="leave_btn")
    async def abmelden(self, interaction: discord.Interaction, button: discord.ui.Button):
        await anmeldung_abmelden(interaction, termin_embed_aus)

    @discord.ui.button(label="Kann nicht", style=discord.ButtonStyle.secondary, custom_id="absage_btn")
    async def kann_nicht(self, interaction: discord.Interaction, button: discord.ui.Button):
        nachricht = interaction.message
        teilnehmer = [t for t in namen_auffrischen(lies_teilnehmer(nachricht), interaction.guild)
                      if not ist_person(t, interaction.user)]
        absagen = [a for a in lies_absagen(nachricht) if a["id"] != interaction.user.id]
        absagen.append({"id": interaction.user.id, "name": interaction.user.display_name})
        await nachricht.edit(embed=termin_embed_aus(nachricht, teilnehmer, absagen))
        await interaction.response.send_message("👍 Alles klar, du stehst bei **Kann nicht**.", ephemeral=True)

# ==========================================
#  SYSTEM 2: DAS NEUE INTERNE MATCH (!internmatch)
# ==========================================

def internmatch_embed(teilnehmer):
    embed = discord.Embed(
        title="⚔️ FC Katalonia Internmatch",
        description="Männer, wir splitten heute! Tragt euch ein und gebt eure Position an.\nDer Bot teilt danach automatisch fair auf.",
        color=discord.Color.orange()
    )
    teilnehmer_felder(embed, "Aktuelle Anmeldungen:", teilnehmer, "*Noch keine Spieler eingetragen*")
    return embed


def internmatch_embed_aus(nachricht, teilnehmer, absagen=None, startelf=None):
    return internmatch_embed(teilnehmer)


class InternmatchView(discord.ui.View):
    """Ohne eigenen Speicher: liest und schreibt die Liste in der Nachricht (neustartfest)."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Teilnehmen", style=discord.ButtonStyle.green, custom_id="intern_join_btn")
    async def teilnehmen(self, interaction: discord.Interaction, button: discord.ui.Button):
        dropdown_view = discord.ui.View()
        dropdown_view.add_item(PositionSelect(interaction.message, internmatch_embed_aus))
        await interaction.response.send_message("Auf welcher Position spielst du?", view=dropdown_view, ephemeral=True)

    @discord.ui.button(label="Abmelden", style=discord.ButtonStyle.danger, custom_id="intern_leave_btn")
    async def abmelden(self, interaction: discord.Interaction, button: discord.ui.Button):
        await anmeldung_abmelden(interaction, internmatch_embed_aus)

    @discord.ui.button(label="💥 Teams splitten", style=discord.ButtonStyle.blurple, custom_id="intern_split_btn")
    async def split_teams(self, interaction: discord.Interaction, button: discord.ui.Button):
        teilnehmer = lies_teilnehmer(interaction.message)
        if len(teilnehmer) < 2:
            await interaction.response.send_message("❌ Es müssen mindestens 2 Spieler angemeldet sein, um zu splitten!", ephemeral=True)
            return

        # --- FAIR SPLIT LOGIK ---
        toepfe = {"TW": [], "Verteidigung": [], "Mittelfeld": [], "Sturm": []}

        # Sortierung in die strategischen Töpfe
        for t in namen_auffrischen(teilnehmer, interaction.guild):
            spieler = {"name": anzeige(t), "pos": t["pos"]}
            pos = t["pos"]
            if pos == "TW":
                toepfe["TW"].append(spieler)
            elif pos in ["IV", "AV"]:
                toepfe["Verteidigung"].append(spieler)
            elif pos in ["ZDM", "ZM", "ZOM"]:
                toepfe["Mittelfeld"].append(spieler)
            else:  # ST, Flügel
                toepfe["Sturm"].append(spieler)

        team_a = []
        team_b = []
        wexel = True

        # Ausbalancierte, zufällige Zuweisung pro Positionstopf
        for kategorie, spieler_in_kategorie in toepfe.items():
            random.shuffle(spieler_in_kategorie)
            for spieler in spieler_in_kategorie:
                if wexel:
                    team_a.append(spieler)
                else:
                    team_b.append(spieler)
                wexel = not wexel

        # Ergebnisfenster (Embed) bauen
        ergebnis_embed = discord.Embed(title="⚽ Die Teams wurden fair getrennt!", color=discord.Color.gold())

        text_a = "\n".join([f"- {s['name']} ({s['pos']})" for s in team_a]) if team_a else "_Keine Spieler_"
        text_b = "\n".join([f"- {s['name']} ({s['pos']})" for s in team_b]) if team_b else "_Keine Spieler_"

        ergebnis_embed.add_field(name="🟢 TEAM A", value=text_a, inline=False)
        ergebnis_embed.add_field(name="🔴 TEAM B", value=text_b, inline=False)

        # Das Ergebnis wird als normale Nachricht in den Chat gepostet (ohne jemanden zu pingen)
        await interaction.response.send_message(embed=ergebnis_embed)


# ==========================================
#  MANAGER: TEILNEHMER AUS EINER LISTE ENTFERNEN
#  Rechtsklick auf die !termin/!internmatch-Nachricht -> Apps -> "Teilnehmer entfernen"
# ==========================================

from bot_hilfen import ist_manager  # noqa: E402  (Manager-Prüfung, auch für andere Module)


def embed_bauer_fuer(nachricht):
    titel = nachricht.embeds[0].title if nachricht.embeds else ""
    if titel and "Matchday" in titel:
        return termin_embed_aus
    if titel and "Internmatch" in titel:
        return internmatch_embed_aus
    return None


class EntfernenSelect(discord.ui.Select):
    def __init__(self, nachricht, teilnehmer, guild):
        optionen = []
        for i, t in enumerate(teilnehmer):
            if t["id"]:
                m = guild.get_member(t["id"]) if guild else None
                name = m.display_name if m else f"Hat den Server verlassen ({t['id']})"
            else:
                name = t["name"]
            optionen.append(discord.SelectOption(label=f"{i + 1}. {name}"[:100], description=t["pos"][:100], value=str(i)))
        super().__init__(placeholder="Wen entfernen?", min_values=1, max_values=len(optionen), options=optionen)
        self.nachricht = nachricht
        self.teilnehmer = teilnehmer

    async def callback(self, interaction: discord.Interaction):
        nachricht = await self.nachricht.channel.fetch_message(self.nachricht.id)
        bauer = embed_bauer_fuer(nachricht)
        alt = lies_teilnehmer(nachricht)  # frisch geladen, falls sich inzwischen jemand eingetragen hat
        weg = [self.teilnehmer[int(v)] for v in self.values]
        weg_ids = {t["id"] for t in weg if t["id"]}
        rest = [t for t in alt if t not in weg and (t["id"] is None or t["id"] not in weg_ids)]
        namen_auffrischen(rest, interaction.guild)
        await nachricht.edit(embed=bauer(nachricht, rest))
        await interaction.response.edit_message(content=f"✅ {len(alt) - len(rest)} Eintrag/Einträge entfernt.", view=None)


@bot.tree.context_menu(name="Teilnehmer entfernen")
async def teilnehmer_entfernen(interaction: discord.Interaction, nachricht: discord.Message):
    if not ist_manager(interaction.user):
        await interaction.response.send_message("❌ Das dürfen nur Manager.", ephemeral=True)
        return
    if nachricht.author.id != bot.user.id or embed_bauer_fuer(nachricht) is None:
        await interaction.response.send_message("❌ Das geht nur bei !termin- und !internmatch-Nachrichten.", ephemeral=True)
        return
    teilnehmer = lies_teilnehmer(nachricht)
    if not teilnehmer:
        await interaction.response.send_message("Da ist noch niemand eingetragen.", ephemeral=True)
        return
    view = discord.ui.View(timeout=300)
    view.add_item(EntfernenSelect(nachricht, teilnehmer[:25], interaction.guild))
    await interaction.response.send_message("Wen willst du aus der Liste entfernen?", view=view, ephemeral=True)


# ==========================================
#  SYSTEM 3: AUFSTELLUNG (!aufstellung)
# ==========================================

# Eure Formationen: Name -> Positionen in der Reihenfolge, in der der Bot fragt.
# Hier einfach anpassen, löschen oder neue hinzufügen (max. 25).
# (Der Torwart zählt im Namen nicht mit: 3-5-2 heißt 1 TW + 3-5-2.)
# Jede Position: (Kürzel, x, y) für das Bild. x: 0 = links, 1 = rechts. y: 0 = vorne (Angriff), 1 = eigenes Tor.
FORMATIONEN = {
    "3-5-2 (defensiv)": [
        ("TW", 0.50, 0.925),
        ("IV", 0.22, 0.755), ("IV", 0.50, 0.755), ("IV", 0.78, 0.755),
        ("LZDM", 0.33, 0.60), ("RZDM", 0.67, 0.60),
        ("ZOM", 0.50, 0.44),
        ("LM", 0.12, 0.47), ("RM", 0.88, 0.47),
        ("ST", 0.35, 0.22), ("ST", 0.65, 0.22),
    ],
    "3-5-2 (neutral)": [
        ("TW", 0.50, 0.925),
        ("IV", 0.22, 0.755), ("IV", 0.50, 0.755), ("IV", 0.78, 0.755),
        ("LZM", 0.31, 0.585), ("RZM", 0.69, 0.585),
        ("ZOM", 0.50, 0.42),
        ("LM", 0.11, 0.49), ("RM", 0.89, 0.49),
        ("ST", 0.35, 0.21), ("ST", 0.65, 0.21),
    ],
    "4-3-3": [
        ("TW", 0.50, 0.925),
        ("LV", 0.11, 0.72), ("IV", 0.36, 0.765), ("IV", 0.64, 0.765), ("RV", 0.89, 0.72),
        ("LZM", 0.28, 0.555), ("RZM", 0.72, 0.555),
        ("ZOM", 0.50, 0.42),
        ("LF", 0.15, 0.24), ("RF", 0.85, 0.24),
        ("ST", 0.50, 0.17),
    ],
}

# Welche Discord-Rollen (Name, Groß/Klein egal) für eine Position angezeigt werden.
# Steht eine Position hier nicht drin, wird die Rolle mit genau diesem Namen gesucht
# (z.B. TW -> Rolle "TW", LF -> Rolle "LF").
ROLLEN_PRO_POSITION = {
    "LZDM": ["ZDM"],
    "RZDM": ["ZDM"],
    "LZM": ["ZM"],
    "RZM": ["ZM"],
    "LM": ["LF"],
    "RM": ["RF"],
}


def rolle_passt(rollen_name: str, kuerzel: str) -> bool:
    """True, wenn das Kürzel als eigenes Wort im Rollennamen steht.
    Passt z.B. bei "TW", "🧤 TW", "TW | Torwart" - aber nicht "ZM" in "ZDM" oder "ST" in "Stürmer"."""
    muster = rf"(?<![A-Za-zÄÖÜäöüß]){re.escape(kuerzel)}(?![A-Za-zÄÖÜäöüß])"
    return re.search(muster, rollen_name, re.IGNORECASE) is not None


def spieler_mit_rolle(guild: discord.Guild, position: str):
    """Alle Mitglieder (ohne Bots), die eine passende Rolle für die Position haben.
    Gibt (Spielerliste, Namen der gefundenen Rollen) zurück."""
    kuerzel = ROLLEN_PRO_POSITION.get(position, [position])
    gefunden = {}
    rollen = []
    for rolle in guild.roles:
        if any(rolle_passt(rolle.name, k) for k in kuerzel):
            rollen.append(rolle.name)
            for member in rolle.members:
                if not member.bot:
                    gefunden[member.id] = member
    spieler = sorted(gefunden.values(), key=lambda m: m.display_name.lower())
    return spieler, rollen


class FormationSelect(discord.ui.Select):
    def __init__(self, autor_id):
        options = [discord.SelectOption(label=name, value=name, emoji="📋") for name in FORMATIONEN]
        super().__init__(placeholder="Welche Aufstellung?", min_values=1, max_values=1, options=options)
        self.autor_id = autor_id

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.autor_id:
            await interaction.response.send_message("❌ Nur wer den Befehl gestartet hat, darf das.", ephemeral=True)
            return
        builder = AufstellungBuilder(self.autor_id, self.values[0], interaction.guild)
        # Weiter geht's in einer Nachricht, die nur der Ersteller sieht
        await interaction.response.send_message(content=builder.text(), view=builder, ephemeral=True)
        try:
            await interaction.message.delete()
        except discord.HTTPException:
            pass


class SpielerSelect(discord.ui.Select):
    def __init__(self, builder, kandidaten):
        options = [
            discord.SelectOption(label=m.display_name[:100], value=str(m.id))
            for m in kandidaten[:24]
        ]
        options.append(discord.SelectOption(label="Position frei lassen", value="0", emoji="➖"))
        super().__init__(
            placeholder=f"Spieler für {builder.aktuelle_position()} wählen...",
            min_values=1, max_values=1, options=options,
        )
        self.builder = builder

    async def callback(self, interaction: discord.Interaction):
        wert = int(self.values[0])
        member = interaction.guild.get_member(wert) if wert else None
        await self.builder.eintragen(interaction, member)


class AndererSpielerSelect(discord.ui.UserSelect):
    """Fallback: beliebiges Mitglied wählen (z.B. wenn keiner die Rolle hat)."""
    def __init__(self, builder):
        super().__init__(placeholder="...oder anderes Mitglied suchen", min_values=1, max_values=1)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction):
        member = self.values[0]
        if member.id in self.builder.vergebene_ids():
            await interaction.response.send_message("❌ Der Spieler ist schon aufgestellt.", ephemeral=True)
            return
        await self.builder.eintragen(interaction, member)


class AufstellungBuilder(discord.ui.View):
    def __init__(self, autor_id, formation, guild):
        super().__init__(timeout=900)
        self.autor_id = autor_id
        self.formation = formation
        self.positionen = [pos for pos, _, _ in FORMATIONEN[formation]]
        self.guild = guild
        self.auswahl = []  # Liste von Member oder None, parallel zu self.positionen
        self.baue_komponenten()

    def aktuelle_position(self):
        return self.positionen[len(self.auswahl)]

    def vergebene_ids(self):
        return {m.id for m in self.auswahl if m}

    def text(self):
        zeilen = [f"📋 **Aufstellung {self.formation}** — Position {len(self.auswahl) + 1}/{len(self.positionen)}"]
        for pos, m in zip(self.positionen, self.auswahl):
            zeilen.append(f"✅ {pos}: {m.display_name if m else '*frei*'}")
        zeilen.append(f"\n👉 Wer spielt **{self.aktuelle_position()}**?")
        if self.hinweis:
            zeilen.append(self.hinweis)
        return "\n".join(zeilen)

    def baue_komponenten(self):
        self.clear_items()
        vergeben = self.vergebene_ids()
        position = self.aktuelle_position()
        spieler, rollen = spieler_mit_rolle(self.guild, position)
        kandidaten = [m for m in spieler if m.id not in vergeben]

        # Hinweis, falls die Liste leer ist - damit man sieht, woran es liegt
        if not rollen:
            gesucht = ", ".join(ROLLEN_PRO_POSITION.get(position, [position]))
            self.hinweis = f"⚠️ Keine Discord-Rolle gefunden, die **{gesucht}** heißt."
        elif not spieler:
            self.hinweis = f"⚠️ Rolle gefunden ({', '.join(rollen)}), aber der Bot sieht keine Mitglieder damit."
        else:
            self.hinweis = ""
        self.add_item(SpielerSelect(self, kandidaten))
        self.add_item(AndererSpielerSelect(self))

        zurueck = discord.ui.Button(label="Zurück", style=discord.ButtonStyle.secondary, emoji="↩️",
                                    disabled=not self.auswahl, row=2)
        zurueck.callback = self.zurueck
        self.add_item(zurueck)

        abbrechen = discord.ui.Button(label="Abbrechen", style=discord.ButtonStyle.danger, row=2)
        abbrechen.callback = self.abbrechen
        self.add_item(abbrechen)

    async def interaction_check(self, interaction: discord.Interaction):
        return interaction.user.id == self.autor_id

    async def eintragen(self, interaction: discord.Interaction, member):
        self.auswahl.append(member)
        if len(self.auswahl) < len(self.positionen):
            self.baue_komponenten()
            await interaction.response.edit_message(content=self.text(), view=self)
            return

        # Aufstellung voll -> posten
        self.stop()
        await interaction.response.edit_message(content="✅ Aufstellung wurde gepostet!", view=None)
        embed = discord.Embed(title=f"📋 FC Katalonia Aufstellung ({self.formation})", color=discord.Color.green())
        zeilen = [f"**{pos}** — {m.mention if m else '*frei*'}" for pos, m in zip(self.positionen, self.auswahl)]
        embed.description = "\n".join(zeilen)
        embed.set_footer(text=f"Aufgestellt von {interaction.user.display_name}")
        pings = " ".join(m.mention for m in self.auswahl if m)

        # Spielfeld-Bild; klappt das nicht, wird nur die Liste gepostet
        datei = None
        try:
            spieler = [
                (pos, x, y, m.display_name if m else None)
                for (pos, x, y), m in zip(FORMATIONEN[self.formation], self.auswahl)
            ]
            # Im Hintergrund zeichnen, damit der Bot währenddessen nicht hängt
            team = "FC Katalonia 2" if re.search(r"2\W*$", getattr(interaction.channel, "name", "")) else "FC Katalonia"
            bild = await asyncio.to_thread(erstelle_bild, self.formation, spieler, team)
            datei = discord.File(bild, filename="aufstellung.png")
            embed.set_image(url="attachment://aufstellung.png")
        except Exception as fehler:
            print(f"Aufstellungs-Bild fehlgeschlagen: {fehler}")

        await interaction.channel.send(
            content=pings or None, embed=embed, file=datei or discord.utils.MISSING,
            allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
        )

    async def zurueck(self, interaction: discord.Interaction):
        if self.auswahl:
            self.auswahl.pop()
        self.baue_komponenten()
        await interaction.response.edit_message(content=self.text(), view=self)

    async def abbrechen(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(content="❌ Aufstellung abgebrochen.", view=None)


# ==========================================
#  COMMANDS
# ==========================================


@bot.event
async def on_ready():
    print(f"Bot ist online als {bot.user}")
    # Knöpfe von !termin und !internmatch auch für ältere Nachrichten wieder aktivieren
    if not getattr(bot, "_knoepfe_registriert", False):
        bot.add_view(TurnierAnmeldungView())
        bot.add_view(InternmatchView())
        bot._knoepfe_registriert = True

@bot.command()
async def termin(ctx, *, info: str = "Keine Details angegeben"):
    await ctx.message.delete()

    rollen_ping = f"<@&{ROLLEN_ID}>"

    await ctx.send(content=rollen_ping, embed=termin_embed(info, []), view=TurnierAnmeldungView())
    
@bot.command()
async def internmatch(ctx):
    await ctx.message.delete() # Löscht die eingegebene Nachricht

    rollen_ping = f"<@&{ROLLEN_ID}>"
    await ctx.send(content=rollen_ping, embed=internmatch_embed([]), view=InternmatchView())

@bot.command()
async def aufstellung(ctx):
    view = discord.ui.View(timeout=300)
    view.add_item(FormationSelect(ctx.author.id))
    try:
        await ctx.message.delete()
    except discord.NotFound:
        # Nachricht schon weg -> ein zweiter Bot-Prozess hat den Befehl schon bearbeitet
        return
    # Sicherstellen, dass der Bot alle Mitglieder samt Rollen kennt
    if not ctx.guild.chunked:
        await ctx.guild.chunk()
    await ctx.send(f"{ctx.author.mention} Welche Aufstellung spielen wir?", view=view, delete_after=300)

# SYSTEM 4: SPIELSTATISTIKEN VON EA (siehe ea_statistik.py)
richte_statistik_ein(bot)

# SYSTEM 5: ANMELDUNG NEUER MITGLIEDER (siehe anmeldung.py)
richte_anmeldung_ein(bot)

# SYSTEM 6: TEAM OF THE WEEK + EINSATZ-RANKING (siehe wochenwertung.py)
richte_wochenwertung_ein(bot)

# SYSTEM 7: SPIELERKARTEN IM FORUM (siehe karten.py)
richte_karten_ein(bot)

# SYSTEM 8: KATALONIA HUB – WEB-APP (siehe webapp.py, läuft nur als Render "Web Service")
from webapp import richte_webapp_ein
richte_webapp_ein(bot, {
    "lies_teilnehmer": lies_teilnehmer, "namen_auffrischen": namen_auffrischen, "ist_person": ist_person,
    "info_aus_nachricht": info_aus_nachricht, "termin_embed": termin_embed, "termin_embed_aus": termin_embed_aus,
    "internmatch_embed_aus": internmatch_embed_aus, "termin_view": TurnierAnmeldungView,
    "lies_absagen": lies_absagen, "lies_startelf": lies_startelf, "formationen": FORMATIONEN,
    "erstelle_bild": erstelle_bild,
    "rollen_ping": lambda: f"<@&{ROLLEN_ID}>",
})

# ZIEHT DAS TOKEN SICHER AUS DEN RENDER-ENVIRONMENT-EINSTELLUNGEN
TOKEN = os.getenv("DISCORD_TOKEN")
bot.run(TOKEN)