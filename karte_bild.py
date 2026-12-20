"""Spielerkarten mit Rahmen je nach Level (Rarität) – für das Forum mit den KI-Bildern."""
import io

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from aufstellung_bild import SCHRIFT_NAME, SCHRIFT_TITEL, schrift, wappen_einfuegen

S = 2                    # doppelt zeichnen, dann verkleinern -> glatte Kanten
B, H = 900, 1250         # Endgröße der Karte

# Level -> (Name der Rarität, helle Farbe, dunkle Farbe, Leuchten)
RARITAETEN = {
    1: ("HOLZ", (176, 150, 120), (92, 70, 50), None),
    2: ("BRONZE", (222, 150, 85), (120, 68, 30), None),
    3: ("SILBER", (232, 236, 242), (128, 136, 150), None),
    4: ("GOLD", (250, 218, 140), (160, 110, 35), None),
    5: ("ROTGOLD", (255, 120, 110), (150, 22, 38), (240, 80, 70)),
    6: ("SAPHIR", (120, 170, 255), (28, 50, 140), (70, 130, 255)),
    7: ("DIAMANT", (235, 252, 255), (120, 190, 225), (170, 235, 255)),
    8: ("LEGENDE", (255, 222, 140), (25, 22, 20), (255, 200, 90)),
}
# Abweichende Rahmenfarbe (sonst wie hell/dunkel): Legende = schwarzer Rahmen mit Gold
RAHMEN = {8: ((95, 80, 45), (10, 10, 12))}
POS_NAME = {"TW": "TORWART", "ABW": "ABWEHR", "MF": "MITTELFELD", "ST": "STURM"}


def _verlauf(groesse, oben, unten):
    """Senkrechter Farbverlauf (für den Metall-Look)."""
    b, h = groesse
    streifen = Image.new("RGB", (1, h))
    for y in range(h):
        t = y / max(1, h - 1)
        # Metall: hell - dunkel - hell - dunkel
        welle = abs(((t * 2.2) % 2) - 1)
        f = tuple(int(oben[i] * welle + unten[i] * (1 - welle)) for i in range(3))
        streifen.putpixel((0, y), f)
    return streifen.resize((b, h))


def _maske_abgerundet(groesse, radius):
    m = Image.new("L", groesse, 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, groesse[0] - 1, groesse[1] - 1], radius=radius, fill=255)
    return m


