"""Katalonia Hub – die Web-App läuft im selben Prozess wie der Bot.

- Startet nur, wenn Render die Variable PORT setzt (also als "Web Service").
  Als "Background Worker" passiert hier nichts.
- Login mit Discord (OAuth2, nur "identify"). Wer nicht auf dem Server ist, kommt nicht rein.
- Keine eigene Datenbank: Termine und Anmeldungen stehen weiter in den Discord-Nachrichten
  von !termin. Wer sich in der App einträgt, steht also auch in Discord – und umgekehrt.

Render-Variablen:
  DISCORD_TOKEN          (gibt es schon)
  DISCORD_CLIENT_SECRET  (Discord Developer Portal → OAuth2 → Client Secret)
  APP_URL                (optional; sonst nimmt Render automatisch RENDER_EXTERNAL_URL)
"""

import asyncio
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

import aiohttp
import discord
from aiohttp import web

from bot_hilfen import ist_manager

ORDNER = Path(__file__).parent
SEITE = ORDNER / "webapp_seite.html"
COOKIE = "kh_sitzung"
SITZUNG_TAGE = 60
TERMIN_TAGE = 10                       # so alte Termine werden noch gezeigt
TERMIN_CHANNEL_WORT = "spieltag"       # Channels, deren Name das enthält, werden nach Terminen durchsucht
POSITIONEN = ["TW", "IV", "AV", "ZDM", "ZM", "ZOM", "Flügel", "ST"]
DISCORD_API = "https://discord.com/api/v10"
SLOT_ZU_POS = {"TW": "TW", "IV": "IV", "LV": "AV", "RV": "AV", "LZDM": "ZDM", "RZDM": "ZDM", "LZM": "ZM",
               "RZM": "ZM", "ZOM": "ZOM", "LM": "Flügel", "RM": "Flügel", "LF": "Flügel", "RF": "Flügel", "ST": "ST"}
POS_ZU_ROLLEN = {"TW": ["TW"], "IV": ["IV"], "AV": ["LV", "RV"], "ZDM": ["ZDM"], "ZM": ["ZM"], "ZOM": ["ZOM"],
                 "Flügel": ["LF", "RF"], "ST": ["ST"]}


def _schluessel():
    geheim = os.getenv("APP_SECRET") or os.getenv("DISCORD_TOKEN") or "lokal"
    return hashlib.sha256(("katalonia-hub|" + geheim).encode()).digest()


def sitzung_bauen(uid):
    teil = f"{uid}.{int(time.time())}"
    sig = hmac.new(_schluessel(), teil.encode(), hashlib.sha256).hexdigest()
    return f"{teil}.{sig}"


def sitzung_lesen(wert):
    try:
        uid, ts, sig = (wert or "").split(".")
        soll = hmac.new(_schluessel(), f"{uid}.{ts}".encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, soll):
            return None
        if time.time() - int(ts) > SITZUNG_TAGE * 86400:
            return None
        return int(uid)
    except (ValueError, TypeError):
        return None


def app_url():
    return (os.getenv("APP_URL") or os.getenv("RENDER_EXTERNAL_URL") or "http://localhost:8080").rstrip("/")


BERLIN = None


def heute_berlin():
    global BERLIN
    if BERLIN is None:
        from zoneinfo import ZoneInfo
        BERLIN = ZoneInfo("Europe/Berlin")
    return datetime.now(BERLIN).date()


def termin_datum(info, erstellt):
    """Datum des Termins aus dem freien Text ("20.12.26 18 Uhr", "Heute 20:30", "Morgen" ...).
    Ohne Datum im Text zählt der Tag, an dem der Termin gepostet wurde."""
    from zoneinfo import ZoneInfo
    tag_gepostet = erstellt.astimezone(ZoneInfo("Europe/Berlin")).date()
    text = (info or "").lower()
    # alle Kandidaten "TT.MM", "TT.MM.", "TT.MM.JJ", "TT/MM" – der erste gültige zählt (Uhrzeiten wie 19.30 fallen raus)
    for d in re.finditer(r"(?<![\d.:])(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?(?![\d:])", text):
        tag, monat = int(d[1]), int(d[2])
        if not (1 <= tag <= 31 and 1 <= monat <= 12):
            continue
        jahr = int(d[3]) if d[3] else tag_gepostet.year
        if jahr < 100:
            jahr += 2000
        try:
            datum = tag_gepostet.replace(year=jahr, month=monat, day=tag)
        except ValueError:
            continue
        if not d[3] and datum < tag_gepostet - timedelta(days=60):
            datum = datum.replace(year=jahr + 1)     # z. B. "02.01." im Dezember gepostet
        return datum
    if "übermorgen" in text or "uebermorgen" in text:
        return tag_gepostet + timedelta(days=2)
    if "morgen" in text:
        return tag_gepostet + timedelta(days=1)
    return tag_gepostet + timedelta(days=1)   # ohne Datum: erst ab übermorgen "vorbei" (sicherer)


