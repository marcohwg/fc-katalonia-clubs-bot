"""Push-Nachrichten für Katalonia Hub (Web Push, funktioniert auf Android und auf dem iPhone,
wenn die App über "Zum Home-Bildschirm" installiert ist).

Kein extra Speicher nötig: Schlüssel und Push-Abos liegen als Nachrichten im versteckten
Channel #app-daten (legt der Bot selbst an, nur Admins/Bot sehen ihn).
Bitte dort nichts löschen – sonst muss jeder Push neu aktivieren.

Push-Arten (jeder kann sie im Profil einzeln an/aus machen):
  spieltage   – neuer Termin in einem Spieltage-Channel, den man sehen kann
  erinnerung  – 1 Stunde vor einem Termin, für den man eingetragen ist
  totw        – Team of the Week wurde veröffentlicht
  level       – eigener Level-Aufstieg (Karte im Forum)
  durchsagen  – neue Nachricht im Ankündigungs-Channel, aber nur wenn darin @Member/@everyone gepingt wird
"""

import asyncio
import base64
import hashlib
import io
import json
import re
import time
from datetime import datetime, timedelta

import discord
from discord.ext import tasks

DATEN_CHANNEL = "app-daten"
ARTEN = ["spieltage", "erinnerung", "totw", "level", "durchsagen"]
DURCHSAGE_WOERTER = ("ankündig", "ankuendig", "announcement", "durchsage", "news")


def b64url(daten):
    return base64.urlsafe_b64encode(daten).rstrip(b"=").decode()


def termin_uhrzeit(info):
    """Uhrzeit aus dem freien Text: "19:00", "19 Uhr", "20.30 Uhr", "18uhr". Ohne Uhrzeit: None."""
    text = (info or "").lower()
    m = re.search(r"(?<![\d.])(\d{1,2}):(\d{2})(?!\d)", text)
    if not m:
        m = re.search(r"(?<![\d.])(\d{1,2})(?:[.:](\d{2}))?\s*uhr", text)
    if not m:
        return None
    std, minute = int(m[1]), int(m[2] or 0)
    if std > 23 or minute > 59:
        return None
    return std, minute


