"""Spielstatistiken von EA (Pro Clubs) automatisch in Discord posten.

So funktioniert's:
- Alle paar Minuten fragt der Bot bei EA nach den letzten Spielen von FC Katalonia
  (Liga, Playoffs, Freundschaftsspiele).
- Jedes neue Spiel wird als Spielbericht in den Statistik-Channel gepostet.
- Der Channel ist gleichzeitig der "Speicher": Render löscht lokale Dateien bei jedem
  Neustart, deshalb liest der Bot die Saisonwerte aus seinen eigenen Spielberichten.
  -> Spielberichte im Channel NICHT löschen, sonst fehlen sie in der Statistik.
- Befehl: !statistik [liga|playoffs|freundschaft]  -> Torjäger, Vorlagen, Noten

EA hat keine offizielle Schnittstelle. Fällt sie aus, wartet der Bot einfach und
versucht es beim nächsten Durchlauf wieder.
"""

import re
from datetime import datetime

import aiohttp
import discord
from discord.ext import tasks

# ==========================================
#  EINSTELLUNGEN
# ==========================================
CLUB_ID = "16175"                       # Fc Katalonia bei EA
PLATTFORM = "common-gen5"               # PS5 / Xbox Series
STATISTIK_CHANNEL_ID = 1577113288830099566
ABFRAGE_MINUTEN = 5

SPIELARTEN = {
    # EA-Name        (Anzeige,         Emoji, Kurzname für !statistik)
    "leagueMatch":   ("Liga",          "🏟️", "liga"),
    "playoffMatch":  ("Playoffs",      "🏆", "playoffs"),
    "friendlyMatch": ("Freundschaft",  "🤝", "freundschaft"),
}

POSITIONEN = {"goalkeeper": "TW", "defender": "ABW", "midfielder": "MF", "forward": "ST"}

EA_URL = "https://proclubs.ea.com/api/fc/clubs/matches"
# EA lässt Anfragen ohne Browser-Kennung oft nicht durch
EA_HEADER = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept": "application/json",
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
    "Referer": "https://www.ea.com/",
    "Origin": "https://www.ea.com",
}

FOOTER_MUSTER = re.compile(r"Match-ID (\d+) · (\w+)")
ZEILEN_MUSTER = re.compile(
    r"^(?P<mom>👑 )?\*\*(?P<name>.+?)\*\* \((?P<pos>[^)]*)\) — "
    r"(?P<tore>\d+) ⚽ · (?P<vorlagen>\d+) 🅰️ · Note (?P<note>[\d.]+)$"
)


# ==========================================
#  EA ABFRAGEN
# ==========================================

async def hole_spiele(session: aiohttp.ClientSession, spielart: str) -> list:
    """Letzte Spiele einer Spielart von EA. Leere Liste, wenn EA nicht antwortet."""
    params = {"matchType": spielart, "platform": PLATTFORM, "clubIds": CLUB_ID}
    try:
        async with session.get(EA_URL, params=params, headers=EA_HEADER,
                               timeout=aiohttp.ClientTimeout(total=20)) as antwort:
            if antwort.status != 200:
                print(f"[Statistik] EA antwortet mit {antwort.status} für {spielart}")
                return []
            daten = await antwort.json(content_type=None)
            return daten if isinstance(daten, list) else []
    except Exception as fehler:
        print(f"[Statistik] EA nicht erreichbar ({spielart}): {fehler!r}")
        return []


# ==========================================
#  SPIELBERICHT (EMBED)
# ==========================================

def _escape(text: str) -> str:
    return discord.utils.escape_markdown(text)


def _unescape(text: str) -> str:
    return re.sub(r"\\(.)", r"\1", text)


def spieler_aus_match(match: dict) -> list:
    """Unsere Spieler eines Spiels, sortiert nach Note (beste zuerst)."""
    spieler = []
    for p in (match.get("players", {}).get(CLUB_ID) or {}).values():
        spieler.append({
            "name": p.get("playername", "?"),
            "pos": POSITIONEN.get(p.get("pos", ""), p.get("pos", "?")),
            "tore": int(p.get("goals", 0) or 0),
            "vorlagen": int(p.get("assists", 0) or 0),
            "note": float(p.get("rating", 0) or 0),
            "mom": str(p.get("mom", "0")) == "1",
        })
    spieler.sort(key=lambda s: (s["note"], s["tore"]), reverse=True)
    return spieler


