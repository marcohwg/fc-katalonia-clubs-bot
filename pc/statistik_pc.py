"""FC Katalonia (1 und 2) – Spielstatistiken von EA holen und in Discord posten.

Läuft auf dem eigenen Windows-PC (EA blockt Server wie Render, den PC-Anschluss nicht).
Die Windows-Aufgabenplanung startet das Skript stündlich, um 23:30 und bei der Anmeldung.

Bei jedem Lauf:
  1. Neue Spiele bei EA holen (Liga, Playoffs, Freundschaft) und lokal merken.
  2. Rohdaten jedes neuen Spiels in den versteckten Channel #statistik-daten posten
     (daraus rechnet der Bot auf Render /statistik).
  3. Ab 23:30 (oder nachgeholt, falls der PC da aus war): Spielberichte + Tagesupdate
     in den Statistik-Channel posten.

Test sofort:  python statistik_pc.py --jetzt
Nur Bilder ansehen (postet nichts):  python statistik_pc.py --vorschau
Nur ein Team:  ... --team 2      Nochmal posten:  python statistik_pc.py --nochmal --team 2
Bilder brauchen Pillow (installiert einrichten.cmd); ohne Pillow gibt es Text-Kästen.
"""

import json
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta
from pathlib import Path

ORDNER = Path(__file__).resolve().parent
sys.path[:0] = [str(ORDNER), str(ORDNER.parent)]  # Bild-Dateien liegen daneben oder im Repo darüber
try:
    from bericht_bild import spielbericht_bild, tagesupdate_bild   # braucht Pillow
    BILDER = True
except Exception as _fehler:  # ohne Pillow: Text-Kästen wie bisher
    BILDER = False
    _BILD_FEHLER = repr(_fehler)
CONFIG_DATEI = ORDNER / "config.json"
ZUSTAND_DATEI = ORDNER / "zustand.json"
LOG_DATEI = ORDNER / "statistik.log"

# Jedes Team: eigener EA-Club, eigene Webhooks (Schlüssel in config.json), eigener Zustand
TEAMS = {
    "1": {"name": "FC Katalonia", "club_id": "16175", "zustand": "zustand.json", "schluessel": ""},
    "2": {"name": "FC Katalonia 2", "club_id": "1511525", "zustand": "zustand_2.json", "schluessel": "team2_"},
}
TEAM = TEAMS["1"]
CLUB_ID = TEAM["club_id"]
NAME = "FC Katalonia Statistik"
PLATTFORM = "common-gen5"    # PS5
UPDATE_UHRZEIT = (23, 30)

SPIELARTEN = {
    "leagueMatch": ("Liga", "🏟️"),
    "playoffMatch": ("Playoffs", "🏆"),
    "friendlyMatch": ("Freundschaft", "🤝"),
}
POSITIONEN = {"goalkeeper": "TW", "defender": "ABW", "midfielder": "MF", "forward": "ST"}
EA_URL = "https://proclubs.ea.com/api/fc/clubs/matches"
GRUEN, ROT, GRAU, GOLD, BLAU = 0x2ECC71, 0xE74C3C, 0x95A5A6, 0xF1C40F, 0x3498DB


def waehle_team(nr):
    """Stellt alles auf ein Team um (Club-ID, Zustandsdatei, Name beim Posten)."""
    global TEAM, CLUB_ID, ZUSTAND_DATEI, NAME
    TEAM = TEAMS[nr]
    CLUB_ID = TEAM["club_id"]
    ZUSTAND_DATEI = ORDNER / TEAM["zustand"]
    NAME = f"{TEAM['name']} Statistik"


def webhook(config, art):
    """art = 'statistik' oder 'daten'. None, wenn für das aktuelle Team nicht eingerichtet."""
    url = (config or {}).get(f"{TEAM['schluessel']}webhook_{art}", "")
    return url if url.startswith("https://") else None


def log(text):
    zeile = f"[{datetime.now():%d.%m.%Y %H:%M:%S}] [{TEAM['name']}] {text}"
    print(zeile)
    try:
        # Log klein halten: nur die letzten ~500 Zeilen behalten
        alt = LOG_DATEI.read_text(encoding="utf-8").splitlines()[-500:] if LOG_DATEI.exists() else []
        LOG_DATEI.write_text("\n".join(alt + [zeile]) + "\n", encoding="utf-8")
    except OSError:
        pass