def karte_bild(foto_bytes, name, position, level, titel, spiele, tore=None, vorlagen=None):
    """foto_bytes: das KI-Bild. Gibt PNG (BytesIO) zurück."""
    rar, hell, dunkel, leuchten = RARITAETEN.get(level, RARITAETEN[1])
    b, h = B * S, H * S
    rand = 48 * S
    radius = 46 * S
    karte = Image.new("RGBA", (b, h), (0, 0, 0, 0))

    # Leuchten außen (ab Rotgold)
    if leuchten:
        glow = Image.new("RGBA", (b, h), (0, 0, 0, 0))
        ImageDraw.Draw(glow).rounded_rectangle([rand * 0.6, rand * 0.6, b - rand * 0.6, h - rand * 0.6],
                                               radius=radius, fill=leuchten + (200,))
        karte.alpha_composite(glow.filter(ImageFilter.GaussianBlur(16 * S)))

    # Metallrahmen
    r_hell, r_dunkel = RAHMEN.get(level, (hell, dunkel))
    rahmen = _verlauf((b - 2 * int(rand * 0.5), h - 2 * int(rand * 0.5)), r_hell, r_dunkel).convert("RGBA")
    rahmen.putalpha(_maske_abgerundet(rahmen.size, radius))
    karte.alpha_composite(rahmen, (int(rand * 0.5), int(rand * 0.5)))

    # Foto (füllt das Innere, Ausschnitt mittig-oben)
    innen = (b - 2 * rand, h - 2 * rand)
    foto = Image.open(io.BytesIO(foto_bytes)).convert("RGB")
    foto = ImageOps.fit(foto, innen, Image.LANCZOS, centering=(0.5, 0.35)).convert("RGBA")
    # Unten abdunkeln für die Schrift
    schatten = Image.new("RGBA", innen, (0, 0, 0, 0))
    sd = ImageDraw.Draw(schatten)
    start = int(innen[1] * 0.58)
    for y in range(start, innen[1]):
        a = int(235 * ((y - start) / (innen[1] - start)) ** 0.9)
        sd.line([(0, y), (innen[0], y)], fill=(8, 12, 28, a))
    foto.alpha_composite(schatten)
    foto.putalpha(_maske_abgerundet(innen, radius - 14 * S))
    karte.alpha_composite(foto, (rand, rand))

    d = ImageDraw.Draw(karte)
    # Äußere Kante + innere Zierlinie
    d.rounded_rectangle([rand * 0.5, rand * 0.5, b - rand * 0.5, h - rand * 0.5], radius=radius,
                        outline=hell, width=3 * S)
    d.rounded_rectangle([rand - 4 * S, rand - 4 * S, b - rand + 4 * S, h - rand + 4 * S], radius=radius - 12 * S,
                        outline=hell, width=3 * S)
    d.rounded_rectangle([rand + 10 * S, rand + 10 * S, b - rand - 10 * S, h - rand - 10 * S],
                        radius=radius - 22 * S, outline=hell + (230,), width=3 * S)

    # Ecke oben links: Level wie bei FUT-Karten
    lx, ly = rand + 85 * S, rand + 95 * S
    d.ellipse([lx - 70 * S, ly - 70 * S, lx + 70 * S, ly + 70 * S], fill=(8, 12, 28, 200), outline=hell, width=4 * S)
    d.text((lx, ly - 10 * S), str(level), font=schrift(SCHRIFT_TITEL, 80 * S), fill=hell, anchor="mm")
    d.text((lx, ly + 45 * S), "LEVEL", font=schrift(SCHRIFT_NAME, 20 * S), fill=hell, anchor="mm")
    d.text((lx, ly + 112 * S), position, font=schrift(SCHRIFT_NAME, 44 * S), fill=(255, 255, 255),
           anchor="mm", stroke_width=3 * S, stroke_fill=(8, 12, 28))

    # Rarität oben rechts
    rf = schrift(SCHRIFT_TITEL, 26 * S)
    tb = d.textbbox((0, 0), rar, font=rf)
    rw, rh = tb[2] - tb[0] + 40 * S, 52 * S
    rx1, ry = b - rand - 30 * S, rand + 40 * S
    d.rounded_rectangle([rx1 - rw, ry, rx1, ry + rh], radius=rh / 2, fill=dunkel + (235,), outline=hell, width=3 * S)
    d.text((rx1 - rw / 2, ry + rh / 2), rar, font=rf, fill=hell, anchor="mm")

    # Wappen klein unten rechts
    wappen_einfuegen(karte, (b - rand - 95 * S, h - rand - 250 * S), 120 * S)

    # Name
    unten = h - rand
    name_txt = name.upper()
    groesse = 92
    while groesse > 40:
        nf = schrift(SCHRIFT_NAME, groesse * S)
        if d.textlength(name_txt, font=nf) <= b - 2 * rand - 200 * S:
            break
        groesse -= 4
    d.text((b / 2 - 40 * S, unten - 255 * S), name_txt, font=nf, fill=(255, 255, 255), anchor="mm",
           stroke_width=3 * S, stroke_fill=(8, 12, 28))
    d.text((b / 2 - 40 * S, unten - 190 * S), f"{titel.upper()}  ·  {POS_NAME.get(position, position)}",
           font=schrift(SCHRIFT_NAME, 30 * S), fill=hell, anchor="mm")

    # Werte-Leiste
    werte = [("SPIELE", spiele)]
    if tore is not None:
        werte.append(("TORE", tore))
    if vorlagen is not None:
        werte.append(("VORLAGEN", vorlagen))
    breite = b - 2 * rand - 120 * S
    x0 = rand + 60 * S
    y0, y1 = unten - 140 * S, unten - 45 * S
    d.rounded_rectangle([x0, y0, x0 + breite, y1], radius=22 * S, fill=(8, 12, 28, 210), outline=hell, width=3 * S)
    feld = breite / len(werte)
    for i, (beschr, wert) in enumerate(werte):
        mx = x0 + feld * (i + 0.5)
        d.text((mx, y0 + 36 * S), str(wert), font=schrift(SCHRIFT_TITEL, 44 * S), fill=hell, anchor="mm")
        d.text((mx, y0 + 76 * S), beschr, font=schrift(SCHRIFT_NAME, 20 * S), fill=(220, 225, 235), anchor="mm")
        if i:
            d.line([(x0 + feld * i, y0 + 18 * S), (x0 + feld * i, y1 - 18 * S)], fill=hell + (150,), width=2 * S)

    # Legende: zusätzliche goldene Funken
    if level >= 8:
        funken = Image.new("RGBA", (b, h), (0, 0, 0, 0))
        fd = ImageDraw.Draw(funken)
        import random
        rnd = random.Random(7)
        for _ in range(60):
            x, y = rnd.randint(rand, b - rand), rnd.choice([rnd.randint(rand, rand + 90 * S), rnd.randint(h - rand - 40 * S, h - rand)])
            r = rnd.randint(2, 5) * S
            fd.ellipse([x - r, y - r, x + r, y + r], fill=(255, 225, 150, rnd.randint(120, 230)))
        karte.alpha_composite(funken.filter(ImageFilter.GaussianBlur(1.5 * S)))

    fertig = karte.resize((B, H), Image.LANCZOS)
    hintergrund = Image.new("RGB", (B, H), (12, 19, 42))   # Discord zeigt Transparenz sonst grau
    hintergrund.paste(fertig, mask=fertig.split()[3])
    puffer = io.BytesIO()
    hintergrund.save(puffer, "JPEG", quality=92)   # Foto-Karte: JPEG ist viel kleiner als PNG
    puffer.seek(0)
    return puffer


