"""/statistik – Saison- und Spielerstatistiken von FC Katalonia und FC Katalonia 2.

Die Spieldaten holt das Skript auf Marcos PC von EA (siehe Ordner pc/), weil EA
Server wie Render blockt. Das Skript postet jedes Spiel als JSON-Datei in den
versteckten Channel #statistik-daten. Dieser Bot liest daraus und rechnet.
-> Nachrichten in #statistik-daten NICHT löschen, sonst fehlen die Spiele.

Befehle (Antwort sieht nur, wer fragt):
  /statistik                          Saison-Bestenliste
  /statistik art:Liga                 nur Ligaspiele
  /statistik spieler:DaIMiIR          Werte eines Spielers
  /statistik team:FC Katalonia 2      anderes Team (sonst automatisch nach Channel)
Team 2: Daten in #statistik-daten-2, Befehl im Channel "statistik-2" zeigt automatisch Team 2.
"""

import json
from typing import Optional

import discord
from discord import app_commands

# Pro Team ein Daten-Channel. Team 2 wird erkannt, wenn /statistik in einem Channel benutzt
# wird, dessen Name auf "2" endet (z. B. "|🌍|statistik-2"), oder über die Option team.
TEAMS = {
    "1": {"name": "FC Katalonia", "daten_channel": "statistik-daten"},
    "2": {"name": "FC Katalonia 2", "daten_channel": "statistik-daten-2"},
}
ARTEN = {"alle": "Alle Spiele", "leagueMatch": "Liga", "playoffMatch": "Playoffs",
         "friendlyMatch": "Freundschaft"}


def esc(text: str) -> str:
    return discord.utils.escape_markdown(text)


def quote(teil: int, ganz: int) -> str:
    return f"{teil / ganz * 100:.0f} %" if ganz else "–"


# ==========================================
#  DATEN AUS #statistik-daten
# ==========================================

class SpielSpeicher:
    """Liest die JSON-Dateien aus #statistik-daten und merkt sie sich im Speicher."""

    def __init__(self, bot, daten_channel):
        self.bot = bot
        self.daten_channel = daten_channel
        self.spiele = {}            # matchId -> Spiel
        self.gelesen_bis = None     # letzte gelesene Nachricht

    def channel(self, guild: Optional[discord.Guild]):
        gilden = [guild] if guild else self.bot.guilds
        for g in gilden:
            # Name darf Emojis/Zeichen davor haben, z. B. "|🌍|statistik-daten".
            # endswith, damit "statistik-daten" nicht auch "statistik-daten-2" trifft.
            for ch in g.text_channels:
                if ch.name.lower().endswith(self.daten_channel):
                    return ch
        return None

    async def aktualisieren(self, guild):
        ch = self.channel(guild)
        if ch is None:
            raise RuntimeError(f"Channel #{self.daten_channel} nicht gefunden")
        async for nachricht in ch.history(limit=None, after=self.gelesen_bis, oldest_first=True):
            for anhang in nachricht.attachments:
                if anhang.filename.startswith("match_") and anhang.filename.endswith(".json"):
                    try:
                        spiel = json.loads(await anhang.read())
                        self.spiele[str(spiel["matchId"])] = spiel
                    except Exception as fehler:
                        print(f"[Statistik] Datei {anhang.filename} unlesbar: {fehler!r}")
            self.gelesen_bis = nachricht
        return list(self.spiele.values())


# ==========================================
#  AUSWERTUNG
# ==========================================

def spielerwerte(spiele: list) -> dict:
    werte = {}
    for m in spiele:
        for p in m["spieler"]:
            w = werte.setdefault(p["name"], {
                "spiele": 0, "S": 0, "U": 0, "N": 0, "tore": 0, "vorlagen": 0, "noten": 0.0,
                "mom": 0, "schuesse": 0, "pv": 0, "pa": 0, "zv": 0, "zg": 0, "paraden": 0,
                "weisse_westen": 0, "rot": 0, "pos": {}})
            w["spiele"] += 1
            w[m["ergebnis"]] += 1
            w["tore"] += p["tore"]
            w["vorlagen"] += p["vorlagen"]
            w["noten"] += p["note"]
            w["mom"] += 1 if p["mom"] else 0
            w["schuesse"] += p["schuesse"]
            w["pv"] += p["paesse_versucht"]
            w["pa"] += p["paesse_angekommen"]
            w["zv"] += p["zk_versucht"]
            w["zg"] += p["zk_gewonnen"]
            w["paraden"] += p["paraden"]
            w["rot"] += p["rot"]
            w["pos"][p["pos"]] = w["pos"].get(p["pos"], 0) + 1
            if m["gegentore"] == 0 and p["pos"] in ("TW", "ABW"):
                w["weisse_westen"] += 1
    return werte