class PushDienst:
    def __init__(self, bot, app_url):
        self.bot = bot
        self.app_url = app_url
        self.vapid = None
        self.oeffentlich = None
        self.abos = {}            # schlüssel -> {"uid", "abo", "arten", "msg_id"}
        self.channel = None
        self.bereit = asyncio.Event()
        self.erinnert = set()
        self.psn_cache = (0, {})

    # ---------- Speicher in #app-daten ----------
    async def channel_holen(self, guild):
        ch = discord.utils.find(lambda c: c.name.endswith(DATEN_CHANNEL), guild.text_channels)
        if ch:
            return ch
        vorlage = discord.utils.find(lambda c: "statistik-daten" in c.name, guild.text_channels)
        rechte = {guild.default_role: discord.PermissionOverwrite(view_channel=False),
                  guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                                        read_message_history=True, attach_files=True)}
        ch = await guild.create_text_channel(DATEN_CHANNEL, overwrites=rechte,
                                             category=vorlage.category if vorlage else None,
                                             topic="Daten für Katalonia Hub (Push). Bitte nichts löschen.")
        print(f"[Push] Channel #{DATEN_CHANNEL} angelegt")
        return ch

    async def laden(self):
        from py_vapid import Vapid
        guild = self.bot.guilds[0] if self.bot.guilds else None
        if guild is None:
            return
        self.channel = await self.channel_holen(guild)
        pem = None
        async for n in self.channel.history(limit=None, oldest_first=True):
            if n.author.id != self.bot.user.id:
                continue
            if n.content.startswith("vapid") and n.attachments:
                pem = await n.attachments[0].read()
            elif n.content.startswith("push ") and n.attachments:
                try:
                    eintrag = json.loads(await n.attachments[0].read())
                    eintrag["msg_id"] = n.id
                    self.abos[self.schluessel(eintrag["abo"])] = eintrag
                except (ValueError, KeyError, discord.HTTPException):
                    pass
        if pem is None:
            v = Vapid()
            v.generate_keys()
            pem = v.private_pem()
            await self.channel.send("vapid (Schlüssel für Push – nicht löschen)",
                                    file=discord.File(io.BytesIO(pem), "vapid.pem"))
            print("[Push] Neuer Push-Schlüssel erzeugt")
        self.vapid = Vapid.from_pem(pem)
        from cryptography.hazmat.primitives import serialization
        roh = self.vapid.public_key.public_bytes(serialization.Encoding.X962,
                                                 serialization.PublicFormat.UncompressedPoint)
        self.oeffentlich = b64url(roh)
        self.bereit.set()
        print(f"[Push] bereit – {len(self.abos)} Geräte angemeldet")

    @staticmethod
    def schluessel(abo):
        return hashlib.sha256(abo["endpoint"].encode()).hexdigest()[:24]

    async def speichern(self, eintrag):
        daten = {k: v for k, v in eintrag.items() if k != "msg_id"}
        datei = discord.File(io.BytesIO(json.dumps(daten).encode()), "abo.json")
        if eintrag.get("msg_id"):
            try:
                alt = await self.channel.fetch_message(eintrag["msg_id"])
                await alt.edit(attachments=[datei])
                return
            except discord.HTTPException:
                pass
        n = await self.channel.send(f"push {eintrag['uid']}", file=datei)
        eintrag["msg_id"] = n.id

    async def loeschen(self, schluessel):
        eintrag = self.abos.pop(schluessel, None)
        if eintrag and eintrag.get("msg_id"):
            try:
                await (await self.channel.fetch_message(eintrag["msg_id"])).delete()
            except discord.HTTPException:
                pass

    # ---------- Abos verwalten (von der Web-App aufgerufen) ----------
    def arten_von(self, uid):
        for e in self.abos.values():
            if e["uid"] == uid:
                return e["arten"]
        return {a: True for a in ARTEN}

    def geraete_von(self, uid):
        return [e for e in self.abos.values() if e["uid"] == uid]

    async def abo_setzen(self, uid, abo):
        await self.bereit.wait()
        k = self.schluessel(abo)
        eintrag = self.abos.get(k) or {"uid": uid, "arten": dict(self.arten_von(uid))}
        geaendert = eintrag.get("abo") != abo or eintrag["uid"] != uid
        eintrag.update(uid=uid, abo=abo)
        self.abos[k] = eintrag
        if geaendert or not eintrag.get("msg_id"):
            await self.speichern(eintrag)

    async def abo_entfernen(self, abo):
        await self.loeschen(self.schluessel(abo))

    async def arten_setzen(self, uid, arten):
        arten = {a: bool(arten.get(a, True)) for a in ARTEN}
        for e in self.geraete_von(uid):
            if e["arten"] != arten:
                e["arten"] = arten
                await self.speichern(e)
        return arten

    # ---------- Senden ----------
    def _senden_sync(self, abo, nutzlast):
        from pywebpush import webpush, WebPushException
        try:
            webpush(abo, json.dumps(nutzlast), vapid_private_key=self.vapid,
                    vapid_claims={"sub": self.app_url()}, ttl=6 * 3600)
            return "ok"
        except WebPushException as e:
            code = getattr(e.response, "status_code", None)
            return "weg" if code in (404, 410) else f"fehler {code}"
        except Exception as e:   # Netzwerk o. Ä. – nie den Bot stören
            return f"fehler {type(e).__name__}"

    async def senden(self, uids, art, titel, text, url="/"):
        if not self.bereit.is_set():
            return 0
        nutzlast = {"title": titel, "body": text[:180], "url": url, "tag": art}
        ziele = [(k, e) for k, e in list(self.abos.items())
                 if e["uid"] in uids and (art == "test" or e["arten"].get(art, True))]
        ergebnisse = await asyncio.gather(*(asyncio.to_thread(self._senden_sync, e["abo"], nutzlast)
                                            for _, e in ziele))
        for (k, _), erg in zip(ziele, ergebnisse):
            if erg == "weg":
                await self.loeschen(k)
            elif erg != "ok":
                print(f"[Push] {art}: {erg}")
        ok = sum(1 for e in ergebnisse if e == "ok")
        if ziele:
            print(f"[Push] {art}: {ok}/{len(ziele)} Geräte – {titel}")
        return ok

    def alle_uids(self):
        return {e["uid"] for e in self.abos.values()}

    def uids_mit_sicht(self, ch):
        ergebnis = set()
        for uid in self.alle_uids():
            m = ch.guild.get_member(uid)
            if m and ch.permissions_for(m).view_channel:
                ergebnis.add(uid)
        return ergebnis

    # ---------- PSN -> Discord (aus den Anmelde-Berichten in #verwaltung) ----------
    async def psn_zu_uid(self, guild):
        if time.time() - self.psn_cache[0] < 3600:
            return self.psn_cache[1]
        zuordnung = {}
        ch = discord.utils.find(lambda c: c.name.endswith("verwaltung"), guild.text_channels)
        if ch:
            async for n in ch.history(limit=500):
                for e in n.embeds:
                    felder = {f.name: f.value for f in e.fields}
                    m = re.search(r"<@!?(\d+)>", felder.get("Discord", ""))
                    if m and felder.get("PSN-Name"):
                        zuordnung.setdefault(felder["PSN-Name"].strip().lower(), int(m[1]))
        self.psn_cache = (time.time(), zuordnung)
        return zuordnung


