"""Spielerkarten im Forum: /karte macht aus einem KI-Bild eine Karte mit Rahmen je nach Level.

/karte spieler:<PSN> bild:<Datei> position:<TW|ABW|MF|ST> [name:<Anzeigename>]   (nur Manager)
  -> Karte wird im Forum gepostet (Titel = Name, Tag = Position). Gibt es schon eine Karte
     für den PSN-Namen, wird sie ersetzt statt doppelt gepostet.
Sonntag 20:30 (und mit !karten) werden alle Karten neu berechnet: neue Spielzahlen, und bei
einem Level-Aufstieg bekommt die Karte den neuen Rahmen + eine Glückwunsch-Nachricht.

Ganz oben im Forum hängt ein angehefteter Beitrag "📋 KADER-ÜBERSICHT" mit allen Karten nach
Position (wird nach jeder neuen Karte und sonntags neu gebaut, !kader baut ihn sofort).

Das Originalbild liegt als Kopie im versteckten Channel #statistik-daten ("Kartenfoto"),
damit der Bot die Karte später neu rahmen kann. -> Diese Nachrichten nicht löschen.
"""

import io
import re
from datetime import time
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import tasks

from bot_hilfen import ist_manager
from karte_bild import RARITAETEN, kader_bild, karte_bild
from wochenwertung import LEVEL, Wochenwertung, level_fuer

BERLIN = ZoneInfo("Europe/Berlin")
POSITIONEN = ["TW", "ABW", "MF", "ST"]
UEBERSICHT_MARKE = "📋 KADER-ÜBERSICHT"
UEBERSICHT_TAG = "📋 Übersicht"
INFO_MUSTER = re.compile(r"PSN: `(?P<psn>[^`]+)`.*?Foto: (?P<foto>\d+)", re.S)
DISCORD_MUSTER = re.compile(r"Discord: (\d+)")


def discord_id_aus(inhalt):
    t = DISCORD_MUSTER.search(inhalt or "")
    return int(t[1]) if t else None


def karten_forum(guild):
    """Das Forum, dessen Tags die Positionen enthalten (TW, ABW, MF, ST)."""
    for forum in getattr(guild, "forums", []):
        namen = " ".join(t.name.upper() for t in forum.available_tags)
        if all(p in namen for p in POSITIONEN):
            return forum
    return None


def tag_fuer(forum, position):
    for tag in forum.available_tags:
        teile = tag.name.upper().split()
        if teile and teile[-1] == position:
            return tag
    return None


def info_text(psn, level, foto_id, discord_id=None):
    titel = LEVEL[level - 1][1]
    return (f"🎴 **Level {level} – {titel}** · Rarität **{RARITAETEN[level][0].title()}**\n"
            f"-# PSN: `{psn}` · Foto: {foto_id}" + (f" · Discord: {discord_id}" if discord_id else ""))


def spieler_summen(alle, psn):
    spiele = tore = vorlagen = 0
    for m in alle:
        for p in m["spieler"]:
            if p["name"].lower() == psn.lower():
                spiele += 1
                tore += p.get("tore", 0)
                vorlagen += p.get("vorlagen", 0)
    return spiele, tore, vorlagen