# ==========================================
#  KADER-ÜBERSICHT (alle Karten nach Position)
# ==========================================

def kader_bild(karten, datum_text):
    """karten: Liste (position, level, name, karten_jpg_bytes). Gibt JPEG (BytesIO) zurück."""
    import bericht_bild as bb
    from aufstellung_bild import GOLD, GOLD_DUNKEL, GOLD_HELL, NAVY, NAVY_HELL, gold_text

    s = 2
    breite = 1400
    pro_reihe = 6
    abstand = 18
    kb = (breite - 2 * 60 - (pro_reihe - 1) * abstand) // pro_reihe      # Kartenbreite
    kh = int(kb * H / B)
    gruppen = [(p, sorted((k for k in karten if k[0] == p), key=lambda k: (-k[1], k[2].lower())))
               for p in ("TW", "ABW", "MF", "ST")]
    gruppen = [(p, g) for p, g in gruppen if g]

    hoehe = 300
    for _, g in gruppen:
        reihen = (len(g) + pro_reihe - 1) // pro_reihe
        hoehe += 90 + reihen * (kh + abstand) + 20
    hoehe += 80

    bild = bb._hintergrund(breite * s, hoehe * s)
    d = ImageDraw.Draw(bild)
    wappen_einfuegen(bild, (150 * s, 150 * s), 190 * s)
    gold_text(bild, (760 * s, 115 * s), "KADER", schrift(SCHRIFT_TITEL, 96 * s))
    bb._pill(d, (760 * s, 215 * s), f"{len(karten)} SPIELER  ·  STAND {datum_text}",
             schrift(SCHRIFT_NAME, 30 * s), NAVY, outline=GOLD, textfarbe=GOLD_HELL, pad=(28, 9))

    y = 300
    for pos, g in gruppen:
        # Abschnitts-Überschrift
        d.rounded_rectangle([60 * s, (y + 10) * s, (breite - 60) * s, (y + 70) * s], radius=14 * s,
                            fill=NAVY_HELL + (235,), outline=GOLD_DUNKEL, width=3 * s)
        d.text((90 * s, (y + 40) * s), f"{POS_NAME[pos]}", font=schrift(SCHRIFT_TITEL, 38 * s), fill=GOLD_HELL,
               anchor="lm")
        d.text(((breite - 90) * s, (y + 40) * s), f"{len(g)} {'SPIELER' if len(g) != 1 else 'SPIELER'}",
               font=schrift(SCHRIFT_NAME, 26 * s), fill=GOLD, anchor="rm")
        y += 90
        for i, (_, level, name, daten) in enumerate(g):
            reihe, spalte = divmod(i, pro_reihe)
            x = 60 + spalte * (kb + abstand)
            yy = y + reihe * (kh + abstand)
            try:
                karte = Image.open(io.BytesIO(daten)).convert("RGB").resize((kb * s, kh * s), Image.LANCZOS)
                bild.paste(karte, (x * s, yy * s))
            except Exception:
                d.rounded_rectangle([x * s, yy * s, (x + kb) * s, (yy + kh) * s], radius=14 * s, fill=NAVY_HELL)
                d.text(((x + kb / 2) * s, (yy + kh / 2) * s), name, font=schrift(SCHRIFT_NAME, 24 * s),
                       fill=(255, 255, 255), anchor="mm")
        y += ((len(g) + pro_reihe - 1) // pro_reihe) * (kh + abstand) + 20

    d.text((breite / 2 * s, (hoehe - 45) * s), "FC KATALONIA  ·  KARTEN WERDEN JEDEN SONNTAG AKTUALISIERT",
           font=schrift(SCHRIFT_TITEL, 20 * s), fill=GOLD_DUNKEL, anchor="mm")
    bb._rahmen(bild)
    fertig = bild.convert("RGB").resize((breite, hoehe), Image.LANCZOS)
    puffer = io.BytesIO()
    fertig.save(puffer, "JPEG", quality=90)
    puffer.seek(0)
    return puffer