# ==========================================
#  EA
# ==========================================

def hole_spiele(spielart):
    url = EA_URL + "?" + urllib.parse.urlencode(
        {"matchType": spielart, "platform": PLATTFORM, "clubIds": CLUB_ID})
    anfrage = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) FC-Katalonia-Statistik",
        "Accept": "application/json",
        "Referer": "https://www.ea.com/",
    })
    with urllib.request.urlopen(anfrage, timeout=30) as antwort:
        daten = json.loads(antwort.read().decode("utf-8"))
    return daten if isinstance(daten, list) else []


def zahl(wert, typ=int):
    try:
        return typ(wert)
    except (TypeError, ValueError):
        return typ(0)


def vereinfache(match, spielart):
    """EA-Rohdaten -> kompaktes Format, das wir speichern und posten."""
    clubs = match.get("clubs", {})
    wir = clubs.get(CLUB_ID, {})
    gegner_id = next((c for c in clubs if c != CLUB_ID), None)
    gegner = clubs.get(gegner_id, {}) if gegner_id else {}
    tore, gegentore = zahl(wir.get("goals")), zahl(gegner.get("goals"))
    ergebnis = "S" if tore > gegentore else "N" if tore < gegentore else "U"

    spieler = []
    for p in (match.get("players", {}).get(CLUB_ID) or {}).values():
        spieler.append({
            "name": p.get("playername", "?"),
            "pos": POSITIONEN.get(p.get("pos", ""), p.get("pos", "?")),
            "tore": zahl(p.get("goals")),
            "vorlagen": zahl(p.get("assists")),
            "note": round(zahl(p.get("rating"), float), 2),
            "mom": zahl(p.get("mom")) == 1,
            "schuesse": zahl(p.get("shots")),
            "paesse_versucht": zahl(p.get("passattempts")),
            "paesse_angekommen": zahl(p.get("passesmade")),
            "zk_versucht": zahl(p.get("tackleattempts")),
            "zk_gewonnen": zahl(p.get("tacklesmade")),
            "paraden": zahl(p.get("saves")),
            "rot": zahl(p.get("redcards")),
        })
    spieler.sort(key=lambda s: (s["note"], s["tore"]), reverse=True)
    return {
        "matchId": str(match.get("matchId")),
        "team": TEAM["name"],
        "zeit": zahl(match.get("timestamp")),
        "art": spielart,
        "gegner": gegner.get("details", {}).get("name", "Unbekannt"),
        "tore": tore,
        "gegentore": gegentore,
        "ergebnis": ergebnis,
        "spieler": spieler,
    }


# ==========================================
#  DISCORD (WEBHOOKS)
# ==========================================

def webhook_senden(url, nutzlast, datei=None):
    """Postet per Webhook. datei = (dateiname, bytes). Wartet bei Rate-Limit."""
    dateityp = "image/png" if datei and datei[0].endswith(".png") else "application/json"
    for _ in range(5):
        if datei:
            grenze = uuid.uuid4().hex
            teile = [
                f"--{grenze}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\n"
                f"Content-Type: application/json\r\n\r\n".encode() + json.dumps(nutzlast).encode() + b"\r\n",
                f"--{grenze}\r\nContent-Disposition: form-data; name=\"files[0]\"; filename=\"{datei[0]}\"\r\n"
                f"Content-Type: {dateityp}\r\n\r\n".encode() + datei[1] + b"\r\n",
                f"--{grenze}--\r\n".encode(),
            ]
            body, typ = b"".join(teile), f"multipart/form-data; boundary={grenze}"
        else:
            body, typ = json.dumps(nutzlast).encode(), "application/json"
        anfrage = urllib.request.Request(url + "?wait=true", data=body, method="POST", headers={
            "Content-Type": typ, "User-Agent": "FC-Katalonia-Statistik (PC-Skript, 1.0)"})
        try:
            with urllib.request.urlopen(anfrage, timeout=30):
                time.sleep(1.2)  # Discord erlaubt nur wenige Webhook-Posts pro Sekunde
                return
        except urllib.error.HTTPError as fehler:
            if fehler.code == 429:
                warten = json.loads(fehler.read() or b"{}").get("retry_after", 2)
                time.sleep(float(warten) + 0.5)
                continue
            raise RuntimeError(f"Discord antwortet {fehler.code}: {fehler.read()[:300]!r}")
    raise RuntimeError("Discord Rate-Limit, zu viele Versuche")