def erstelle_spielbericht(match: dict, spielart: str) -> discord.Embed:
    clubs = match.get("clubs", {})
    wir = clubs.get(CLUB_ID, {})
    gegner_id = next((cid for cid in clubs if cid != CLUB_ID), None)
    gegner = clubs.get(gegner_id, {}) if gegner_id else {}
    gegner_name = gegner.get("details", {}).get("name", "Unbekannt")

    tore, gegentore = int(wir.get("goals", 0) or 0), int(gegner.get("goals", 0) or 0)
    if tore > gegentore:
        titel, farbe = f"✅ Sieg {tore}:{gegentore} gegen {gegner_name}", discord.Color.green()
    elif tore < gegentore:
        titel, farbe = f"❌ Niederlage {tore}:{gegentore} gegen {gegner_name}", discord.Color.red()
    else:
        titel, farbe = f"➖ Unentschieden {tore}:{gegentore} gegen {gegner_name}", discord.Color.light_grey()

    anzeige, emoji, _ = SPIELARTEN.get(spielart, (spielart, "⚽", spielart))
    zeitpunkt = int(match.get("timestamp", 0) or 0)
    embed = discord.Embed(title=titel, color=farbe,
                          description=f"{emoji} **{anzeige}** · <t:{zeitpunkt}:f>")

    zeilen = []
    for s in spieler_aus_match(match):
        krone = "👑 " if s["mom"] else ""
        zeilen.append(f"{krone}**{_escape(s['name'])}** ({s['pos']}) — "
                      f"{s['tore']} ⚽ · {s['vorlagen']} 🅰️ · Note {s['note']:.1f}")
    embed.add_field(name="Spieler", value="\n".join(zeilen) or "*Keine Daten*", inline=False)
    embed.set_footer(text=f"Match-ID {match['matchId']} · {spielart}")
    return embed


def lies_spielbericht(embed: discord.Embed):
    """Gegenstück zu erstelle_spielbericht: (match_id, spielart, spieler) oder None."""
    if not embed.footer or not embed.footer.text:
        return None
    treffer = FOOTER_MUSTER.search(embed.footer.text)
    if not treffer:
        return None
    spieler = []
    for feld in embed.fields:
        if feld.name != "Spieler":
            continue
        for zeile in (feld.value or "").splitlines():
            z = ZEILEN_MUSTER.match(zeile.strip())
            if z:
                spieler.append({
                    "name": _unescape(z["name"]),
                    "tore": int(z["tore"]),
                    "vorlagen": int(z["vorlagen"]),
                    "note": float(z["note"]),
                    "mom": bool(z["mom"]),
                })
    return treffer[1], treffer[2], spieler


# ==========================================
#  SAISONSTATISTIK
# ==========================================

def berechne_tabelle(berichte: list) -> dict:
    """berichte: Liste von (match_id, spielart, spieler). Ergebnis je Spielername."""
    tabelle = {}
    for _, _, spieler in berichte:
        for s in spieler:
            t = tabelle.setdefault(s["name"], {"spiele": 0, "tore": 0, "vorlagen": 0,
                                               "notensumme": 0.0, "mom": 0})
            t["spiele"] += 1
            t["tore"] += s["tore"]
            t["vorlagen"] += s["vorlagen"]
            t["notensumme"] += s["note"]
            t["mom"] += 1 if s["mom"] else 0
    return tabelle


def erstelle_statistik_embed(berichte: list, titel_zusatz: str) -> discord.Embed:
    tabelle = berechne_tabelle(berichte)
    embed = discord.Embed(title=f"📊 FC Katalonia Statistik – {titel_zusatz}",
                          description=f"Ausgewertet: **{len(berichte)} Spiele**",
                          color=discord.Color.gold())
    if not tabelle:
        embed.description = "Noch keine Spiele gespeichert."
        return embed

    def liste(wert, format_wert, filter_=lambda t: True, anzahl=10):
        eintraege = [(n, t) for n, t in tabelle.items() if filter_(t) and wert(t) > 0]
        eintraege.sort(key=lambda e: wert(e[1]), reverse=True)
        zeilen = [f"{i}. **{_escape(n)}** – {format_wert(t)}"
                  for i, (n, t) in enumerate(eintraege[:anzahl], start=1)]
        return "\n".join(zeilen) or "*–*"

    embed.add_field(name="⚽ Torjäger", inline=False, value=liste(
        lambda t: t["tore"], lambda t: f"{t['tore']} {'Tor' if t['tore'] == 1 else 'Tore'} ({t['spiele']} Sp.)"))
    embed.add_field(name="🅰️ Vorlagen", inline=False, value=liste(
        lambda t: t["vorlagen"], lambda t: f"{t['vorlagen']} {'Vorlage' if t['vorlagen'] == 1 else 'Vorlagen'}"))
    embed.add_field(name="⭐ Beste Durchschnittsnote (ab 3 Spielen)", inline=False, value=liste(
        lambda t: t["notensumme"] / t["spiele"],
        lambda t: f"Ø {t['notensumme'] / t['spiele']:.2f} ({t['spiele']} Sp.)",
        filter_=lambda t: t["spiele"] >= 3))
    embed.add_field(name="👑 Spieler des Spiels", inline=False, value=liste(
        lambda t: t["mom"], lambda t: f"{t['mom']}×", anzahl=5))
    return embed