def richte_push_ein(bot, hub, push, termin_datum, heute_berlin):
    """Hört auf Bot-Nachrichten und schickt die passenden Pushes."""

    @bot.listen("on_ready")
    async def push_starten():
        if not push.bereit.is_set():
            try:
                await push.laden()
            except Exception as e:  # Push darf den Bot nie stören
                print(f"[Push] konnte nicht starten: {e}")
        if not erinnerungen.is_running():
            erinnerungen.start()

    def ist_durchsage_channel(ch):
        return any(w in getattr(ch, "name", "").lower() for w in DURCHSAGE_WOERTER)

    @bot.listen("on_raw_message_delete")
    async def durchsage_geloescht(ereignis):
        if ist_durchsage_channel(bot.get_channel(ereignis.channel_id)):
            hub.durchsagen_cache = (0, [])

    @bot.listen("on_raw_message_edit")
    async def durchsage_geaendert(ereignis):
        if ist_durchsage_channel(bot.get_channel(ereignis.channel_id)):
            hub.durchsagen_cache = (0, [])

    @bot.listen("on_message")
    async def push_bei_nachricht(n):
        if n.guild is not None and ist_durchsage_channel(n.channel):
            hub.durchsagen_cache = (0, [])     # App zeigt die neue Durchsage sofort
        if not push.bereit.is_set() or n.guild is None:
            return
        try:
            name = getattr(n.channel, "name", "").lower()
            # 1) Neuer Spieltag
            if n.author.id == bot.user.id and n.embeds and "spieltag" in name:
                titel = n.embeds[0].title or ""
                if "Matchday" in titel or "Internmatch" in titel:
                    d = hub.termin_daten(n, n.channel, n.guild)
                    team = "FC Katalonia 2" if d["team"] == "2" else "FC Katalonia"
                    await push.senden(push.uids_mit_sicht(n.channel), "spieltage",
                                      f"📅 Neuer Spieltag – {team}", f"{d['info']}\nJetzt eintragen!")
                    hub.cache = (0, None)
                return
            # 2) Team of the Week veröffentlicht
            if n.author.id == bot.user.id and name.endswith("totw") and (n.embeds or n.attachments):
                await push.senden(push.uids_mit_sicht(n.channel), "totw", "⭐ Team of the Week ist da",
                                  "Schau nach, ob du drin bist!")
                return
            # 3) Level-Aufstieg in einem Karten-Thread
            if n.author.id == bot.user.id and n.content.startswith("⬆️ **Level-Aufstieg!**") \
                    and isinstance(n.channel, discord.Thread):
                start = await n.channel.parent.fetch_message(n.channel.id) if n.channel.parent else None
                m = re.search(r"PSN: `([^`]+)`", start.content if start else "")
                if m:
                    uid = (await push.psn_zu_uid(n.guild)).get(m[1].strip().lower())
                    if uid:
                        text = re.sub(r"[*_`]", "", n.content.split("\n")[0]).replace("⬆️ ", "")
                        await push.senden({uid}, "level", "⬆️ Level-Aufstieg!", text)
                return
            # 4) Durchsage
            if any(w in name for w in DURCHSAGE_WOERTER) and not n.author.bot \
                    and (n.role_mentions or n.mention_everyone):     # nur mit @Member / @everyone pingen
                text = n.clean_content or "Neue Durchsage"
                await push.senden(push.uids_mit_sicht(n.channel) - {n.author.id}, "durchsagen",
                                  f"📢 Durchsage von {n.author.display_name}", text)
        except Exception as e:
            print(f"[Push] Fehler bei Nachricht: {e}")

    @tasks.loop(minutes=5)
    async def erinnerungen():
        if not push.bereit.is_set() or not bot.guilds:
            return
        from zoneinfo import ZoneInfo
        jetzt = datetime.now(ZoneInfo("Europe/Berlin"))
        try:
            for t in await hub.termine_laden(bot.guilds[0]):
                if t["vorbei"] or t["id"] in push.erinnert or t["art"] != "termin":
                    continue
                uhr = termin_uhrzeit(t["info"])
                if not uhr:
                    continue
                datum = datetime.fromisoformat(t["datum"]).date()
                beginn = datetime(datum.year, datum.month, datum.day, uhr[0], uhr[1], tzinfo=jetzt.tzinfo)
                bis = (beginn - jetzt).total_seconds() / 60
                if 50 <= bis <= 65:
                    push.erinnert.add(t["id"])
                    uids = {int(x["id"]) for x in t["teilnehmer"] if x["id"]}
                    await push.senden(uids, "erinnerung", f"⏰ In 1 Stunde: {uhr[0]:02d}:{uhr[1]:02d} Uhr",
                                      t["info"])
                elif bis < 50:
                    push.erinnert.add(t["id"])   # nach Neustart nicht verspätet erinnern
        except Exception as e:
            print(f"[Push] Erinnerungen: {e}")