def bestenliste(spiele: list, titel: str, team: str = "FC Katalonia") -> discord.Embed:
    werte = spielerwerte(spiele)
    s = sum(m["ergebnis"] == "S" for m in spiele)
    u = sum(m["ergebnis"] == "U" for m in spiele)
    n = sum(m["ergebnis"] == "N" for m in spiele)
    embed = discord.Embed(
        title=f"📊 {team} – {titel}", color=discord.Color.gold(),
        description=(f"**{len(spiele)} Spiele**: {s} S · {u} U · {n} N · Tore "
                     f"{sum(m['tore'] for m in spiele)}:{sum(m['gegentore'] for m in spiele)}"
                     if spiele else "Noch keine Spiele gespeichert."))
    if not werte:
        return embed

    def liste(wert, text, filter_=lambda w: True, anzahl=10):
        eintraege = sorted(((name, w) for name, w in werte.items() if filter_(w) and wert(w) > 0),
                           key=lambda e: wert(e[1]), reverse=True)[:anzahl]
        return "\n".join(f"{i}. **{esc(name)}** – {text(w)}"
                         for i, (name, w) in enumerate(eintraege, 1)) or "*–*"

    def plural(z, ein, mehr):
        return f"{z} {ein if z == 1 else mehr}"

    embed.add_field(name="⚽ Torjäger", inline=True, value=liste(
        lambda w: w["tore"], lambda w: plural(w["tore"], "Tor", "Tore")))
    embed.add_field(name="🅰️ Vorlagen", inline=True, value=liste(
        lambda w: w["vorlagen"], lambda w: plural(w["vorlagen"], "Vorlage", "Vorlagen")))
    embed.add_field(name="​", value="​", inline=False)
    embed.add_field(name="🔥 Scorer (Tore + Vorlagen)", inline=True, value=liste(
        lambda w: w["tore"] + w["vorlagen"],
        lambda w: f"{w['tore'] + w['vorlagen']} ({w['tore']}+{w['vorlagen']})"))
    embed.add_field(name="⭐ Ø Note (ab 3 Spielen)", inline=True, value=liste(
        lambda w: w["noten"] / w["spiele"], lambda w: f"{w['noten'] / w['spiele']:.2f}",
        filter_=lambda w: w["spiele"] >= 3))
    embed.add_field(name="​", value="​", inline=False)
    embed.add_field(name="👑 Spieler des Spiels", inline=True, value=liste(
        lambda w: w["mom"], lambda w: f"{w['mom']}×", anzahl=5))
    embed.add_field(name="🧱 Weiße Westen (TW/ABW)", inline=True, value=liste(
        lambda w: w["weisse_westen"], lambda w: f"{w['weisse_westen']}×", anzahl=5))
    embed.set_footer(text="Einzelner Spieler: /statistik spieler:Name")
    return embed


def spielerkarte(name: str, w: dict, titel: str, team: str = "FC Katalonia") -> discord.Embed:
    hauptpos = max(w["pos"], key=w["pos"].get)
    embed = discord.Embed(title=f"👤 {name} ({hauptpos})", color=discord.Color.blue(),
                          description=f"{team} · {titel} · **{w['spiele']} Spiele**: "
                                      f"{w['S']} S · {w['U']} U · {w['N']} N")
    embed.add_field(name="⚽ Tore", value=str(w["tore"]))
    embed.add_field(name="🅰️ Vorlagen", value=str(w["vorlagen"]))
    embed.add_field(name="⭐ Ø Note", value=f"{w['noten'] / w['spiele']:.2f}")
    embed.add_field(name="👑 Spieler des Spiels", value=f"{w['mom']}×")
    embed.add_field(name="🎯 Schussquote", value=f"{quote(w['tore'], w['schuesse'])} ({w['tore']}/{w['schuesse']})")
    embed.add_field(name="📨 Passquote", value=f"{quote(w['pa'], w['pv'])} ({w['pa']}/{w['pv']})")
    embed.add_field(name="🛡️ Zweikampfquote", value=f"{quote(w['zg'], w['zv'])} ({w['zg']}/{w['zv']})")
    if w["pos"].get("TW"):
        embed.add_field(name="🧤 Paraden", value=str(w["paraden"]))
    if w["pos"].get("TW") or w["pos"].get("ABW"):
        embed.add_field(name="🧱 Weiße Westen", value=f"{w['weisse_westen']}×")
    embed.add_field(name="🟥 Rote Karten", value=str(w["rot"]))
    return embed