def esc(text):
    for zeichen in "\\*_~`|>":
        text = text.replace(zeichen, "\\" + zeichen)
    return text


def spielbericht(m):
    titel = {"S": "✅ Sieg", "N": "❌ Niederlage", "U": "➖ Unentschieden"}[m["ergebnis"]]
    farbe = {"S": GRUEN, "N": ROT, "U": GRAU}[m["ergebnis"]]
    anzeige, emoji = SPIELARTEN.get(m["art"], (m["art"], "⚽"))
    zeilen = [f"{'👑 ' if s['mom'] else ''}**{esc(s['name'])}** ({s['pos']}) — "
              f"{s['tore']} ⚽ · {s['vorlagen']} 🅰️ · Note {s['note']:.1f}" for s in m["spieler"]]
    return {
        "title": f"{titel} {m['tore']}:{m['gegentore']} gegen {m['gegner']}",
        "color": farbe,
        "description": f"{emoji} **{anzeige}** · <t:{m['zeit']}:f>",
        "fields": [{"name": "Spieler", "value": ("\n".join(zeilen) or "*Keine Daten*")[:1024]}],
    }


def tagesupdate(spiele):
    s = sum(m["ergebnis"] == "S" for m in spiele)
    u = sum(m["ergebnis"] == "U" for m in spiele)
    n = sum(m["ergebnis"] == "N" for m in spiele)
    tore = sum(m["tore"] for m in spiele)
    gegentore = sum(m["gegentore"] for m in spiele)

    werte = {}
    for m in spiele:
        for p in m["spieler"]:
            w = werte.setdefault(p["name"], {"spiele": 0, "tore": 0, "vorlagen": 0, "noten": 0.0})
            w["spiele"] += 1
            w["tore"] += p["tore"]
            w["vorlagen"] += p["vorlagen"]
            w["noten"] += p["note"]

    felder = [{"name": "📋 Bilanz", "inline": False,
               "value": f"**{len(spiele)} {'Spiel' if len(spiele) == 1 else 'Spiele'}**: "
                        f"{s} S · {u} U · {n} N\nTore: **{tore}:{gegentore}**"}]

    ergebnisse = []
    for m in spiele:
        zeichen = {"S": "✅", "N": "❌", "U": "➖"}[m["ergebnis"]]
        ergebnisse.append(f"{zeichen} {m['tore']}:{m['gegentore']} gegen {esc(m['gegner'])} "
                          f"({SPIELARTEN.get(m['art'], (m['art'],))[0]})")
    felder.append({"name": "⚽ Ergebnisse", "inline": False, "value": "\n".join(ergebnisse)[:1024]})

    if werte:
        # Bester Spieler: höchste Durchschnittsnote, bei mehreren Spielen mind. die Hälfte gespielt
        min_spiele = max(1, len(spiele) // 2)
        kandidaten = [(n, w) for n, w in werte.items() if w["spiele"] >= min_spiele] or list(werte.items())
        name, w = max(kandidaten, key=lambda e: e[1]["noten"] / e[1]["spiele"])
        felder.append({"name": "⭐ Bester Spieler", "inline": True,
                       "value": f"**{esc(name)}**\nØ Note {w['noten'] / w['spiele']:.2f} ({w['spiele']} Sp.)"})
        name, w = max(werte.items(), key=lambda e: (e[1]["tore"], e[1]["vorlagen"]))
        if w["tore"] > 0:
            felder.append({"name": "🥇 Torjäger", "inline": True,
                           "value": f"**{esc(name)}**\n{w['tore']} {'Tor' if w['tore'] == 1 else 'Tore'}"})
        name, w = max(werte.items(), key=lambda e: (e[1]["vorlagen"], e[1]["tore"]))
        if w["vorlagen"] > 0:
            felder.append({"name": "🅰️ Vorlagenkönig", "inline": True,
                           "value": f"**{esc(name)}**\n{w['vorlagen']} "
                                    f"{'Vorlage' if w['vorlagen'] == 1 else 'Vorlagen'}"})

    return {"title": f"📅 {TEAM['name']} – Tagesupdate {datetime.now():%d.%m.%Y}", "color": GOLD, "fields": felder,
            "footer": {"text": "Alle Werte: /statistik"}}


def poste_spielbericht(url, m):
    if BILDER:
        try:
            png = spielbericht_bild(m).getvalue()
            webhook_senden(url, {"username": NAME}, datei=(f"spielbericht_{m['matchId']}.png", png))
            return
        except Exception as fehler:
            log(f"Bild fehlgeschlagen, poste Text: {fehler!r}")
    webhook_senden(url, {"embeds": [spielbericht(m)], "username": NAME})


def poste_tagesupdate(url, spiele):
    if BILDER:
        try:
            png = tagesupdate_bild(spiele).getvalue()
            webhook_senden(url, {"username": NAME}, datei=(f"tagesupdate_{datetime.now():%Y-%m-%d}.png", png))
            return
        except Exception as fehler:
            log(f"Bild fehlgeschlagen, poste Text: {fehler!r}")
    webhook_senden(url, {"embeds": [tagesupdate(spiele)], "username": NAME})


def vorschau():
    """Holt die aktuellen Spiele von EA und speichert Bilder im Ordner - ohne zu posten."""
    if not BILDER:
        log(f"Bilder gehen nicht (Pillow fehlt?): {_BILD_FEHLER}")
        return 1
    spiele = []
    for spielart in SPIELARTEN:
        try:
            spiele += [vereinfache(m, spielart) for m in hole_spiele(spielart)]
        except Exception as fehler:
            log(f"EA nicht erreichbar ({spielart}): {fehler!r}")
    if not spiele:
        log("Keine Spiele bekommen")
        return 1
    spiele.sort(key=lambda m: m["zeit"])
    endung = "" if TEAM is TEAMS["1"] else "_" + next(k for k, t in TEAMS.items() if t is TEAM)
    (ORDNER / f"vorschau_spielbericht{endung}.png").write_bytes(spielbericht_bild(spiele[-1]).getvalue())
    (ORDNER / f"vorschau_tagesupdate{endung}.png").write_bytes(tagesupdate_bild(spiele).getvalue())
    log(f"Vorschau gespeichert ({len(spiele)} Spiele): vorschau_spielbericht{endung}.png, "
        f"vorschau_tagesupdate{endung}.png")
    return 0


def nochmal_posten():
    """Postet die Spiele, die EA gerade liefert, nochmal als Bilder.
    Ändert nichts an zustand.json und nichts in #statistik-daten (keine Doppelzählung)."""
    url = webhook(lade_json(CONFIG_DATEI, None), "statistik")
    if not url:
        log("FEHLER: Webhook für dieses Team fehlt in config.json")
        return 1
    spiele = []
    for spielart in SPIELARTEN:
        try:
            spiele += [vereinfache(m, spielart) for m in hole_spiele(spielart)]
        except Exception as fehler:
            log(f"EA nicht erreichbar ({spielart}): {fehler!r}")
    if not spiele:
        log("Keine Spiele bekommen")
        return 1
    spiele.sort(key=lambda m: m["zeit"])
    for m in spiele:
        poste_spielbericht(url, m)
    poste_tagesupdate(url, spiele)
    log(f"{len(spiele)} Spiele nochmal gepostet (nur Statistik-Channel)")
    return 0


# ==========================================
#  ABLAUF
# ==========================================

def lade_json(pfad, standard):
    try:
        return json.loads(pfad.read_text(encoding="utf-8-sig"))  # utf-8-sig: PowerShell schreibt ein BOM
    except FileNotFoundError:
        return standard


def speichere_zustand(zustand):
    tmp = ZUSTAND_DATEI.with_suffix(".tmp")
    tmp.write_text(json.dumps(zustand, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(ZUSTAND_DATEI)


def letzter_faelliger_zeitpunkt(jetzt):
    heute = jetzt.replace(hour=UPDATE_UHRZEIT[0], minute=UPDATE_UHRZEIT[1], second=0, microsecond=0)
    return heute if jetzt >= heute else heute - timedelta(days=1)


def lauf(sofort_update=False):
    config = lade_json(CONFIG_DATEI, None)
    url_statistik, url_daten = webhook(config, "statistik"), webhook(config, "daten")
    if not url_statistik or not url_daten:
        log("FEHLER: Webhooks für dieses Team fehlen in config.json – einrichten.cmd starten.")
        return 1

    jetzt = datetime.now()
    neu_angelegt = not ZUSTAND_DATEI.exists()
    zustand = lade_json(ZUSTAND_DATEI, {
        "bekannt": [], "daten_offen": [], "bericht_offen": [],
        "letztes_update": jetzt.isoformat(timespec="seconds"),
    })
    if neu_angelegt:
        speichere_zustand(zustand)

    # 1. Neue Spiele holen
    bekannt = set(zustand["bekannt"])
    neue = []
    for spielart in SPIELARTEN:
        try:
            for match in hole_spiele(spielart):
                mid = str(match.get("matchId"))
                if mid not in bekannt:
                    bekannt.add(mid)
                    neue.append(vereinfache(match, spielart))
        except Exception as fehler:
            log(f"EA nicht erreichbar ({spielart}): {fehler!r}")
    neue.sort(key=lambda m: m["zeit"])
    if neue:
        zustand["bekannt"] = sorted(bekannt)
        zustand["daten_offen"] += neue
        zustand["bericht_offen"] += neue
        speichere_zustand(zustand)
        log(f"{len(neue)} neue Spiele von EA")

    # 2. Rohdaten in #statistik-daten (für /statistik auf Render)
    while zustand["daten_offen"]:
        m = zustand["daten_offen"][0]
        try:
            webhook_senden(url_daten,
                           {"content": f"Match-ID {m['matchId']}", "username": "Statistik-Daten"},
                           datei=(f"match_{m['matchId']}.json", json.dumps(m, ensure_ascii=False).encode()))
        except Exception as fehler:
            log(f"Daten-Webhook fehlgeschlagen, nächster Versuch beim nächsten Lauf: {fehler!r}")
            break
        zustand["daten_offen"].pop(0)
        speichere_zustand(zustand)

    # 3. Tagesupdate um 23:30 (oder nachholen)
    faellig = datetime.fromisoformat(zustand["letztes_update"]) < letzter_faelliger_zeitpunkt(jetzt)
    if sofort_update or faellig:
        offen = sorted(zustand["bericht_offen"], key=lambda m: m["zeit"])
        if offen:
            try:
                for m in offen:
                    poste_spielbericht(url_statistik, m)
                    zustand["bericht_offen"] = [x for x in zustand["bericht_offen"]
                                                if x["matchId"] != m["matchId"]]
                    speichere_zustand(zustand)
                poste_tagesupdate(url_statistik, offen)
                log(f"Tagesupdate mit {len(offen)} Spielen gepostet")
            except Exception as fehler:
                log(f"Posten fehlgeschlagen, wird beim nächsten Lauf nachgeholt: {fehler!r}")
                return 1
        else:
            log("Keine neuen Spiele seit dem letzten Update – nichts zu posten")
        zustand["letztes_update"] = jetzt.isoformat(timespec="seconds")
        speichere_zustand(zustand)
    return 0


def main(argumente):
    """Läuft für jedes Team, das in config.json eingerichtet ist (oder nur --team N)."""
    config = lade_json(CONFIG_DATEI, None)
    if not config:
        log("FEHLER: config.json fehlt – einrichten.cmd starten.")
        return 1
    if "--team" in argumente:
        i = argumente.index("--team")
        nummern = [argumente[i + 1]] if i + 1 < len(argumente) and argumente[i + 1] in TEAMS else []
        if not nummern:
            log(f"FEHLER: --team braucht eine dieser Nummern: {', '.join(TEAMS)}")
            return 1
    elif "--nochmal" in argumente:
        log("FEHLER: --nochmal nur mit --team N (sonst würde alles doppelt gepostet)")
        return 1
    else:
        nummern = list(TEAMS)

    ergebnis = 0
    for nr in nummern:
        waehle_team(nr)
        if not (webhook(config, "statistik") and webhook(config, "daten")):
            if nr != "1":
                continue  # Team noch nicht eingerichtet – still überspringen
        try:
            if "--nochmal" in argumente:
                code = nochmal_posten()
            elif "--vorschau" in argumente:
                code = vorschau()
            else:
                code = lauf(sofort_update="--jetzt" in argumente)
        except Exception:
            log("Unerwarteter Fehler:\n" + traceback.format_exc())
            code = 1
        ergebnis = max(ergebnis, code)
    return ergebnis


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