class Karten:
    def __init__(self, bot):
        self.bot = bot
        self.wertung = Wochenwertung(bot)

    def archiv(self, guild):
        return self.wertung.speicher["1"].channel(guild)

    async def alle_karten(self, forum):
        """(thread, psn, foto_id, level) für jede Karte im Forum."""
        threads = list(forum.threads)
        async for t in forum.archived_threads(limit=None):
            threads.append(t)
        karten = []
        for t in threads:
            try:
                start = t.starter_message or await t.fetch_message(t.id)
            except discord.HTTPException:
                continue
            if start.author.id != self.bot.user.id:
                continue
            treffer = INFO_MUSTER.search(start.content or "")
            if treffer:
                lvl = re.search(r"Level (\d+)", start.content)
                karten.append((t, start, treffer["psn"], int(treffer["foto"]), int(lvl[1]) if lvl else 1))
        return karten

    async def foto_laden(self, guild, foto_id):
        archiv = self.archiv(guild)
        nachricht = await archiv.fetch_message(foto_id)
        return await nachricht.attachments[0].read()

    async def karte_rendern(self, foto, anzeigename, psn, position, alle):
        spiele, tore, vorlagen = spieler_summen(alle, psn)
        level, titel = level_fuer(spiele)
        datei = discord.File(karte_bild(foto, anzeigename, position, level, titel, spiele, tore, vorlagen),
                             filename="karte.jpg")
        return datei, level

    async def kader_aktualisieren(self, guild):
        """Baut das Übersichtsbild (alle Karten nach Position) und hält es als angehefteten Beitrag oben."""
        from datetime import datetime
        forum = karten_forum(guild)
        if forum is None:
            return False
        eintraege, uebersicht = [], None
        threads = list(forum.threads)
        async for t in forum.archived_threads(limit=None):
            threads.append(t)
        for t in threads:
            try:
                start = t.starter_message or await t.fetch_message(t.id)
            except discord.HTTPException:
                continue
            if start.author.id != self.bot.user.id:
                continue
            if UEBERSICHT_MARKE in (start.content or ""):
                uebersicht = (t, start)
                continue
            if not INFO_MUSTER.search(start.content or "") or not start.attachments:
                continue
            position = next((tg.name.upper().split()[-1] for tg in t.applied_tags
                             if tg.name.upper().split()[-1] in POSITIONEN), "MF")
            lvl = re.search(r"Level (\d+)", start.content)
            eintraege.append((position, int(lvl[1]) if lvl else 1, t.name, await start.attachments[0].read()))
        if not eintraege:
            return False
        datei = discord.File(kader_bild(eintraege, datetime.now(BERLIN).strftime("%d.%m.%Y")), filename="kader.jpg")
        inhalt = (f"{UEBERSICHT_MARKE}\nAlle Spielerkarten nach Position – oben nach Level sortiert.\n"
                  "Einzelne Positionen: oben auf 🧤 TW · 🛡️ ABW · 🔄 MF · 🎯 ST tippen.")
        if uebersicht:
            thread, start = uebersicht
            await start.edit(content=inhalt, attachments=[datei])
        else:
            tag = next((t for t in forum.available_tags if t.name == UEBERSICHT_TAG), None)
            if tag is None and len(forum.available_tags) < 20:
                await forum.edit(available_tags=list(forum.available_tags) + [discord.ForumTag(name=UEBERSICHT_TAG)])
                forum = guild.get_channel(forum.id) or forum
                tag = next((t for t in forum.available_tags if t.name == UEBERSICHT_TAG), None)
            ergebnis = await forum.create_thread(name="📋 KADER-ÜBERSICHT", content=inhalt, file=datei,
                                                 applied_tags=[tag] if tag else [])
            thread = ergebnis.thread
        try:
            await thread.edit(pinned=True, archived=False)
        except discord.HTTPException as fehler:
            print(f"[Karten] Anheften fehlgeschlagen: {fehler!r}")
        return True

    async def alle_aktualisieren(self, guild):
        """Spielzahlen auf allen Karten erneuern; bei Level-Aufstieg neuer Rahmen + Glückwunsch."""
        forum = karten_forum(guild)
        if forum is None:
            return 0, 0
        alle = await self.wertung.alle_spiele(guild)
        neu, aufstiege = 0, 0
        for thread, start, psn, foto_id, alt_level in await self.alle_karten(forum):
            try:
                foto = await self.foto_laden(guild, foto_id)
            except Exception as fehler:
                print(f"[Karten] Foto für {psn} fehlt: {fehler!r}")
                continue
            position = next((tg.name.upper().split()[-1] for tg in thread.applied_tags
                             if tg.name.upper().split()[-1] in POSITIONEN), "MF")
            datei, level = await self.karte_rendern(foto, thread.name, psn, position, alle)
            await start.edit(content=info_text(psn, level, foto_id, discord_id_aus(start.content)), attachments=[datei])
            neu += 1
            if level > alt_level:
                aufstiege += 1
                rar = RARITAETEN[level][0].title()
                await thread.send(f"⬆️ **Level-Aufstieg!** {thread.name} ist jetzt **Level {level} – "
                                  f"{LEVEL[level - 1][1]}** und hat eine **{rar}-Karte** 🔥")
        if neu:
            await self.kader_aktualisieren(guild)
        return neu, aufstiege


