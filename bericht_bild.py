"""Spielbericht und Tagesupdate als Bild im FC-Katalonia-Look (wie die Aufstellung)."""
import io
from datetime import datetime

from PIL import Image, ImageDraw, ImageFilter

from aufstellung_bild import (S, NAVY, NAVY_HELL, ROT, BLAU, GOLD, GOLD_HELL, GOLD_DUNKEL,
                              SCHRIFT_TITEL, SCHRIFT_NAME, schrift, gold_text, wappen_einfuegen)

WEISS = (238, 240, 246)
GRAU = (150, 160, 185)
GRUEN = (46, 170, 90)
ROT_HELL = (215, 60, 70)
POS_FARBEN = {"TW": (214, 172, 88), "ABW": (60, 110, 210), "MF": (46, 160, 100), "ST": (200, 55, 65)}
ARTEN = {"leagueMatch": "LIGA", "playoffMatch": "PLAYOFFS", "friendlyMatch": "FREUNDSCHAFT"}

BREITE = 1000


def _hintergrund(b, h):
    bild = Image.new("RGBA", (b, h), NAVY + (255,))
    streifen = Image.new("RGBA", (b, h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(streifen)
    breite = 80 * S
    for i in range(-40, 40):
        x = i * breite
        sd.polygon([(x, 0), (x + breite, 0), (x + breite - h, h), (x - h, h)],
                   fill=(ROT if i % 2 == 0 else BLAU) + (255,))
    maske = Image.new("L", (b, h), 0)
    md = ImageDraw.Draw(maske)
    md.ellipse([b * 0.6, -360 * S, b * 1.4, 360 * S], fill=110)
    md.ellipse([-b * 0.4, h - 360 * S, b * 0.4, h + 360 * S], fill=110)
    maske = maske.filter(ImageFilter.GaussianBlur(70 * S))
    bild.paste(streifen, (0, 0), maske)
    return bild


def _rahmen(bild):
    b, h = bild.size
    d = ImageDraw.Draw(bild)
    a = 18 * S
    d.rectangle([a, a, b - a, h - a], outline=GOLD, width=4 * S)
    d.rectangle([a + 10 * S, a + 10 * S, b - a - 10 * S, h - a - 10 * S], outline=GOLD_DUNKEL, width=2 * S)
    for ex, ey, sx, sy in ((a, a, 1, 1), (b - a, a, -1, 1), (a, h - a, 1, -1), (b - a, h - a, -1, -1)):
        d.polygon([(ex, ey), (ex + sx * 34 * S, ey), (ex, ey + sy * 34 * S)], fill=GOLD)


def _pill(d, mitte, text, font, fill, outline=None, textfarbe=WEISS, pad=(22, 8)):
    tb = d.textbbox((0, 0), text, font=font)
    w, h = tb[2] - tb[0] + 2 * pad[0] * S, tb[3] - tb[1] + 2 * pad[1] * S
    box = [mitte[0] - w / 2, mitte[1] - h / 2, mitte[0] + w / 2, mitte[1] + h / 2]
    d.rounded_rectangle(box, radius=h / 2, fill=fill, outline=outline, width=2 * S if outline else 0)
    d.text(mitte, text, font=font, fill=textfarbe, anchor="mm")
    return box


def _note_farbe(note):
    if note >= 8:
        return GRUEN
    if note >= 7:
        return (190, 160, 60)
    if note >= 6:
        return (215, 130, 50)
    return ROT_HELL


def _kuerzen(d, text, font, max_breite):
    if d.textlength(text, font=font) <= max_breite:
        return text
    while text and d.textlength(text + "…", font=font) > max_breite:
        text = text[:-1]
    return text + "…"


def _png(bild):
    bild = bild.resize((bild.width // S, bild.height // S), Image.LANCZOS)
    puffer = io.BytesIO()
    bild.convert("RGB").save(puffer, "PNG", optimize=True)
    puffer.seek(0)
    return puffer


def spielbericht_bild(m):
    """m = Spiel im Format von statistik_pc.vereinfache(). Gibt PNG (BytesIO) zurück."""
    spieler = m["spieler"]
    zeile_h = 64 * S
    tabelle_y = 470 * S
    b = BREITE * S
    h = tabelle_y + 56 * S + len(spieler) * zeile_h + 90 * S
    bild = _hintergrund(b, h)
    d = ImageDraw.Draw(bild)

    # Kopf: Spielart + Datum
    zeit = datetime.fromtimestamp(m["zeit"])
    _pill(d, (b / 2, 78 * S), f"{ARTEN.get(m['art'], m['art'])}  ·  {zeit:%d.%m.%Y  %H:%M}",
          schrift(SCHRIFT_NAME, 24 * S), NAVY, outline=GOLD, textfarbe=GOLD_HELL)

    # Wir links, Gegner rechts, Ergebnis Mitte
    wappen_einfuegen(bild, (190 * S, 225 * S), 170 * S)
    team = m.get("team", "FC Katalonia").upper()
    d.text((190 * S, 335 * S), team, font=schrift(SCHRIFT_TITEL, 26 * S if len(team) <= 12 else 23 * S),
           fill=GOLD_HELL, anchor="mm")
    gegner = m["gegner"].upper()
    gf = schrift(SCHRIFT_NAME, 40 * S)
    gegner = _kuerzen(d, gegner, gf, 260 * S)
    d.ellipse([735 * S, 150 * S, 885 * S, 300 * S], fill=NAVY_HELL, outline=GRAU, width=3 * S)
    d.text((810 * S, 225 * S), gegner[:1], font=schrift(SCHRIFT_NAME, 80 * S), fill=GRAU, anchor="mm")
    d.text((810 * S, 335 * S), gegner, font=gf if len(gegner) < 16 else schrift(SCHRIFT_NAME, 30 * S),
           fill=WEISS, anchor="mm")

    gold_text(bild, (b / 2, 225 * S), f"{m['tore']} : {m['gegentore']}", schrift(SCHRIFT_TITEL, 120 * S))
    text, farbe = {"S": ("SIEG", GRUEN), "N": ("NIEDERLAGE", ROT_HELL),
                   "U": ("UNENTSCHIEDEN", (120, 130, 155))}[m["ergebnis"]]
    _pill(d, (b / 2, 340 * S), text, schrift(SCHRIFT_NAME, 30 * S), farbe, pad=(30, 10))

    # Tabelle
    links, rechts = 60 * S, b - 60 * S
    x_pos, x_name, x_tore, x_vorl, x_note = links + 50 * S, links + 110 * S, 640 * S, 730 * S, 850 * S
    kf = schrift(SCHRIFT_NAME, 22 * S)
    y = tabelle_y
    d.line([(links, y + 22 * S), (rechts, y + 22 * S)], fill=GOLD_DUNKEL, width=2 * S)
    for x, t in ((x_pos, "POS"), (x_tore, "TORE"), (x_vorl, "VORL."), (x_note, "NOTE")):
        d.text((x, y), t, font=kf, fill=GOLD, anchor="mm")
    d.text((x_name, y), "SPIELER", font=kf, fill=GOLD, anchor="lm")

    nf, zf = schrift(SCHRIFT_NAME, 30 * S), schrift(SCHRIFT_NAME, 32 * S)
    y += 56 * S
    for i, s in enumerate(spieler):
        oben, unten = y - zeile_h / 2 + 4 * S, y + zeile_h / 2 - 4 * S
        if s["mom"]:
            d.rounded_rectangle([links, oben, rechts, unten], radius=10 * S, fill=(60, 48, 24), outline=GOLD, width=3 * S)
        elif i % 2 == 0:
            d.rounded_rectangle([links, oben, rechts, unten], radius=10 * S, fill=NAVY_HELL)
        _pill(d, (x_pos, y), s["pos"], schrift(SCHRIFT_NAME, 22 * S), POS_FARBEN.get(s["pos"], GRAU), pad=(12, 4))
        name = _kuerzen(d, s["name"], nf, (300 if s["mom"] else 400) * S)
        d.text((x_name, y), name, font=nf, fill=GOLD_HELL if s["mom"] else WEISS, anchor="lm")
        if s["mom"]:
            nx = x_name + d.textlength(name, font=nf) + 16 * S
            _pill(d, (nx + 40 * S, y), "MOTM", schrift(SCHRIFT_NAME, 18 * S), GOLD, textfarbe=NAVY, pad=(10, 3))
        for x, wert in ((x_tore, s["tore"]), (x_vorl, s["vorlagen"])):
            d.text((x, y), str(wert), font=zf, fill=WEISS if wert else GRAU, anchor="mm")
        _pill(d, (x_note, y), f"{s['note']:.1f}", zf, _note_farbe(s["note"]), pad=(16, 7))
        y += zeile_h

    d.text((b / 2, h - 52 * S), f"{team}  ·  SPIELBERICHT", font=schrift(SCHRIFT_TITEL, 20 * S),
           fill=GOLD_DUNKEL, anchor="mm")
    _rahmen(bild)
    return _png(bild)


def _karte(d, box, titel, wert, unter, farbe):
    d.rounded_rectangle(box, radius=14 * S, fill=NAVY_HELL, outline=farbe, width=3 * S)
    mx = (box[0] + box[2]) / 2
    d.text((mx, box[1] + 34 * S), titel, font=schrift(SCHRIFT_NAME, 22 * S), fill=farbe, anchor="mm")
    d.text((mx, box[1] + 92 * S), wert, font=schrift(SCHRIFT_NAME, 40 * S), fill=WEISS, anchor="mm")
    if unter:
        d.text((mx, box[1] + 145 * S), unter, font=schrift(SCHRIFT_NAME, 24 * S), fill=GRAU, anchor="mm")


def tagesupdate_bild(spiele, datum=None):
    """spiele = Liste im Format von statistik_pc.vereinfache(). Gibt PNG (BytesIO) zurück."""
    datum = datum or datetime.now()
    team = (spiele[0].get("team") if spiele else None) or "FC Katalonia"
    zeile_h = 58 * S
    liste_y = 600 * S
    b = BREITE * S
    h = liste_y + len(spiele) * zeile_h + 330 * S
    bild = _hintergrund(b, h)
    d = ImageDraw.Draw(bild)

    # Kopf
    wappen_einfuegen(bild, (150 * S, 150 * S), 190 * S)
    gold_text(bild, (590 * S, 120 * S), "TAGESUPDATE", schrift(SCHRIFT_TITEL, 72 * S))
    _pill(d, (590 * S, 205 * S), f"{team.upper()}  ·  {datum:%d.%m.%Y}", schrift(SCHRIFT_NAME, 28 * S), NAVY,
          outline=GOLD, textfarbe=GOLD_HELL, pad=(26, 8))

    # Bilanz-Kacheln
    s = sum(m["ergebnis"] == "S" for m in spiele)
    u = sum(m["ergebnis"] == "U" for m in spiele)
    n = sum(m["ergebnis"] == "N" for m in spiele)
    tore, gegen = sum(m["tore"] for m in spiele), sum(m["gegentore"] for m in spiele)
    kacheln = [("SPIELE", str(len(spiele)), GOLD), ("SIEGE", str(s), GRUEN),
               ("UNENTSCH.", str(u), (120, 130, 155)), ("NIEDERL.", str(n), ROT_HELL),
               ("TORE", f"{tore}:{gegen}", GOLD)]
    links, rechts = 60 * S, b - 60 * S
    luecke = 16 * S
    kb = (rechts - links - luecke * (len(kacheln) - 1)) / len(kacheln)
    for i, (titel, wert, farbe) in enumerate(kacheln):
        x0 = links + i * (kb + luecke)
        box = [x0, 290 * S, x0 + kb, 440 * S]
        d.rounded_rectangle(box, radius=14 * S, fill=NAVY_HELL, outline=farbe, width=3 * S)
        d.text(((box[0] + box[2]) / 2, 325 * S), titel, font=schrift(SCHRIFT_NAME, 22 * S), fill=farbe, anchor="mm")
        d.text(((box[0] + box[2]) / 2, 390 * S), wert, font=schrift(SCHRIFT_NAME, 56 * S), fill=WEISS, anchor="mm")

    # Ergebnisse
    y = 515 * S
    d.text((links, y), "ERGEBNISSE", font=schrift(SCHRIFT_NAME, 26 * S), fill=GOLD, anchor="lm")
    d.line([(links, y + 28 * S), (rechts, y + 28 * S)], fill=GOLD_DUNKEL, width=2 * S)
    y = liste_y + 10 * S
    for i, m in enumerate(spiele):
        oben, unten = y - zeile_h / 2 + 4 * S, y + zeile_h / 2 - 4 * S
        if i % 2 == 0:
            d.rounded_rectangle([links, oben, rechts, unten], radius=10 * S, fill=NAVY_HELL)
        buchstabe, farbe = {"S": ("S", GRUEN), "N": ("N", ROT_HELL), "U": ("U", (120, 130, 155))}[m["ergebnis"]]
        d.rounded_rectangle([links + 14 * S, y - 20 * S, links + 54 * S, y + 20 * S], radius=8 * S, fill=farbe)
        d.text((links + 34 * S, y), buchstabe, font=schrift(SCHRIFT_NAME, 26 * S), fill=WEISS, anchor="mm")
        d.text((links + 130 * S, y), f"{m['tore']} : {m['gegentore']}", font=schrift(SCHRIFT_NAME, 32 * S),
               fill=WEISS, anchor="mm")
        gf = schrift(SCHRIFT_NAME, 30 * S)
        d.text((links + 210 * S, y), _kuerzen(d, m["gegner"], gf, 420 * S), font=gf, fill=WEISS, anchor="lm")
        _pill(d, (rechts - 110 * S, y), ARTEN.get(m["art"], m["art"]), schrift(SCHRIFT_NAME, 20 * S),
              NAVY, outline=GOLD_DUNKEL, textfarbe=GOLD_HELL, pad=(14, 4))
        y += zeile_h

    # Auszeichnungen
    werte = {}
    for m in spiele:
        for p in m["spieler"]:
            w = werte.setdefault(p["name"], {"spiele": 0, "tore": 0, "vorlagen": 0, "noten": 0.0})
            w["spiele"] += 1
            w["tore"] += p["tore"]
            w["vorlagen"] += p["vorlagen"]
            w["noten"] += p["note"]
    karten = []
    if werte:
        min_spiele = max(1, len(spiele) // 2)
        kandidaten = [(k, w) for k, w in werte.items() if w["spiele"] >= min_spiele] or list(werte.items())
        name, w = max(kandidaten, key=lambda e: e[1]["noten"] / e[1]["spiele"])
        karten.append(("BESTER SPIELER", name, f"Ø Note {w['noten'] / w['spiele']:.2f}", GOLD))
        name, w = max(werte.items(), key=lambda e: (e[1]["tore"], e[1]["vorlagen"]))
        if w["tore"]:
            karten.append(("TORJÄGER", name, f"{w['tore']} {'Tor' if w['tore'] == 1 else 'Tore'}", ROT_HELL))
        name, w = max(werte.items(), key=lambda e: (e[1]["vorlagen"], e[1]["tore"]))
        if w["vorlagen"]:
            karten.append(("VORLAGENKÖNIG", name,
                           f"{w['vorlagen']} {'Vorlage' if w['vorlagen'] == 1 else 'Vorlagen'}", (60, 110, 210)))
    if karten:
        y0 = y + 20 * S
        kb = (rechts - links - luecke * (len(karten) - 1)) / len(karten)
        for i, (titel, name, unter, farbe) in enumerate(karten):
            x0 = links + i * (kb + luecke)
            nf = schrift(SCHRIFT_NAME, 40 * S)
            _karte(d, [x0, y0, x0 + kb, y0 + 180 * S], titel,
                   _kuerzen(d, name, nf, kb - 30 * S), unter, farbe)

    d.text((b / 2, h - 52 * S), f"{team.upper()}  ·  ALLE WERTE: /STATISTIK", font=schrift(SCHRIFT_TITEL, 20 * S),
           fill=GOLD_DUNKEL, anchor="mm")
    _rahmen(bild)
    return _png(bild)
