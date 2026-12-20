"""Wochenwertung: Team of the Week (TOTW) und Einsatz-Ranking mit Leveln.

Daten: die Spiele beider Teams aus #statistik-daten und #statistik-daten-2 (vom PC-Skript).
Woche: Sonntag 20:00 bis Sonntag 20:00 (Berlin). Gezählt werden alle Spielarten.

Ablauf: Sonntag 20:15 kommt eine Vorschau in #verwaltung (nur für Manager) mit den Knöpfen
"Veröffentlichen", "Neu berechnen", "Verwerfen". Erst "Veröffentlichen" postet in #totw bzw.
#einsatz-ranking. Zum Testen jederzeit: !wochenwertung (laufende Woche) / !wochenwertung vorwoche

TOTW-Bewertung: eigene "Katalonia-Punkte" statt EA-Note (siehe punkte()). Gewertet wird der
Schnitt pro Spiel, mindestens 7 Spiele in der Woche. Aufstellung 3-5-2 nach EA-Position.
"""

import io
import re
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import discord
from discord.ext import commands, tasks
from PIL import Image, ImageDraw, ImageFilter

import aufstellung_bild as ab
import bericht_bild as bb
from anmeldung import manager_channel
from bot_hilfen import ist_manager
from ea_statistik import TEAMS, SpielSpeicher

BERLIN = ZoneInfo("Europe/Berlin")
TOTW_CHANNEL = "totw"
RANKING_CHANNEL = "einsatz-ranking"
VORSCHAU_UM = time(20, 15, tzinfo=BERLIN)
MIN_SPIELE = 7

# Katalonia-Punkte: Tor je nach Position, Rest für alle gleich
TOR_PUNKTE = {"TW": 8, "ABW": 5, "MF": 3, "ST": 2}
PARADEN_JE = 2              # TW: 1 Punkt je 2 Paraden
ZWEIKAEMPFE_JE = {"ABW": 2}
PASSQUOTE_AB = {"TW": 0.80, "ABW": 0.80, "MF": 0.75, "ST": 0.75}   # +1 ab dieser Quote (mind. 15 Pässe)  # ABW: 1 Punkt je 2 gewonnene Zweikämpfe, alle anderen je 3
WEISSE_WESTE = {"TW": 4, "ABW": 4, "MF": 1, "ST": 0}

# 3-5-2: Plätze im Bild (x, y wie bei !aufstellung: x 0 = links, y 0 = vorne)
PLAETZE = {
    "TW": [(0.50, 0.925)],
    "ABW": [(0.22, 0.755), (0.50, 0.755), (0.78, 0.755)],
    "MF": [(0.31, 0.585), (0.69, 0.585), (0.50, 0.42), (0.11, 0.49), (0.89, 0.49)],
    "ST": [(0.35, 0.20), (0.65, 0.20)],
}

LEVEL = [(0, "Neuling"), (5, "Kaderspieler"), (15, "Stammspieler"), (30, "Leistungsträger"),
         (50, "Führungsspieler"), (80, "Kapitän"), (120, "Vereinsikone"), (200, "Legende")]


# ==========================================
#  BERECHNUNG
# ==========================================

AUFSCHLUESSELUNG = ["Gespielt", "Sieg/Unentschieden", "Tore", "Vorlagen", "Weiße Weste", "Paraden",
                    "Gegentore", "Zweikämpfe", "Passquote", "Rote Karten"]