# ==========================================
#  EINBINDEN
# ==========================================

def richte_statistik_ein(bot):
    """Aus bot.py aufrufen, bevor bot.run(...) kommt."""
    speicher = {nr: SpielSpeicher(bot, t["daten_channel"]) for nr, t in TEAMS.items()}

    def team_von(interaction: discord.Interaction, team_wahl: Optional[str]) -> str:
        if team_wahl in TEAMS:
            return team_wahl
        name = getattr(interaction.channel, "name", "") or ""
        return "2" if name.lower().rstrip().endswith("2") else "1"

    async def spieler_vorschlaege(interaction: discord.Interaction, eingabe: str):
        wahl = getattr(interaction.namespace, "team", None)
        speicher_team = speicher[team_von(interaction, wahl)]
        namen = {p["name"] for m in speicher_team.spiele.values() for p in m["spieler"]}
        if not namen:
            try:
                namen = {p["name"] for m in await speicher_team.aktualisieren(interaction.guild)
                         for p in m["spieler"]}
            except Exception:
                namen = set()
        treffer = sorted(n for n in namen if eingabe.lower() in n.lower())
        return [app_commands.Choice(name=n, value=n) for n in treffer[:25]]

    @bot.tree.command(name="statistik", description="FC Katalonia Statistiken (nur du siehst die Antwort)")
    @app_commands.describe(spieler="Werte eines einzelnen Spielers", art="Nur eine Spielart auswerten",
                           team="Welches Team (sonst nach Channel: statistik-2 = Katalonia 2)")
    @app_commands.choices(art=[app_commands.Choice(name=v, value=k) for k, v in ARTEN.items()],
                          team=[app_commands.Choice(name=t["name"], value=nr) for nr, t in TEAMS.items()])
    @app_commands.autocomplete(spieler=spieler_vorschlaege)
    async def statistik(interaction: discord.Interaction, spieler: Optional[str] = None,
                        art: Optional[app_commands.Choice[str]] = None,
                        team: Optional[app_commands.Choice[str]] = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        nr = team_von(interaction, team.value if team else None)
        teamname = TEAMS[nr]["name"]
        try:
            spiele = await speicher[nr].aktualisieren(interaction.guild)
        except Exception as fehler:
            await interaction.followup.send(f"❌ {fehler}", ephemeral=True)
            return
        art_wert = art.value if art else "alle"
        if art_wert != "alle":
            spiele = [m for m in spiele if m["art"] == art_wert]
        titel = ARTEN[art_wert]

        if spieler:
            werte = spielerwerte(spiele)
            name = next((n for n in werte if n.lower() == spieler.lower()), None)
            if name is None:
                await interaction.followup.send(
                    f"❌ Keine Spiele von **{esc(spieler)}** bei {teamname} gefunden ({titel}). "
                    "Achtung: Es zählt der EA-/PSN-Name.", ephemeral=True)
                return
            await interaction.followup.send(embed=spielerkarte(name, werte[name], titel, teamname), ephemeral=True)
        else:
            await interaction.followup.send(embed=bestenliste(spiele, titel, teamname), ephemeral=True)

    gesynct = False

    @bot.listen("on_ready")
    async def befehle_anmelden():
        nonlocal gesynct
        if gesynct:
            return
        gesynct = True
        # Pro Server anmelden: dann ist /statistik sofort da (global dauert es teils länger)
        for guild in bot.guilds:
            try:
                bot.tree.copy_global_to(guild=guild)
                await bot.tree.sync(guild=guild)
                print(f"[Statistik] /statistik angemeldet auf {guild.name}")
            except Exception as fehler:
                print(f"[Statistik] Anmelden auf {guild.name} fehlgeschlagen: {fehler!r}")
