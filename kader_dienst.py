"""Kader für Katalonia Hub: liest die Spielerkarten aus dem Forum (wie /karte sie anlegt)
und rechnet die Werte für die Kartenrückseite aus den Spieldaten in #statistik-daten aus."""

import re
import time
from datetime import datetime, timedelta

import discord

import ea_statistik
import wochenwertung as ww
from karten import INFO_MUSTER, POSITIONEN, UEBERSICHT_MARKE, discord_id_aus, karten_forum

CACHE_SEKUNDEN = 300


def quote(teil, ganz):
    return round(100 * teil / ganz) if ganz else None


def totw_zaehlen(alle):
    """Wie oft war jemand im TOTW / Spieler der Woche (alle abgeschlossenen Wochen)."""
    if not alle:
        return {}, {}
    jetzt = datetime.now(ww.BERLIN)
    start, ende = ww.wochen_grenzen(datetime.fromtimestamp(min(m["zeit"] for m in alle), ww.BERLIN) + timedelta(hours=1))
    totw, sdw = {}, {}
    while ende <= jetzt:
        woche = ww.spiele_der_woche(alle, start, ende)
        if woche:
            werte = ww.spielerwerte(woche)
            for spieler in ww.totw_auswahl(werte).values():
                for name, _ in spieler:
                    totw[name.lower()] = totw.get(name.lower(), 0) + 1
            bester = ww.spieler_der_woche(werte)
            if bester:
                sdw[bester[0].lower()] = sdw.get(bester[0].lower(), 0) + 1
        start, ende = ende, ende + timedelta(days=7)
    return totw, sdw


class KaderDienst:
    def __init__(self, bot):
        self.bot = bot
        self.wertung = ww.Wochenwertung(bot)
        self.cache = (0, None)
        self.anhaenge = {}      # thread_id -> Attachment
        self.bilder = {}        # attachment_id -> bytes
        self.sperre = None

    async def laden(self, guild):
        import asyncio
        if self.sperre is None:
            self.sperre = asyncio.Lock()
        async with self.sperre:
            if time.time() - self.cache[0] < CACHE_SEKUNDEN and self.cache[1] is not None:
                return self.cache[1]
            karten = await self._karten(guild)
            try:
                alle = await self.wertung.alle_spiele(guild)
            except Exception as e:
                print(f"[Kader] Spieldaten nicht lesbar: {e}")
                alle = []
            details = ea_statistik.spielerwerte(alle)
            punkte = ww.spielerwerte(alle)
            totw, sdw = totw_zaehlen(alle)
            klein = {k.lower(): v for k, v in details.items()}
            klein_p = {k.lower(): v for k, v in punkte.items()}
            for k in karten:
                psn = k["psn"].lower()
                d, p = klein.get(psn), klein_p.get(psn)
                spiele = d["spiele"] if d else 0
                lvl, titel = ww.level_fuer(spiele)
                naechstes = ww.naechstes_level(spiele)
                k.update(level=lvl, titel=titel, spiele=spiele,
                         naechstes={"ab": naechstes[0], "titel": naechstes[1]} if naechstes else None,
                         level_ab=ww.LEVEL[lvl - 1][0])
                k["werte"] = {
                    "spiele": spiele,
                    "tore": d["tore"] if d else 0,
                    "vorlagen": d["vorlagen"] if d else 0,
                    "schnitt": round(p["schnitt"], 1) if p else None,
                    "note": round(d["noten"] / spiele, 1) if spiele else None,
                    "mom": d["mom"] if d else 0,
                    "passquote": quote(d["pa"], d["pv"]) if d else None,
                    "zweikampf": quote(d["zg"], d["zv"]) if d else None,
                    "torquote": quote(d["tore"], d["schuesse"]) if d else None,
                    "paraden": d["paraden"] if d else 0,
                    "weisse_westen": d["weisse_westen"] if d else 0,
                    "rot": d["rot"] if d else 0,
                    "bilanz": [d["S"], d["U"], d["N"]] if d else [0, 0, 0],
                    "k1": p["teams"].get("FC Katalonia", 0) if p else 0,
                    "k2": p["teams"].get("FC Katalonia 2", 0) if p else 0,
                    "totw": totw.get(psn, 0),
                    "sdw": sdw.get(psn, 0),
                }
            karten.sort(key=lambda k: (POSITIONEN.index(k["pos"]), -k["level"], -k["spiele"], k["name"].lower()))
            self.cache = (time.time(), karten)
            return karten

    async def _karten(self, guild):
        forum = karten_forum(guild)
        if forum is None:
            return []
        threads = list(forum.threads)
        async for t in forum.archived_threads(limit=None):
            threads.append(t)
        karten, gesehen = [], set()
        for t in threads:
            if t.id in gesehen:
                continue
            gesehen.add(t.id)
            try:
                start = await t.fetch_message(t.id)     # frisch holen, damit die Bild-Adresse gültig ist
            except discord.HTTPException:
                continue
            if start.author.id != self.bot.user.id or UEBERSICHT_MARKE in (start.content or ""):
                continue
            treffer = INFO_MUSTER.search(start.content or "")
            if not treffer or not start.attachments:
                continue
            pos = next((tg.name.upper().split()[-1] for tg in t.applied_tags
                        if tg.name.upper().split() and tg.name.upper().split()[-1] in POSITIONEN), "MF")
            raritaet = re.search(r"Rarität \*\*([^*]+)\*\*", start.content)
            anhang = start.attachments[0]
            self.anhaenge[t.id] = anhang
            did = discord_id_aus(start.content)
            karten.append({"id": str(t.id), "name": t.name, "psn": treffer["psn"], "pos": pos,
                           "discord": str(did) if did else None,
                           "raritaet": raritaet[1] if raritaet else "",
                           "bild": f"/api/karte/{t.id}.jpg?v={anhang.id}", "link": t.jump_url})
        return karten

    async def bild(self, thread_id):
        anhang = self.anhaenge.get(thread_id)
        if anhang is None:
            return None
        if anhang.id not in self.bilder:
            if len(self.bilder) > 120:
                self.bilder.clear()
            self.bilder[anhang.id] = await anhang.read()
        return self.bilder[anhang.id]