def richte_karten_ein(bot):
    """Aus bot.py aufrufen, bevor bot.run(...) kommt."""
    karten = Karten(bot)

    async def psn_vorschlaege(interaction: discord.Interaction, eingabe: str):
        try:
            alle = await karten.wertung.alle_spiele(interaction.guild)
        except Exception:
            return []
        zaehler = {}
        for m in alle:
            for p in m["spieler"]:
                zaehler[p["name"]] = zaehler.get(p["name"], 0) + 1
        namen = sorted((n for n in zaehler if eingabe.lower() in n.lower()), key=lambda n: (-zaehler[n], n.lower()))
        return [app_commands.Choice(name=f"{n} ({zaehler[n]} Spiele)", value=n) for n in namen[:25]]

    @bot.tree.command(name="karte", description="Spielerkarte aus einem KI-Bild erstellen (nur Manager)")
    @app_commands.describe(spieler="PSN-Name des Spielers",
                           bild="Das KI-Bild (hochkant am besten) – bei bestehender Karte weglassen = altes Bild",
                           position="Position für den Tag im Forum",
                           name="Name auf der Karte (sonst der PSN-Name)",
                           mitglied="Discord-Account des Spielers (damit die App seine Karte findet)")
    @app_commands.rename(mitglied="discord")
    @app_commands.choices(position=[app_commands.Choice(name=p, value=p) for p in POSITIONEN])
    @app_commands.autocomplete(spieler=psn_vorschlaege)
    async def karte(interaction: discord.Interaction, spieler: str, position: app_commands.Choice[str],
                    bild: discord.Attachment = None, name: str = None, mitglied: discord.Member = None):
        if not ist_manager(interaction.user):
            await interaction.response.send_message("❌ Das dürfen nur Manager.", ephemeral=True)
            return
        if bild and not (bild.content_type or "").startswith("image/"):
            await interaction.response.send_message("❌ Bitte ein Bild anhängen (JPG oder PNG).", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        forum = karten_forum(guild)
        archiv = karten.archiv(guild)
        if forum is None:
            await interaction.followup.send("❌ Kein Forum mit den Tags TW, ABW, MF, ST gefunden.", ephemeral=True)
            return
        if archiv is None:
            await interaction.followup.send("❌ Channel #statistik-daten nicht gefunden.", ephemeral=True)
            return
        vorhanden = next((k for k in await karten.alle_karten(forum) if k[2].lower() == spieler.lower()), None)
        if bild:
            foto = await bild.read()
            # Original sichern (damit der Bot später neu rahmen kann)
            gesichert = await archiv.send(f"Kartenfoto PSN: `{spieler}`",
                                          file=discord.File(io.BytesIO(foto), filename=f"foto{_endung(bild)}"))
            foto_id = gesichert.id
        elif vorhanden:
            foto_id = vorhanden[3]
            try:
                foto = await karten.foto_laden(guild, foto_id)
            except Exception:
                await interaction.followup.send("❌ Das alte Foto ist weg – bitte ein Bild anhängen.", ephemeral=True)
                return
        else:
            await interaction.followup.send("❌ Für eine neue Karte bitte ein Bild anhängen.", ephemeral=True)
            return
        anzeigename = (name or (vorhanden[0].name if vorhanden and not bild else spieler)).strip()[:40]
        alle = await karten.wertung.alle_spiele(guild)
        datei, level = await karten.karte_rendern(foto, anzeigename, spieler, position.value, alle)
        tag = tag_fuer(forum, position.value)
        discord_id = mitglied.id if mitglied else (discord_id_aus(vorhanden[1].content) if vorhanden else None)
        inhalt = info_text(spieler, level, foto_id, discord_id)
        if vorhanden:
            thread, start = vorhanden[0], vorhanden[1]
            await start.edit(content=inhalt, attachments=[datei])
            await thread.edit(name=anzeigename, applied_tags=[tag] if tag else [], archived=False)
            await interaction.followup.send(f"✅ Karte von **{anzeigename}** ersetzt: {thread.jump_url}", ephemeral=True)
            await karten.kader_aktualisieren(guild)
            return
        ergebnis = await forum.create_thread(name=anzeigename, content=inhalt, file=datei,
                                             applied_tags=[tag] if tag else [])
        await interaction.followup.send(
            f"✅ Karte erstellt: {ergebnis.thread.jump_url} – Level {level}, {RARITAETEN[level][0].title()}",
            ephemeral=True)
        await karten.kader_aktualisieren(guild)

    @tasks.loop(time=time(20, 30, tzinfo=BERLIN))
    async def sonntags_aktualisieren():
        from datetime import datetime
        if datetime.now(BERLIN).weekday() != 6:
            return
        for guild in bot.guilds:
            neu, auf = await karten.alle_aktualisieren(guild)
            print(f"[Karten] {neu} Karten aktualisiert, {auf} Level-Aufstiege")

    @sonntags_aktualisieren.error
    async def fehler(err):
        print(f"[Karten] Fehler: {err!r}")

    gestartet = False

    @bot.listen("on_ready")
    async def starten():
        nonlocal gestartet
        if not gestartet:
            gestartet = True
            sonntags_aktualisieren.start()

    @bot.command(name="karten-check", aliases=["kartencheck", "karten_check"])
    async def karten_check(ctx):
        """!karten-check – zeigt, welche Karte zu welchem Discord-Account gehört (nur Manager)."""
        if not ist_manager(ctx.author):
            await ctx.send("❌ Das dürfen nur Manager.")
            return
        forum = karten_forum(ctx.guild)
        if forum is None:
            await ctx.send("❌ Kein Karten-Forum gefunden.")
            return
        async with ctx.typing():
            # PSN -> Discord aus den Anmelde-Berichten in #verwaltung
            psn_zu_id = {}
            verwaltung = discord.utils.find(lambda c: c.name.endswith("verwaltung"), ctx.guild.text_channels)
            if verwaltung:
                async for n in verwaltung.history(limit=1000):
                    for e in n.embeds:
                        felder = {f.name: f.value for f in e.fields}
                        t = re.search(r"<@!?(\d+)>", felder.get("Discord", ""))
                        if t and felder.get("PSN-Name"):
                            psn_zu_id.setdefault(felder["PSN-Name"].strip().lower(), int(t[1]))
            namen = {}
            for m in ctx.guild.members:
                for n in {m.display_name.lower(), m.name.lower()}:
                    namen.setdefault(n, m.id)
            fest, auto, fehlt = [], [], []
            for thread, start, psn, _foto, _lvl in await karten.alle_karten(forum):
                did = discord_id_aus(start.content)
                m = ctx.guild.get_member(did) if did else None
                if m:
                    fest.append(f"**{thread.name}** → {m.mention}")
                    continue
                gefunden = psn_zu_id.get(psn.lower()) or namen.get(psn.lower()) or namen.get(thread.name.lower())
                m = ctx.guild.get_member(gefunden) if gefunden else None
                if m:
                    auto.append(f"**{thread.name}** → {m.mention} (erkannt)")
                else:
                    fehlt.append(f"**{thread.name}** · PSN `{psn}`")

        def block(titel, zeilen):
            text = "\n".join(zeilen) or "–"
            return titel, text if len(text) <= 1024 else text[:1000] + "\n…"

        embed = discord.Embed(title="🎴 Karten-Check", color=discord.Color.gold(),
                              description="Damit die App jedem seine Karte zeigt. Verknüpfen: "
                                          "`/karte spieler:<PSN> position:<Pos> discord:@Spieler` (ohne Bild).")
        for titel, text in (block(f"❌ Nicht zugeordnet ({len(fehlt)})", fehlt),
                            block(f"🟡 Automatisch erkannt ({len(auto)}) – besser fest verknüpfen", auto),
                            block(f"✅ Fest verknüpft ({len(fest)})", fest)):
            embed.add_field(name=titel, value=text, inline=False)
        await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    @bot.command(name="karten")
    async def karten_befehl(ctx):
        """!karten – alle Karten im Forum sofort aktualisieren (nur Manager)."""
        if not ist_manager(ctx.author):
            await ctx.send("❌ Das dürfen nur Manager.")
            return
        async with ctx.typing():
            neu, auf = await karten.alle_aktualisieren(ctx.guild)
        await ctx.send(f"✅ {neu} Karten aktualisiert, {auf} Level-Aufstiege. Kader-Übersicht ist neu.")

    @bot.command(name="kader")
    async def kader_befehl(ctx):
        """!kader – nur die Kader-Übersicht im Forum neu bauen (nur Manager)."""
        if not ist_manager(ctx.author):
            await ctx.send("❌ Das dürfen nur Manager.")
            return
        async with ctx.typing():
            ok = await karten.kader_aktualisieren(ctx.guild)
        await ctx.send("✅ Kader-Übersicht aktualisiert." if ok else "❌ Noch keine Karten im Forum.")


def _endung(anhang):
    t = re.search(r"\.(png|jpe?g|webp)$", anhang.filename or "", re.I)
    return "." + t[1].lower() if t else ".png"