# ==========================================
#  EINBINDEN IN DEN BOT
# ==========================================

async def lies_channel(channel) -> dict:
    """Alle bisherigen Spielberichte aus dem Channel: {match_id: (match_id, spielart, spieler)}."""
    berichte = {}
    async for nachricht in channel.history(limit=None):
        if nachricht.author.id != channel.guild.me.id:
            continue
        for embed in nachricht.embeds:
            bericht = lies_spielbericht(embed)
            if bericht:
                berichte[bericht[0]] = bericht
    return berichte


def richte_statistik_ein(bot):
    """Aus bot.py aufrufen, bevor bot.run(...) kommt."""

    @tasks.loop(minutes=ABFRAGE_MINUTEN)
    async def neue_spiele_pruefen():
        channel = bot.get_channel(STATISTIK_CHANNEL_ID)
        if channel is None:
            print(f"[Statistik] Channel {STATISTIK_CHANNEL_ID} nicht gefunden")
            return
        # Bereits gepostete Spiele aus den letzten Nachrichten (schützt auch vor Doppelposts)
        bekannt = set()
        async for nachricht in channel.history(limit=200):
            for embed in nachricht.embeds:
                if embed.footer and embed.footer.text:
                    t = FOOTER_MUSTER.search(embed.footer.text)
                    if t:
                        bekannt.add(t[1])

        neue = []
        async with aiohttp.ClientSession() as session:
            for spielart in SPIELARTEN:
                for match in await hole_spiele(session, spielart):
                    if str(match.get("matchId")) not in bekannt:
                        neue.append((int(match.get("timestamp", 0) or 0), spielart, match))
                        bekannt.add(str(match.get("matchId")))

        for _, spielart, match in sorted(neue, key=lambda n: n[0]):  # ältestes zuerst
            await channel.send(embed=erstelle_spielbericht(match, spielart))
        if neue:
            print(f"[Statistik] {len(neue)} neue Spiele gepostet")

    @neue_spiele_pruefen.before_loop
    async def warten_bis_bereit():
        await bot.wait_until_ready()

    @neue_spiele_pruefen.error
    async def fehler_im_durchlauf(fehler):
        print(f"[Statistik] Fehler: {fehler!r}")

    @bot.listen("on_ready")
    async def statistik_starten():
        if not neue_spiele_pruefen.is_running():
            neue_spiele_pruefen.start()

    @bot.command(name="statistik")
    async def statistik(ctx, art: str = "alle"):
        """!statistik [liga|playoffs|freundschaft]"""
        art = art.lower()
        kurz_zu_ea = {kurz: ea for ea, (_, _, kurz) in SPIELARTEN.items()}
        if art != "alle" and art not in kurz_zu_ea:
            await ctx.send("❌ Benutze `!statistik`, `!statistik liga`, "
                           "`!statistik playoffs` oder `!statistik freundschaft`.")
            return
        channel = bot.get_channel(STATISTIK_CHANNEL_ID)
        if channel is None:
            await ctx.send("❌ Statistik-Channel nicht gefunden.")
            return
        async with ctx.typing():
            berichte = list((await lies_channel(channel)).values())
            if art != "alle":
                berichte = [b for b in berichte if b[1] == kurz_zu_ea[art]]
            titel = "Alle Spiele" if art == "alle" else SPIELARTEN[kurz_zu_ea[art]][0]
            await ctx.send(embed=erstelle_statistik_embed(berichte, titel))