def punkte_aufgeschluesselt(p, spiel):
    """Katalonia-Punkte eines Spielers in einem Spiel, nach Kategorie."""
    pos = p.get("pos", "MF")
    versucht, angekommen = p.get("paesse_versucht", 0), p.get("paesse_angekommen", 0)
    return {
        "Gespielt": 1,
        "Sieg/Unentschieden": {"S": 2, "U": 1}.get(spiel["ergebnis"], 0),
        "Tore": p.get("tore", 0) * TOR_PUNKTE.get(pos, 4),
        "Vorlagen": p.get("vorlagen", 0) * 3,
        "Weiße Weste": WEISSE_WESTE.get(pos, 0) if spiel["gegentore"] == 0 else 0,
        "Paraden": p.get("paraden", 0) // PARADEN_JE if pos == "TW" else 0,
        "Gegentore": -(spiel["gegentore"] // 2) if pos in ("TW", "ABW") else 0,
        "Zweikämpfe": p.get("zk_gewonnen", 0) // ZWEIKAEMPFE_JE.get(pos, 3),
        "Passquote": 1 if versucht >= 15 and angekommen / versucht >= PASSQUOTE_AB.get(pos, 0.75) else 0,
        "Rote Karten": -3 * p.get("rot", 0),
    }


def punkte(p, spiel):
    """Katalonia-Punkte eines Spielers in einem Spiel."""
    return sum(punkte_aufgeschluesselt(p, spiel).values())


def wochen_grenzen(jetzt=None, vorwoche=False):
    """(start, ende) der Woche Sonntag 20:00 -> Sonntag 20:00, die 'jetzt' betrifft.
    Bis eine Stunde nach Wochenende zählt noch die gerade beendete Woche."""
    jetzt = (jetzt or datetime.now(BERLIN)).astimezone(BERLIN)
    bezug = jetzt - timedelta(hours=1)
    ende = bezug.replace(hour=20, minute=0, second=0, microsecond=0)
    ende += timedelta(days=(6 - ende.weekday()) % 7)               # nächster Sonntag (oder heute)
    if ende < bezug:
        ende += timedelta(days=7)
    if vorwoche:
        ende -= timedelta(days=7)
    return ende - timedelta(days=7), ende


def spiele_der_woche(alle, start, ende):
    return [m for m in alle if start.timestamp() <= m["zeit"] < ende.timestamp()]


def spielerwerte(spiele):
    """Pro PSN-Name: Spiele, Punkte, Positionen, Spiele je Team."""
    werte = {}
    for m in spiele:
        for p in m["spieler"]:
            w = werte.setdefault(p["name"], {"spiele": 0, "punkte": 0, "pos": {}, "teams": {}, "tore": 0,
                                             "vorlagen": 0})
            w["spiele"] += 1
            w["punkte"] += punkte(p, m)
            w["tore"] += p.get("tore", 0)
            w["vorlagen"] += p.get("vorlagen", 0)
            w["pos"][p.get("pos", "MF")] = w["pos"].get(p.get("pos", "MF"), 0) + 1
            team = m.get("team", "FC Katalonia")
            w["teams"][team] = w["teams"].get(team, 0) + 1
    for w in werte.values():
        w["schnitt"] = w["punkte"] / w["spiele"]
        w["hauptpos"] = max(w["pos"], key=lambda k: (w["pos"][k], k == "TW"))
    return werte


def totw_auswahl(werte):
    """11 Spieler (1-3-5-2). Erst wer genug Spiele hat, Lücken mit den Besten darunter füllen."""
    def rang(e):
        w = e[1]
        if w["spiele"] >= MIN_SPIELE:
            return (1, w["schnitt"], w["punkte"], w["spiele"])
        return (0, w["spiele"], w["schnitt"], w["punkte"])   # Auffüller: wer am nächsten an MIN_SPIELE ist
    vergeben, elf = set(), {}
    for pos, plaetze in PLAETZE.items():
        kandidaten = sorted(((n, w) for n, w in werte.items() if w["hauptpos"] == pos), key=rang, reverse=True)
        elf[pos] = [(n, w) for n, w in kandidaten[:len(plaetze)]]
        vergeben.update(n for n, _ in elf[pos])
    # Leere Plätze (z. B. kein Torwart diese Woche) mit Spielern füllen, die dort auch gespielt haben
    for pos, plaetze in PLAETZE.items():
        while len(elf[pos]) < len(plaetze):
            rest = sorted(((n, w) for n, w in werte.items() if n not in vergeben and w["pos"].get(pos)),
                          key=rang, reverse=True)
            if not rest:
                break
            elf[pos].append(rest[0])
            vergeben.add(rest[0][0])
    return elf


def spieler_der_woche(werte):
    genug = [(n, w) for n, w in werte.items() if w["spiele"] >= MIN_SPIELE] or list(werte.items())
    if not genug:
        return None
    return max(genug, key=lambda e: (e[1]["schnitt"], e[1]["punkte"]))


def level_fuer(spiele):
    nr, titel = 1, LEVEL[0][1]
    for i, (ab_spielen, name) in enumerate(LEVEL, 1):
        if spiele >= ab_spielen:
            nr, titel = i, name
    return nr, titel


def naechstes_level(spiele):
    for ab_spielen, name in LEVEL:
        if spiele < ab_spielen:
            return ab_spielen, name
    return None


# ==========================================
#  TOTW-BILD (Look wie !aufstellung)
# ==========================================

def totw_bild(elf, sdw_name, start, ende):
    S = ab.S
    bild = ab.hintergrund()
    ab.rahmen(bild)
    ab.spielfeld(bild)
    ab.kopfzeile(bild, "TEAM OF THE WEEK")
    ab.gold_text(bild, (650 * S, 268 * S), f"{start:%d.%m.} – {(ende - timedelta(minutes=1)):%d.%m.%Y}",
                 ab.schrift(ab.SCHRIFT_NAME, 30 * S), schatten=False)

    g = 122 * S
    plaetze = []
    for pos, liste in elf.items():
        for (name, w), (x, y) in zip(liste, PLAETZE[pos]):
            cx, cy = ab.projiziere(x, y)
            cy -= 22 * S
            plaetze.append((pos, cx, cy, name, w))
    plaetze.sort(key=lambda p: p[2])
    for pos, cx, cy, name, w in plaetze:
        if name == sdw_name:  # Spieler der Woche: goldener Schein hinter dem Trikot
            r = int(0.9 * g)
            schein = Image.new("RGBA", (4 * r, 4 * r), (0, 0, 0, 0))
            ImageDraw.Draw(schein).ellipse([r, r, 3 * r, 3 * r], fill=ab.GOLD + (170,))
            schein = schein.filter(ImageFilter.GaussianBlur(r * 0.35))
            bild.alpha_composite(schein, (int(cx - 2 * r), int(cy + 0.1 * g - 2 * r)))
        ab.trikot(bild, cx, cy, g, torwart=(pos == "TW"))

    f_wert = ab.schrift(ab.SCHRIFT_TITEL, 22 * S)
    for pos, cx, cy, name, w in plaetze:
        text = ab.kuerzen(name).upper()
        f = ab.passende_schrift(text, ab.SCHRIFT_NAME, 28 * S, 0.58 * g)
        ab.gold_text(bild, (cx, cy + 0.06 * g), text, f, schatten=False)
        ab.gold_text(bild, (cx, cy + 0.66 * g), f"{pos} · {w['schnitt']:.1f}", f_wert)
        if name == sdw_name:  # Plakette über dem Trikot
            d = ImageDraw.Draw(bild)
            f_sdw = ab.schrift(ab.SCHRIFT_TITEL, 17 * S)
            text = "SPIELER DER WOCHE"
            tb = d.textbbox((0, 0), text, font=f_sdw)
            bw, bh = tb[2] - tb[0] + 28 * S, tb[3] - tb[1] + 16 * S
            y = cy - 0.62 * g
            d.rounded_rectangle([cx - bw / 2, y - bh / 2, cx + bw / 2, y + bh / 2], radius=bh / 2,
                                fill=ab.GOLD, outline=ab.GOLD_HELL, width=2 * S)
            d.text((cx, y), text, font=f_sdw, fill=ab.NAVY, anchor="mm")

    ende_bild = bild.convert("RGB").resize((ab.B // S, ab.H // S), Image.LANCZOS)
    puffer = io.BytesIO()
    ende_bild.save(puffer, format="PNG")
    puffer.seek(0)
    return puffer


# ==========================================
#  NACHRICHTEN
# ==========================================

def wochen_id(start, ende):
    return f"Woche {start:%d.%m.%Y %H:%M} – {ende:%d.%m.%Y %H:%M}"


def lies_wochen_id(text):
    t = re.search(r"Woche (\d\d\.\d\d\.\d{4} \d\d:\d\d) – (\d\d\.\d\d\.\d{4} \d\d:\d\d)", text or "")
    if not t:
        return None
    lies = lambda s: datetime.strptime(s, "%d.%m.%Y %H:%M").replace(tzinfo=BERLIN)
    return lies(t[1]), lies(t[2])


def totw_nachricht(spiele, start, ende):
    """(embed, datei) oder (embed, None), wenn es keine Spiele gab."""
    werte = spielerwerte(spiele)
    embed = discord.Embed(title="⭐ Team of the Week", color=discord.Color.gold())
    embed.set_footer(text=wochen_id(start, ende) + " · Katalonia-Punkte pro Spiel")
    if not werte:
        embed.description = "Diese Woche wurden keine Spiele gespielt."
        return embed, None
    elf = totw_auswahl(werte)
    sdw = spieler_der_woche(werte)
    sdw_name = sdw[0] if sdw else None
    zeilen = []
    for pos in ("TW", "ABW", "MF", "ST"):
        for name, w in elf[pos]:
            hinweis = "" if w["spiele"] >= MIN_SPIELE else " ¹"
            zeilen.append(f"`{pos:<3}` **{discord.utils.escape_markdown(name)}** – Ø {w['schnitt']:.1f} "
                          f"({w['spiele']} Sp.){hinweis}")
    embed.description = (f"**{len(spiele)} Spiele** von FC Katalonia & FC Katalonia 2 ausgewertet.\n\n"
                         + "\n".join(zeilen))
    if any(w["spiele"] < MIN_SPIELE for liste in elf.values() for _, w in liste):
        embed.description += f"\n\n¹ weniger als {MIN_SPIELE} Spiele – Platz sonst leer geblieben"
    if sdw:
        n, w = sdw
        embed.add_field(name="🏆 Spieler der Woche", inline=False,
                        value=f"**{discord.utils.escape_markdown(n)}** – Ø {w['schnitt']:.1f} Punkte in "
                              f"{w['spiele']} Spielen ({w['tore']} Tore, {w['vorlagen']} Vorlagen)")
    datei = discord.File(totw_bild(elf, sdw_name, start, ende), filename="totw.png")
    embed.set_image(url="attachment://totw.png")
    return embed, datei


def ranking_nachricht(alle, spiele, start, ende):
    """(embed, datei) – Bild mit Treppchen und Liste, Level-Aufstiege als Text."""
    woche = spielerwerte(spiele)
    gesamt_bis_ende = spielerwerte([m for m in alle if m["zeit"] < ende.timestamp()])
    embed = discord.Embed(title="📈 Einsatz-Ranking", color=discord.Color.blue())
    embed.set_footer(text=wochen_id(start, ende) + " · Level nach allen gespielten Spielen")
    if not woche:
        embed.description = "Diese Woche wurden keine Spiele gespielt."
        return embed, None
    sortiert = sorted(woche.items(), key=lambda e: (-e[1]["spiele"], e[0].lower()))
    eintraege = []
    for name, w in sortiert:
        t1 = w["teams"].get(TEAMS["1"]["name"], 0)
        t2 = w["teams"].get(TEAMS["2"]["name"], 0)
        lvl, _ = level_fuer(gesamt_bis_ende.get(name, w)["spiele"])
        eintraege.append((name, t1, t2, lvl))
    fleissig = sortiert[0]
    embed.description = (f"**{len(spiele)} Spiele** diese Woche, **{len(woche)} Spieler** im Einsatz.\n"
                         f"🔥 Fleißigster Spieler: **{discord.utils.escape_markdown(fleissig[0])}** mit "
                         f"**{fleissig[1]['spiele']} Spielen**")

    aufstiege = []
    for name, w in sortiert:
        nachher = gesamt_bis_ende.get(name, w)["spiele"]
        vorher = nachher - w["spiele"]
        lvl_vorher, lvl_nachher = level_fuer(vorher)[0], level_fuer(nachher)
        if lvl_nachher[0] > lvl_vorher:
            aufstiege.append(f"⬆️ **{discord.utils.escape_markdown(name)}** ist jetzt **Level {lvl_nachher[0]} – "
                             f"{lvl_nachher[1]}** ({nachher} Spiele)")
    if aufstiege:
        text, gezeigt = "", 0
        for zeile in aufstiege:
            if len(text) + len(zeile) + 40 > 1024:
                break
            text += zeile + "\n"
            gezeigt += 1
        if gezeigt < len(aufstiege):
            text += f"… und {len(aufstiege) - gezeigt} weitere"
        embed.add_field(name="🎉 Level-Aufstiege", value=text.strip(), inline=False)
    embed.add_field(name="ℹ️ Level", inline=False, value=" · ".join(
        f"{i}: {titel} ({ab_spielen}+)" for i, (ab_spielen, titel) in enumerate(LEVEL, 1))[:1024])
    datei = discord.File(ranking_bild(eintraege, start, ende, len(spiele)), filename="ranking.png")
    embed.set_image(url="attachment://ranking.png")
    return embed, datei


def punkte_karte(name, spiele, start, ende):
    """Embed: wie setzen sich die Punkte eines Spielers in der Woche zusammen?"""
    eigene = [(m, p) for m in sorted(spiele, key=lambda m: m["zeit"]) for p in m["spieler"] if p["name"] == name]
    zeitraum = f"{start:%d.%m.} – {(ende - timedelta(minutes=1)):%d.%m.%Y}"
    if not eigene:
        return discord.Embed(title=f"⭐ {name}", color=discord.Color.gold(),
                             description=f"Keine Spiele im Zeitraum {zeitraum}.")
    summe = {k: 0 for k in AUFSCHLUESSELUNG}
    for m, p in eigene:
        for k, v in punkte_aufgeschluesselt(p, m).items():
            summe[k] += v
    gesamt = sum(summe.values())
    schnitt = gesamt / len(eigene)
    w = spielerwerte(spiele)
    rang = sorted((n for n, x in w.items() if x["spiele"] >= MIN_SPIELE), key=lambda n: -w[n]["schnitt"])
    platz = (f"Platz **{rang.index(name) + 1}** von {len(rang)} (Schnitt)" if name in rang
             else f"Noch **{MIN_SPIELE - len(eigene)} Spiel(e)** bis zur TOTW-Wertung")
    embed = discord.Embed(
        title=f"⭐ {name} – Katalonia-Punkte", color=discord.Color.gold(),
        description=f"{zeitraum} · **{len(eigene)} Spiele** · **{gesamt} Punkte** · **Ø {schnitt:.1f}**\n{platz}")
    zeilen = [f"{k}: **{'+' if v > 0 else ''}{v}**" for k, v in summe.items() if v]
    embed.add_field(name="Zusammensetzung (Woche)", value="\n".join(zeilen) or "–", inline=True)
    spiel_zeilen = []
    for m, p in eigene[-12:]:
        zeichen = {"S": "✅", "N": "❌", "U": "➖"}[m["ergebnis"]]
        teile = punkte_aufgeschluesselt(p, m)
        extra = [f"{p['tore']} T" if p.get("tore") else "", f"{p['vorlagen']} V" if p.get("vorlagen") else ""]
        extra = ", ".join(x for x in extra if x)
        spiel_zeilen.append(f"{zeichen} {m['tore']}:{m['gegentore']} {discord.utils.escape_markdown(m['gegner'])[:18]}"
                            f" ({p.get('pos', '?')}{', ' + extra if extra else ''}) → **{sum(teile.values())}**")
    titel = "Spiele" if len(eigene) <= 12 else f"Letzte 12 von {len(eigene)} Spielen"
    embed.add_field(name=titel, value="\n".join(spiel_zeilen)[:1024], inline=True)
    embed.set_footer(text="Tor: TW 8 · ABW 5 · MF 3 · ST 2 | Vorlage 3 | Sieg 2 · Unentsch. 1 | Gespielt 1 | "
                          "Weiße Weste TW/ABW 4, MF 1 | TW: je 2 Paraden 1 | je 2 Gegentore −1 (TW/ABW) | "
                          "Zweikämpfe: ABW je 2 → 1, sonst je 3 → 1 | Passquote TW/ABW ≥80 %, MF/ST ≥75 % (mind. 15) 1 | Rot −3")
    return embed


# ==========================================
#  RANKING-BILD
# ==========================================

FARBE_K1 = (200, 45, 60)     # Katalonia 1: rot
FARBE_K2 = (45, 100, 210)    # Katalonia 2: blau
MEDAILLEN = [((240, 196, 90), "1"), ((200, 205, 215), "2"), ((205, 127, 60), "3")]


def ranking_bild(eintraege, start, ende, anzahl_spiele):
    """eintraege: Liste (name, spiele_k1, spiele_k2, level) nach Spielen sortiert."""
    S = ab.S
    d0 = None
    liste = eintraege[3:20]
    zeile_h = 58 * S
    liste_y = 690 * S
    b = bb.BREITE * S
    h = liste_y + max(1, len(liste)) * zeile_h + 150 * S
    bild = bb._hintergrund(b, h)
    d = ImageDraw.Draw(bild)

    # Kopf
    ab.wappen_einfuegen(bild, (140 * S, 140 * S), 170 * S)
    ab.gold_text(bild, (590 * S, 105 * S), "EINSATZ-RANKING", ab.schrift(ab.SCHRIFT_TITEL, 64 * S))
    bb._pill(d, (590 * S, 185 * S), f"{start:%d.%m.} – {(ende - timedelta(minutes=1)):%d.%m.%Y}",
             ab.schrift(ab.SCHRIFT_NAME, 28 * S), ab.NAVY, outline=ab.GOLD, textfarbe=ab.GOLD_HELL, pad=(26, 8))
    # Legende
    lf = ab.schrift(ab.SCHRIFT_NAME, 22 * S)
    for i, (farbe, text) in enumerate(((FARBE_K1, "FC KATALONIA"), (FARBE_K2, "FC KATALONIA 2"))):
        x = 420 * S + i * 260 * S
        d.rounded_rectangle([x, 238 * S, x + 26 * S, 256 * S], radius=4 * S, fill=farbe)
        d.text((x + 36 * S, 247 * S), text, font=lf, fill=bb.WEISS, anchor="lm")

    def balken(x0, y, breite, k1, k2, maximum, hoehe=18 * S):
        d.rounded_rectangle([x0, y - hoehe / 2, x0 + breite, y + hoehe / 2], radius=hoehe / 2, fill=ab.NAVY)
        if not maximum:
            return
        w1 = breite * k1 / maximum
        w2 = breite * k2 / maximum
        if w1:
            d.rounded_rectangle([x0, y - hoehe / 2, x0 + max(w1, hoehe), y + hoehe / 2], radius=hoehe / 2, fill=FARBE_K1)
        if w2:
            start_x = x0 + w1 - (hoehe / 2 if w1 else 0)
            d.rounded_rectangle([start_x, y - hoehe / 2, x0 + max(w1 + w2, hoehe), y + hoehe / 2],
                                radius=hoehe / 2, fill=FARBE_K2)

    maximum = max((k1 + k2 for _, k1, k2, _ in eintraege), default=0)

    # Treppchen: 2 - 1 - 3
    plaetze = [(0, 500, 300, 330), (1, 175, 330, 300), (2, 825, 350, 280)]   # Platz 1 Mitte, 2 links, 3 rechts
    for idx, mx, oben, hoehe in plaetze:
        if idx >= len(eintraege):
            continue
        name, k1, k2, lvl = eintraege[idx]
        farbe, nr = MEDAILLEN[idx]
        mx, oben, hoehe = mx * S, oben * S, hoehe * S
        breite = 290 * S
        box = [mx - breite / 2, oben, mx + breite / 2, oben + hoehe]
        d.rounded_rectangle(box, radius=18 * S, fill=ab.NAVY_HELL, outline=farbe, width=4 * S)
        d.ellipse([mx - 36 * S, oben - 30 * S, mx + 36 * S, oben + 42 * S], fill=farbe, outline=ab.NAVY, width=4 * S)
        d.text((mx, oben + 6 * S), nr, font=ab.schrift(ab.SCHRIFT_TITEL, 40 * S), fill=ab.NAVY, anchor="mm")
        nf = ab.schrift(ab.SCHRIFT_NAME, 34 * S)
        d.text((mx, oben + 85 * S), bb._kuerzen(d, name, nf, breite - 30 * S), font=nf, fill=bb.WEISS, anchor="mm")
        d.text((mx, oben + 155 * S), str(k1 + k2), font=ab.schrift(ab.SCHRIFT_TITEL, 64 * S), fill=farbe, anchor="mm")
        d.text((mx, oben + 200 * S), "SPIELE", font=ab.schrift(ab.SCHRIFT_NAME, 20 * S), fill=bb.GRAU, anchor="mm")
        balken(mx - 110 * S, oben + 232 * S, 220 * S, k1, k2, k1 + k2, hoehe=14 * S)
        bb._pill(d, (mx, oben + hoehe - 28 * S), f"LEVEL {lvl}", ab.schrift(ab.SCHRIFT_NAME, 20 * S),
                 ab.NAVY, outline=farbe, textfarbe=farbe, pad=(14, 4))

    # Liste ab Platz 4
    links, rechts = 60 * S, b - 60 * S
    y = liste_y
    nf = ab.schrift(ab.SCHRIFT_NAME, 28 * S)
    zf = ab.schrift(ab.SCHRIFT_NAME, 30 * S)
    for i, (name, k1, k2, lvl) in enumerate(liste, start=4):
        if i % 2 == 0:
            d.rounded_rectangle([links, y - zeile_h / 2 + 4 * S, rechts, y + zeile_h / 2 - 4 * S], radius=10 * S,
                                fill=ab.NAVY_HELL)
        d.text((links + 40 * S, y), f"{i}.", font=zf, fill=ab.GOLD, anchor="mm")
        d.text((links + 80 * S, y), bb._kuerzen(d, name, nf, 300 * S), font=nf, fill=bb.WEISS, anchor="lm")
        balken(links + 400 * S, y, 320 * S, k1, k2, maximum)
        d.text((links + 760 * S, y), str(k1 + k2), font=zf, fill=bb.WEISS, anchor="mm")
        bb._pill(d, (rechts - 50 * S, y), f"LVL {lvl}", ab.schrift(ab.SCHRIFT_NAME, 18 * S), ab.NAVY,
                 outline=ab.GOLD_DUNKEL, textfarbe=ab.GOLD_HELL, pad=(10, 3))
        y += zeile_h
    if not liste:
        d.text((b / 2, y), "–", font=zf, fill=bb.GRAU, anchor="mm")

    rest = len(eintraege) - 3 - len(liste)
    fuss = f"{anzahl_spiele} SPIELE  ·  {len(eintraege)} SPIELER IM EINSATZ" + (f"  ·  +{rest} WEITERE" if rest > 0 else "")
    d.text((b / 2, h - 60 * S), fuss, font=ab.schrift(ab.SCHRIFT_TITEL, 20 * S), fill=ab.GOLD_DUNKEL, anchor="mm")
    bb._rahmen(bild)
    return bb._png(bild)


def channel_endet_auf(guild, text):
    for ch in guild.text_channels:
        if ch.name.lower().endswith(text):
            return ch
    return None


# ==========================================
#  VORSCHAU MIT KNÖPFEN (neustartfest)
# ==========================================

def art_der_vorschau(nachricht):
    titel = nachricht.embeds[0].title if nachricht.embeds else ""
    if "Team of the Week" in (titel or ""):
        return "totw"
    if "Einsatz-Ranking" in (titel or ""):
        return "ranking"
    return None


class VorschauKnoepfe(discord.ui.View):
    def __init__(self, wertung):
        super().__init__(timeout=None)
        self.wertung = wertung

    async def interaction_check(self, interaction):
        if not ist_manager(interaction.user):
            await interaction.response.send_message("❌ Das dürfen nur Manager.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Veröffentlichen", emoji="✅", style=discord.ButtonStyle.success, custom_id="ww_post")
    async def veroeffentlichen(self, interaction: discord.Interaction, button):
        nachricht = interaction.message
        art = art_der_vorschau(nachricht)
        ziel = channel_endet_auf(interaction.guild, TOTW_CHANNEL if art == "totw" else RANKING_CHANNEL)
        if ziel is None:
            await interaction.response.send_message(
                f"❌ Channel #{TOTW_CHANNEL if art == 'totw' else RANKING_CHANNEL} nicht gefunden.", ephemeral=True)
            return
        await interaction.response.defer()
        embed = nachricht.embeds[0].copy()
        embed.title = embed.title.replace("👀 VORSCHAU – ", "")
        dateien = []
        if nachricht.attachments:
            anhang = nachricht.attachments[0]
            dateien.append(discord.File(io.BytesIO(await anhang.read()), filename=anhang.filename))
            embed.set_image(url=f"attachment://{anhang.filename}")
        gepostet = await ziel.send(embed=embed, files=dateien)
        await nachricht.edit(content=f"✅ Veröffentlicht von {interaction.user.mention}: {gepostet.jump_url}",
                             view=None, allowed_mentions=discord.AllowedMentions.none())

    @discord.ui.button(label="Neu berechnen", emoji="🔄", style=discord.ButtonStyle.secondary, custom_id="ww_neu")
    async def neu(self, interaction: discord.Interaction, button):
        nachricht = interaction.message
        grenzen = lies_wochen_id(nachricht.embeds[0].footer.text if nachricht.embeds else "")
        if not grenzen:
            await interaction.response.send_message("❌ Woche nicht erkannt.", ephemeral=True)
            return
        await interaction.response.defer()
        embed, datei = await self.wertung.baue(art_der_vorschau(nachricht), *grenzen, interaction.guild)
        await nachricht.edit(embed=embed, attachments=[datei] if datei else [])

    @discord.ui.button(label="Verwerfen", emoji="🗑️", style=discord.ButtonStyle.danger, custom_id="ww_weg")
    async def verwerfen(self, interaction: discord.Interaction, button):
        await interaction.response.defer()
        await interaction.message.delete()


class Wochenwertung:
    def __init__(self, bot):
        self.bot = bot
        self.speicher = {nr: SpielSpeicher(bot, t["daten_channel"]) for nr, t in TEAMS.items()}

    async def alle_spiele(self, guild):
        alle = []
        for nr, sp in self.speicher.items():
            try:
                for m in await sp.aktualisieren(guild):
                    m.setdefault("team", TEAMS[nr]["name"])
                    alle.append(m)
            except RuntimeError as fehler:
                print(f"[Wochenwertung] {fehler}")
        return alle

    async def baue(self, art, start, ende, guild):
        alle = await self.alle_spiele(guild)
        spiele = spiele_der_woche(alle, start, ende)
        if art == "totw":
            embed, datei = totw_nachricht(spiele, start, ende)
        else:
            embed, datei = ranking_nachricht(alle, spiele, start, ende)
        embed.title = "👀 VORSCHAU – " + embed.title
        return embed, datei

    async def vorschau_posten(self, guild, start, ende):
        ch = manager_channel(guild)
        if ch is None:
            print("[Wochenwertung] Manager-Channel nicht gefunden")
            return False
        for art in ("totw", "ranking"):
            embed, datei = await self.baue(art, start, ende, guild)
            daten = {"content": "Vorschau – erst mit **Veröffentlichen** sehen es alle.",
                     "embed": embed, "view": VorschauKnoepfe(self)}
            if datei:
                daten["file"] = datei
            await ch.send(**daten)
        return True


def richte_wochenwertung_ein(bot):
    """Aus bot.py aufrufen, bevor bot.run(...) kommt."""
    wertung = Wochenwertung(bot)

    @tasks.loop(time=VORSCHAU_UM)
    async def sonntag():
        if datetime.now(BERLIN).weekday() != 6:
            return
        start, ende = wochen_grenzen()
        for guild in bot.guilds:
            await wertung.vorschau_posten(guild, start, ende)

    @sonntag.error
    async def fehler(err):
        print(f"[Wochenwertung] Fehler: {err!r}")

    gestartet = False

    @bot.listen("on_ready")
    async def starten():
        nonlocal gestartet
        if gestartet:
            return
        gestartet = True
        bot.add_view(VorschauKnoepfe(wertung))
        if not sonntag.is_running():
            sonntag.start()

    async def namen_vorschlaege(interaction: discord.Interaction, eingabe: str):
        vorwoche = getattr(interaction.namespace, "woche", None) == "letzte"
        start, ende = wochen_grenzen(vorwoche=vorwoche)
        try:
            spiele = spiele_der_woche(await wertung.alle_spiele(interaction.guild), start, ende)
        except Exception:
            return []
        namen = sorted({p["name"] for m in spiele for p in m["spieler"]}, key=str.lower)
        return [discord.app_commands.Choice(name=n, value=n) for n in namen if eingabe.lower() in n.lower()][:25]

    @bot.tree.command(name="totw", description="Wie setzen sich deine Katalonia-Punkte zusammen? (nur du siehst es)")
    @discord.app_commands.describe(spieler="PSN-Name (wie im Spiel)", woche="Diese oder letzte Woche")
    @discord.app_commands.choices(woche=[discord.app_commands.Choice(name="Diese Woche", value="diese"),
                                         discord.app_commands.Choice(name="Letzte Woche", value="letzte")])
    @discord.app_commands.autocomplete(spieler=namen_vorschlaege)
    async def totw(interaction: discord.Interaction, spieler: str,
                   woche: discord.app_commands.Choice[str] = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        start, ende = wochen_grenzen(vorwoche=bool(woche and woche.value == "letzte"))
        spiele = spiele_der_woche(await wertung.alle_spiele(interaction.guild), start, ende)
        namen = {p["name"] for m in spiele for p in m["spieler"]}
        name = next((n for n in namen if n.lower() == spieler.lower()), spieler)
        await interaction.followup.send(embed=punkte_karte(name, spiele, start, ende), ephemeral=True)

    @bot.command(name="wochenwertung")
    async def wochenwertung(ctx, welche: str = ""):
        """!wochenwertung = laufende Woche, !wochenwertung vorwoche = letzte Woche (Vorschau in #verwaltung)."""
        if not ist_manager(ctx.author):
            await ctx.send("❌ Das dürfen nur Manager.")
            return
        start, ende = wochen_grenzen(vorwoche=welche.lower().startswith("vor"))
        async with ctx.typing():
            ok = await wertung.vorschau_posten(ctx.guild, start, ende)
        ch = manager_channel(ctx.guild)
        if ok and ch and ch.id != ctx.channel.id:
            await ctx.send(f"✅ Vorschau ist in {ch.mention}.")