def team_von_channel(ch):
    return "2" if re.search(r"2\W*$", ch.name) else "1"


def positionen_von(member):
    """Hauptposition = Rolle, deren letztes Wort ein Kürzel ist; Neben = "XY (Neben)"."""
    haupt, neben = None, []
    kuerzel = {"TW", "IV", "LV", "RV", "ZDM", "ZM", "ZOM", "LF", "RF", "ST"}
    for r in member.roles:
        n = r.name.strip()
        m = re.match(r"^(\S+) \(Neben\)$", n)
        if m and m[1] in kuerzel:
            neben.append(m[1])
        elif n.split() and n.split()[-1] in kuerzel and haupt is None:
            haupt = n.split()[-1]
    return haupt, neben


class HubApp:
    def __init__(self, bot, hilfen):
        self.bot = bot
        self.h = hilfen                 # Funktionen aus bot.py (Termin-Logik)
        self.sperren = {}
        self.oauth_status = {}
        self.cache = (0, None)
        self.push = None
        self.durchsagen_cache = (0, [])
        self.bild_cache = {}
        self.gesucht = {}
        from kader_dienst import KaderDienst
        self.kader = KaderDienst(bot)

    # ---------- Grundlagen ----------
    def mitglied(self, uid):
        for g in self.bot.guilds:
            m = g.get_member(uid)
            if m:
                return m
        return None

    def angemeldet(self, request):
        uid = sitzung_lesen(request.cookies.get(COOKIE))
        return self.mitglied(uid) if uid else None

    def sperre(self, mid):
        return self.sperren.setdefault(mid, asyncio.Lock())

    # ---------- Seiten ----------
    async def startseite(self, request):
        return web.Response(text=SEITE.read_text(encoding="utf-8"), content_type="text/html",
                            headers={"Cache-Control": "no-cache"})

    async def manifest(self, request):
        return web.json_response({
            "name": "Katalonia Hub", "short_name": "Katalonia", "start_url": "/", "display": "standalone",
            "background_color": "#0B1226", "theme_color": "#0B1226", "lang": "de",
            "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"}]})

    async def icon(self, request):
        groesse = int(request.match_info["groesse"])
        if groesse not in (180, 192, 512):
            raise web.HTTPNotFound()
        from PIL import Image
        bild = Image.open(ORDNER / "wappen.png").convert("RGBA")
        hg = Image.new("RGBA", (groesse, groesse), (11, 18, 38, 255))
        bild.thumbnail((int(groesse * 0.86), int(groesse * 0.86)))
        hg.alpha_composite(bild, ((groesse - bild.width) // 2, (groesse - bild.height) // 2))
        puffer = io.BytesIO()
        hg.convert("RGB").save(puffer, "PNG")
        return web.Response(body=puffer.getvalue(), content_type="image/png",
                            headers={"Cache-Control": "public, max-age=86400"})

    async def service_worker(self, request):
        js = """
self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', () => {});
self.addEventListener('push', e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) { d = { body: e.data ? e.data.text() : '' }; }
  e.waitUntil(self.registration.showNotification(d.title || 'Katalonia Hub', {
    body: d.body || '', icon: '/icon-192.png', badge: '/icon-192.png', tag: d.tag, data: { url: d.url || '/' }
  }));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  const url = (e.notification.data && e.notification.data.url) || '/';
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(l => {
    for (const c of l) { if ('focus' in c) { c.navigate(url); return c.focus(); } }
    return self.clients.openWindow(url);
  }));
});
"""
        return web.Response(text=js, content_type="application/javascript", headers={"Cache-Control": "no-cache"})

    # ---------- Login ----------
    async def login(self, request):
        status = secrets.token_urlsafe(16)
        self.oauth_status[status] = time.time()
        for s, t in list(self.oauth_status.items()):
            if time.time() - t > 600:
                del self.oauth_status[s]
        ziel = "https://discord.com/oauth2/authorize?" + urlencode({
            "client_id": os.getenv("DISCORD_CLIENT_ID") or self.bot.application_id,
            "response_type": "code", "scope": "identify", "prompt": "none",
            "redirect_uri": app_url() + "/callback", "state": status})
        raise web.HTTPFound(ziel)

    async def callback(self, request):
        code, status = request.query.get("code"), request.query.get("state")
        if not code or status not in self.oauth_status:
            raise web.HTTPFound("/?fehler=login")
        del self.oauth_status[status]
        geheim = os.getenv("DISCORD_CLIENT_SECRET")
        if not geheim:
            return web.Response(text="DISCORD_CLIENT_SECRET fehlt bei Render.", status=500)
        async with aiohttp.ClientSession() as s:
            async with s.post(f"{DISCORD_API}/oauth2/token", data={
                    "client_id": str(os.getenv("DISCORD_CLIENT_ID") or self.bot.application_id),
                    "client_secret": geheim, "grant_type": "authorization_code", "code": code,
                    "redirect_uri": app_url() + "/callback"}) as r:
                token = await r.json()
            if "access_token" not in token:
                print("[Hub] Login fehlgeschlagen:", token.get("error"), token.get("error_description"))
                raise web.HTTPFound("/?fehler=login")
            async with s.get(f"{DISCORD_API}/users/@me",
                             headers={"Authorization": f"Bearer {token['access_token']}"}) as r:
                ich = await r.json()
        uid = int(ich["id"])
        if not self.mitglied(uid):
            raise web.HTTPFound("/?fehler=kein-mitglied")
        antwort = web.HTTPFound("/")
        antwort.set_cookie(COOKIE, sitzung_bauen(uid), max_age=SITZUNG_TAGE * 86400,
                           httponly=True, secure=app_url().startswith("https"), samesite="Lax")
        raise antwort

    async def logout(self, request):
        antwort = web.HTTPFound("/")
        antwort.del_cookie(COOKIE)
        raise antwort

    # ---------- API ----------
    def termin_channels(self, guild):
        return [c for c in guild.text_channels
                if TERMIN_CHANNEL_WORT in c.name.lower() and c.permissions_for(guild.me).read_message_history]

    async def termine_laden(self, guild):
        if time.time() - self.cache[0] < 20 and self.cache[1] is not None:
            return self.cache[1]
        ab = datetime.now(timezone.utc) - timedelta(days=TERMIN_TAGE)
        termine = []
        for ch in self.termin_channels(guild):
            try:
                async for n in ch.history(limit=40, after=ab, oldest_first=False):
                    if n.author.id != self.bot.user.id or not n.embeds:
                        continue
                    titel = n.embeds[0].title or ""
                    if "Matchday" not in titel and "Internmatch" not in titel:
                        continue
                    termine.append(self.termin_daten(n, ch, guild))
            except discord.HTTPException as e:
                print(f"[Hub] #{ch.name} nicht lesbar: {e}")
        kommend = sorted((t for t in termine if not t["vorbei"]), key=lambda t: (t["datum"], t["erstellt"]))
        vorbei = sorted((t for t in termine if t["vorbei"]), key=lambda t: (t["datum"], t["erstellt"]), reverse=True)
        termine = kommend + vorbei
        self.cache = (time.time(), termine)
        return termine

    def termin_daten(self, n, ch, guild):
        teilnehmer = self.h["namen_auffrischen"](self.h["lies_teilnehmer"](n), guild)
        intern = "Internmatch" in (n.embeds[0].title or "")
        info = "Internmatch – wir splitten" if intern else (self.h["info_aus_nachricht"](n) or "Spieltag")
        info = "\n".join(z for z in info.splitlines() if not z.startswith("-# ")).strip() or "Spieltag"
        datum = termin_datum("" if intern else info, n.created_at)
        return {"id": f"{ch.id}-{n.id}", "team": team_von_channel(ch), "channel": ch.name,
                "art": "intern" if intern else "termin", "info": info,
                "datum": datum.isoformat(), "vorbei": datum < heute_berlin(),
                "erstellt": n.created_at.isoformat(), "link": n.jump_url,
                "teilnehmer": [{"id": str(t["id"]) if t["id"] else None, "name": t["name"] or "?", "pos": t["pos"]}
                               for t in teilnehmer],
                "absagen": [{"id": str(x["id"]), "name": x["name"]} for x in self.h["lies_absagen"](n)] if not intern else [],
                "startelf": self.startelf_daten(n) if not intern else None,
                "beginn": self.beginn(info, datum) if not intern else None}

    def startelf_daten(self, n):
        se = self.h["lies_startelf"](n)
        if not se:
            return None
        return {"formation": se[0], "plaetze": [{"slot": p["slot"], "pos": SLOT_ZU_POS.get(p["slot"], p["slot"]),
                                                 "id": str(p["id"]) if p["id"] else None, "name": p["name"]}
                                                for p in se[1]],
                "bild": f"/api/termine/{n.channel.id}-{n.id}/startelf.png?v={abs(hash(str(se))) % 10**8}"}

    @staticmethod
    def beginn(info, datum):
        from push_dienst import termin_uhrzeit
        uhr = termin_uhrzeit(info)
        if not uhr:
            return None
        from zoneinfo import ZoneInfo
        return datetime(datum.year, datum.month, datum.day, uhr[0], uhr[1], tzinfo=ZoneInfo("Europe/Berlin")).isoformat()

    async def api_ich(self, request):
        m = self.angemeldet(request)
        if not m:
            return web.json_response({"angemeldet": False})
        haupt, neben = positionen_von(m)
        return web.json_response({"angemeldet": True, "id": str(m.id), "name": m.display_name,
                                  "avatar": m.display_avatar.replace(size=128).url,
                                  "manager": ist_manager(m), "haupt": haupt, "neben": neben,
                                  "positionen": POSITIONEN,
                                  "formationen": {f: [sl for sl, _x, _y in slots] for f, slots in self.h["formationen"].items()}
                                  if self.h.get("formationen") else {}})

    async def api_termine(self, request):
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        return web.json_response({"termine": await self.termine_laden(m.guild)})

    async def nachricht_holen(self, m, termin_id):
        try:
            cid, mid = (int(x) for x in termin_id.split("-"))
        except ValueError:
            raise web.HTTPBadRequest(text="Termin unbekannt")
        ch = m.guild.get_channel(cid)
        if ch is None or ch not in self.termin_channels(m.guild):
            raise web.HTTPNotFound(text="Termin unbekannt")
        if not ch.permissions_for(m).view_channel:
            raise web.HTTPForbidden(text="Diesen Channel siehst du nicht")
        n = await ch.fetch_message(mid)
        if n.author.id != self.bot.user.id:
            raise web.HTTPBadRequest(text="Termin unbekannt")
        return n, ch

    def embed_bauer(self, n):
        return self.h["internmatch_embed_aus"] if "Internmatch" in (n.embeds[0].title or "") else self.h["termin_embed_aus"]

    async def api_eintragen(self, request):
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        daten = await request.json()
        pos = daten.get("pos")
        if pos not in POSITIONEN:
            raise web.HTTPBadRequest(text="Position unbekannt")
        n, ch = await self.nachricht_holen(m, request.match_info["tid"])
        if self.termin_daten(n, ch, m.guild)["vorbei"]:
            raise web.HTTPBadRequest(text="Der Termin ist schon vorbei")
        async with self.sperre(n.id):
            n = await ch.fetch_message(n.id)
            liste = [t for t in self.h["namen_auffrischen"](self.h["lies_teilnehmer"](n), m.guild)
                     if not self.h["ist_person"](t, m)]
            liste.append({"id": m.id, "name": m.display_name, "pos": pos})
            n = await n.edit(embed=self.embed_bauer(n)(n, liste))   # edit() gibt die neue Nachricht zurück
        self.cache = (0, None)
        return web.json_response({"ok": True, "termin": self.termin_daten(n, ch, m.guild)})

    async def api_austragen(self, request):
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        n, ch = await self.nachricht_holen(m, request.match_info["tid"])
        async with self.sperre(n.id):
            n = await ch.fetch_message(n.id)
            liste = self.h["namen_auffrischen"](self.h["lies_teilnehmer"](n), m.guild)
            rest = [t for t in liste if not self.h["ist_person"](t, m)]
            absagen = self.h["lies_absagen"](n)
            ohne_mich = [x for x in absagen if x["id"] != m.id]
            if len(rest) != len(liste) or len(ohne_mich) != len(absagen):
                n = await n.edit(embed=self.embed_bauer(n)(n, rest, ohne_mich))
        self.cache = (0, None)
        return web.json_response({"ok": True, "termin": self.termin_daten(n, ch, m.guild)})

    async def api_absagen(self, request):
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        n, ch = await self.nachricht_holen(m, request.match_info["tid"])
        if "Internmatch" in (n.embeds[0].title or ""):
            raise web.HTTPBadRequest(text="Beim Internmatch gibt es kein Absagen")
        if self.termin_daten(n, ch, m.guild)["vorbei"]:
            raise web.HTTPBadRequest(text="Der Termin ist schon vorbei")
        async with self.sperre(n.id):
            n = await ch.fetch_message(n.id)
            liste = [t for t in self.h["namen_auffrischen"](self.h["lies_teilnehmer"](n), m.guild)
                     if not self.h["ist_person"](t, m)]
            absagen = [x for x in self.h["lies_absagen"](n) if x["id"] != m.id]
            absagen.append({"id": m.id, "name": m.display_name})
            n = await n.edit(embed=self.h["termin_embed_aus"](n, liste, absagen))
        self.cache = (0, None)
        return web.json_response({"ok": True, "termin": self.termin_daten(n, ch, m.guild)})

    async def api_startelf(self, request):
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        if not ist_manager(m):
            raise web.HTTPForbidden(text="Nur Manager können die Aufstellung festlegen")
        daten = await request.json()
        n, ch = await self.nachricht_holen(m, request.match_info["tid"])
        if "Matchday" not in (n.embeds[0].title or ""):
            raise web.HTTPBadRequest(text="Aufstellung geht nur bei Spieltagen")
        async with self.sperre(n.id):
            n = await ch.fetch_message(n.id)
            liste = self.h["namen_auffrischen"](self.h["lies_teilnehmer"](n), m.guild)
            if daten.get("loeschen"):
                startelf = ("", [])
                embed = self.h["termin_embed_aus"](n, liste, None, startelf)
            else:
                formation = daten.get("formation")
                slots = self.h["formationen"].get(formation)
                if not slots:
                    raise web.HTTPBadRequest(text="Formation unbekannt")
                namen = {t["id"]: t["name"] for t in liste if t["id"]}
                ids = list(daten.get("plaetze") or [])[:len(slots)]
                ids += [None] * (len(slots) - len(ids))
                plaetze, vergeben = [], set()
                for (slot, _x, _y), uid in zip(slots, ids):
                    uid = int(uid) if uid else None
                    if uid and (uid not in namen or uid in vergeben):
                        uid = None
                    if uid:
                        vergeben.add(uid)
                    plaetze.append({"slot": slot, "id": uid, "name": namen.get(uid) if uid else None})
                embed = self.h["termin_embed_aus"](n, liste, None, (formation, plaetze))
            n = await n.edit(embed=embed)
        self.cache = (0, None)
        return web.json_response({"ok": True, "termin": self.termin_daten(n, ch, m.guild)})

    async def api_startelf_bild(self, request):
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        n, ch = await self.nachricht_holen(m, request.match_info["tid"])
        se = self.h["lies_startelf"](n)
        if not se or se[0] not in self.h["formationen"]:
            raise web.HTTPNotFound()
        schluessel = (n.id, str(se), ch.id)
        if self.bild_cache.get("k") != schluessel:
            spieler = [(slot, x, y, p["name"]) for (slot, x, y), p in zip(self.h["formationen"][se[0]], se[1])]
            team = "FC Katalonia 2" if team_von_channel(ch) == "2" else "FC Katalonia"
            puffer = await asyncio.to_thread(self.h["erstelle_bild"], se[0], spieler, team)
            self.bild_cache = {"k": schluessel, "daten": puffer.getvalue()}
        return web.Response(body=self.bild_cache["daten"], content_type="image/png",
                            headers={"Cache-Control": "private, max-age=86400"})

    async def api_suche(self, request):
        """Manager: Push an alle, die eine der Positionen spielen und sich noch nicht gemeldet haben."""
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        if not ist_manager(m):
            raise web.HTTPForbidden(text="Nur Manager können Spieler suchen")
        if self.push is None or not self.push.bereit.is_set():
            raise web.HTTPServiceUnavailable(text="Push startet gerade – gleich nochmal")
        positionen = [p for p in (await request.json()).get("positionen", []) if p in POS_ZU_ROLLEN]
        if not positionen:
            raise web.HTTPBadRequest(text="Bitte mindestens eine Position wählen")
        n, ch = await self.nachricht_holen(m, request.match_info["tid"])
        d = self.termin_daten(n, ch, m.guild)
        if d["vorbei"]:
            raise web.HTTPBadRequest(text="Der Termin ist schon vorbei")
        gemeldet = {int(x["id"]) for x in d["teilnehmer"] + d["absagen"] if x["id"]}
        kuerzel = {k for p in positionen for k in POS_ZU_ROLLEN[p]}
        schon = self.gesucht.setdefault(d["id"], set())
        ziele = set()
        for mitglied in m.guild.members:
            if mitglied.bot or mitglied.id in gemeldet or mitglied.id in schon:
                continue
            haupt, neben = positionen_von(mitglied)
            if not ({haupt} | set(neben)) & kuerzel or not ch.permissions_for(mitglied).view_channel:
                continue
            ziele.add(mitglied.id)
        team = "FC Katalonia 2" if d["team"] == "2" else "FC Katalonia"
        gesendet = await self.push.senden(ziele, "spieltage", f"🔎 {' / '.join(positionen)} gesucht – {team}",
                                          f"{d['info']}\nKannst du? Jetzt eintragen!") if ziele else 0
        schon.update(ziele)
        print(f"[Hub] Spieler suchen ({', '.join(positionen)}) von {m.display_name}: {len(ziele)} passend, {gesendet} Geräte")
        return web.json_response({"ok": True, "passend": len(ziele), "geraete": gesendet})

    async def api_termin_neu(self, request):
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        if not ist_manager(m):
            raise web.HTTPForbidden(text="Nur Manager können Termine anlegen")
        daten = await request.json()
        info = (daten.get("info") or "").strip()[:500]
        team = "2" if str(daten.get("team")) == "2" else "1"
        if not info:
            raise web.HTTPBadRequest(text="Bitte Datum, Uhrzeit und Art eintragen")
        ziele = [c for c in self.termin_channels(m.guild) if team_von_channel(c) == team
                 and c.permissions_for(m.guild.me).send_messages]
        if not ziele:
            raise web.HTTPBadRequest(text=f"Kein Spieltage-Channel für Team {team} gefunden")
        ch = ziele[0]
        n = await ch.send(content=self.h["rollen_ping"](), embed=self.h["termin_embed"](f"{info}\n-# angelegt von {m.display_name} über die App", []),
                          view=self.h["termin_view"]())
        self.cache = (0, None)
        return web.json_response({"ok": True, "termin": self.termin_daten(n, ch, m.guild)})

    async def api_termin_loeschen(self, request):
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        if not ist_manager(m):
            raise web.HTTPForbidden(text="Nur Manager können Termine löschen")
        n, ch = await self.nachricht_holen(m, request.match_info["tid"])
        await n.delete()
        print(f"[Hub] Termin {n.id} in #{ch.name} gelöscht von {m.display_name}")
        self.cache = (0, None)
        return web.json_response({"ok": True})

    # ---------- Kader ----------
    async def meine_psn(self, m):
        try:
            zuordnung = await self.push.psn_zu_uid(m.guild) if self.push else {}
        except discord.HTTPException:
            zuordnung = {}
        return {psn for psn, uid in zuordnung.items() if uid == m.id}

    async def api_kader(self, request):
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        karten = await self.kader.laden(m.guild)
        psns = await self.meine_psn(m)
        namen = {m.display_name.lower(), m.name.lower()}
        ich = next((k["id"] for k in karten if k.get("discord") == str(m.id)), None) or \
            next((k["id"] for k in karten if k["psn"].lower() in psns), None) or \
            next((k["id"] for k in karten if k["psn"].lower() in namen or k["name"].lower() in namen), None)
        return web.json_response({"karten": karten, "ich": ich})

    async def api_karte_bild(self, request):
        if not self.angemeldet(request):
            raise web.HTTPUnauthorized()
        try:
            tid = int(request.match_info["tid"])
        except ValueError:
            raise web.HTTPNotFound()
        daten = await self.kader.bild(tid)
        if daten is None:
            raise web.HTTPNotFound()
        return web.Response(body=daten, content_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=604800"})

    # ---------- Durchsagen ----------
    async def api_durchsagen(self, request):
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        from push_dienst import DURCHSAGE_WOERTER
        if time.time() - self.durchsagen_cache[0] < 30:
            daten = self.durchsagen_cache[1]
        else:
            daten = []
            for ch in m.guild.text_channels:
                if not any(w in ch.name.lower() for w in DURCHSAGE_WOERTER):
                    continue
                if not ch.permissions_for(m.guild.me).read_message_history:
                    continue
                async for n in ch.history(limit=10):
                    text = n.clean_content.strip()
                    if not text and n.embeds:
                        text = "\n".join(x for x in (n.embeds[0].title, n.embeds[0].description) if x)
                    if not text:
                        continue
                    daten.append({"channel_id": ch.id, "von": n.author.display_name, "text": text[:1500],
                                  "zeit": n.created_at.isoformat(), "link": n.jump_url})
            daten.sort(key=lambda d: d["zeit"], reverse=True)
            self.durchsagen_cache = (time.time(), daten)
        sichtbar = [d for d in daten if (c := m.guild.get_channel(d["channel_id"])) and c.permissions_for(m).view_channel]
        return web.json_response({"durchsagen": sichtbar[:5]})

    # ---------- Statistik ----------
    async def api_statistik(self, request):
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        import ea_statistik
        import wochenwertung as ww
        team = "FC Katalonia 2" if request.query.get("team") == "2" else "FC Katalonia"
        alle = [x for x in await self.kader.wertung.alle_spiele(m.guild) if x.get("team", "FC Katalonia") == team]
        details = ea_statistik.spielerwerte(alle)
        punkte = ww.spielerwerte(alle)
        psns = await self.meine_psn(m) | {m.display_name.lower(), m.name.lower()}
        ich_name = next((n for n in details if n.lower() in psns), None)

        def eintrag(name, wert):
            return {"name": name, "pos": punkte[name]["hauptpos"], "wert": wert, "ich": name == ich_name}

        mind = 5   # für Ø Punkte mindestens so viele Spiele
        liste = {
            "tore": sorted((eintrag(n, d["tore"]) for n, d in details.items() if d["tore"]), key=lambda e: -e["wert"])[:10],
            "vorlagen": sorted((eintrag(n, d["vorlagen"]) for n, d in details.items() if d["vorlagen"]), key=lambda e: -e["wert"])[:10],
            "schnitt": sorted((eintrag(n, round(p["schnitt"], 1)) for n, p in punkte.items() if p["spiele"] >= mind),
                              key=lambda e: -e["wert"])[:10],
        }
        ich = None
        if ich_name:
            d, p = details[ich_name], punkte[ich_name]
            ich = {"name": ich_name, "spiele": d["spiele"], "tore": d["tore"], "vorlagen": d["vorlagen"],
                   "schnitt": round(p["schnitt"], 1), "bilanz": [d["S"], d["U"], d["N"]]}
        spiele = sorted(alle, key=lambda x: -x["zeit"])[:8]
        return web.json_response({
            "team": team, "anzahl": len(alle), "ich": ich, "bestenliste": liste, "mind": mind,
            "spiele": [{"e": x["ergebnis"], "gegner": x.get("gegner", "?"), "stand": f"{x['tore']}:{x['gegentore']}",
                        "zeit": x["zeit"], "art": x.get("art", "")} for x in spiele]})

    # ---------- Push ----------
    def push_bereit(self):
        if self.push is None or not self.push.bereit.is_set():
            raise web.HTTPServiceUnavailable(text="Push startet gerade – gleich nochmal versuchen")

    @staticmethod
    def abo_pruefen(abo):
        if not isinstance(abo, dict) or not str(abo.get("endpoint", "")).startswith("https://") \
                or not isinstance(abo.get("keys"), dict) or not abo["keys"].get("p256dh") or not abo["keys"].get("auth"):
            raise web.HTTPBadRequest(text="Push-Anmeldung ungültig")
        return {"endpoint": abo["endpoint"][:1000],
                "keys": {"p256dh": str(abo["keys"]["p256dh"])[:200], "auth": str(abo["keys"]["auth"])[:100]}}

    async def api_push(self, request):
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        self.push_bereit()
        return web.json_response({"schluessel": self.push.oeffentlich, "arten": self.push.arten_von(m.id),
                                  "geraete": len(self.push.geraete_von(m.id))})

    async def api_push_abo(self, request):
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        self.push_bereit()
        await self.push.abo_setzen(m.id, self.abo_pruefen((await request.json()).get("abo")))
        return web.json_response({"ok": True, "arten": self.push.arten_von(m.id)})

    async def api_push_abmelden(self, request):
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        self.push_bereit()
        await self.push.abo_entfernen(self.abo_pruefen((await request.json()).get("abo")))
        return web.json_response({"ok": True})

    async def api_push_arten(self, request):
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        self.push_bereit()
        arten = await self.push.arten_setzen(m.id, (await request.json()).get("arten") or {})
        return web.json_response({"ok": True, "arten": arten})

    async def api_push_test(self, request):
        m = self.angemeldet(request)
        if not m:
            raise web.HTTPUnauthorized()
        self.push_bereit()
        n = await self.push.senden({m.id}, "test", "✅ Push funktioniert", f"Hallo {m.display_name}, so sehen Nachrichten von Katalonia Hub aus.")
        return web.json_response({"ok": n > 0, "geraete": n})

    # ---------- Start ----------
    def router(self):
        @web.middleware
        async def fehler_zeigen(request, handler):
            try:
                return await handler(request)
            except web.HTTPException:
                raise
            except discord.HTTPException as e:
                import traceback
                traceback.print_exc()
                print(f"[Hub] Discord-Fehler bei {request.method} {request.path}: {e.status} {e.text}")
                return web.Response(status=502, text=f"Discord hat abgelehnt ({e.status}): {e.text}"[:300])
            except Exception as e:
                import traceback
                traceback.print_exc()
                print(f"[Hub] Fehler bei {request.method} {request.path}: {type(e).__name__}: {e}")
                return web.Response(status=500, text=f"Fehler: {type(e).__name__}: {e}"[:300])

        app = web.Application(middlewares=[fehler_zeigen])
        app.add_routes([
            web.get("/", self.startseite),
            web.get("/manifest.json", self.manifest),
            web.get("/icon-{groesse}.png", self.icon),
            web.get("/sw.js", self.service_worker),
            web.get("/login", self.login),
            web.get("/callback", self.callback),
            web.get("/logout", self.logout),
            web.get("/api/ich", self.api_ich),
            web.get("/api/termine", self.api_termine),
            web.post("/api/termine", self.api_termin_neu),
            web.post("/api/termine/{tid}/eintragen", self.api_eintragen),
            web.post("/api/termine/{tid}/austragen", self.api_austragen),
            web.post("/api/termine/{tid}/absagen", self.api_absagen),
            web.post("/api/termine/{tid}/startelf", self.api_startelf),
            web.get("/api/termine/{tid}/startelf.png", self.api_startelf_bild),
            web.post("/api/termine/{tid}/suche", self.api_suche),
            web.post("/api/termine/{tid}/loeschen", self.api_termin_loeschen),
            web.get("/api/kader", self.api_kader),
            web.get("/api/statistik", self.api_statistik),
            web.get("/api/durchsagen", self.api_durchsagen),
            web.get("/api/karte/{tid}.jpg", self.api_karte_bild),
            web.get("/api/push", self.api_push),
            web.post("/api/push/abo", self.api_push_abo),
            web.post("/api/push/abmelden", self.api_push_abmelden),
            web.post("/api/push/arten", self.api_push_arten),
            web.post("/api/push/test", self.api_push_test),
        ])
        return app


def richte_webapp_ein(bot, hilfen):
    port = os.getenv("PORT")
    if not port:
        print("[Hub] Kein PORT gesetzt – Web-App startet nicht (Background Worker).")
        return
    hub = HubApp(bot, hilfen)
    from push_dienst import PushDienst, richte_push_ein
    hub.push = PushDienst(bot, app_url)
    richte_push_ein(bot, hub, hub.push, termin_datum, heute_berlin)

    async def starten():
        runner = web.AppRunner(hub.router())
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(port)).start()
        print(f"[Hub] Web-App läuft auf Port {port} – {app_url()}")

    alt_setup = bot.setup_hook

    async def setup_hook():
        await alt_setup()
        await starten()   # Port sofort öffnen, noch bevor Discord verbunden ist

    bot.setup_hook = setup_hook
