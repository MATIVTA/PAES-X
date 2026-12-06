"""Renderiza el tablero de ensayos como imagen(es) PNG con tarjetas de color
(relleno completo, no solo borde). Requiere Pillow (pip install pillow).
Solo dibuja texto (sin emojis) para que se vea igual en cualquier maquina."""
import io
import os

from PIL import Image, ImageDraw, ImageFont

W = 1000
MARGEN = 28
CARD_H = 206
GAP = 18
HEADER_H = 110
POR_PAGINA = 6

FONT_DIRS = ["/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/truetype/liberation",
             "/usr/share/fonts/dejavu", "/Library/Fonts", "C:/Windows/Fonts"]


def fuente(bold, size):
    nombres = (["DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "arialbd.ttf"] if bold
               else ["DejaVuSans.ttf", "LiberationSans-Regular.ttf", "arial.ttf"])
    for d in FONT_DIRS:
        for n in nombres:
            p = os.path.join(d, n)
            if os.path.exists(p):
                return ImageFont.truetype(p, size)
    return ImageFont.load_default()


FONDO = (32, 34, 37)
COLORES = {  # estado -> (relleno, relleno oscuro para franja inferior)
    "proximo": ((39, 137, 84), (30, 105, 66)),
    "pronto": ((214, 124, 30), (168, 96, 22)),
    "hoy": ((212, 170, 20), (165, 132, 14)),
    "pasado": ((84, 90, 99), (64, 69, 76)),
    "porconfirmar": ((86, 98, 190), (66, 76, 150)),
}
BLANCO = (255, 255, 255)
SUAVE = (232, 238, 235)


def recortar(draw, texto, fnt, ancho):
    if draw.textlength(texto, font=fnt) <= ancho:
        return texto
    while texto and draw.textlength(texto + "…", font=fnt) > ancho:
        texto = texto[:-1]
    return texto.rstrip() + "…"


def tarjeta(draw, y, c):
    """c: dict titulo, organiza, fecha, hora, modalidad, costo, estado, clave"""
    fill, dark = COLORES[c["clave"]]
    x0, x1 = MARGEN, W - MARGEN
    draw.rounded_rectangle([x0, y, x1, y + CARD_H], radius=22, fill=fill)
    # franja inferior mas oscura con fuente y estado
    draw.rounded_rectangle([x0, y + CARD_H - 42, x1, y + CARD_H], radius=22, fill=dark)
    draw.rectangle([x0, y + CARD_H - 42, x1, y + CARD_H - 28], fill=dark)
    izq = x0 + 26
    col_der = x0 + 610
    f_t, f_n, f_s, f_b = fuente(True, 31), fuente(False, 24), fuente(False, 21), fuente(True, 22)
    ancho_t = x1 - izq - 190
    for tam in (31, 28, 25, 22):
        f_t = fuente(True, tam)
        if draw.textlength(c["titulo"], font=f_t) <= ancho_t:
            break
    draw.text((izq, y + 16), recortar(draw, c["titulo"], f_t, ancho_t), font=f_t, fill=BLANCO)
    draw.text((izq, y + 62), recortar(draw, c["organiza"], f_n, col_der - izq - 20), font=f_n, fill=SUAVE)
    draw.text((izq, y + 98), "Fecha: " + c["fecha"], font=f_n, fill=BLANCO)
    # columna derecha
    draw.text((col_der, y + 62), "Modalidad: " + c["modalidad"], font=f_n, fill=BLANCO)
    draw.text((col_der, y + 98), "Hora: " + c["hora"], font=f_n, fill=BLANCO)
    draw.text((col_der, y + 134), "Costo: " + (c.get("costo") or "Por confirmar"), font=f_n, fill=BLANCO)
    # estado (pill arriba a la derecha)
    est = c["estado"]
    tw = draw.textlength(est, font=f_b)
    px1 = x1 - 22
    px0 = px1 - tw - 36
    draw.rounded_rectangle([px0, y + 16, px1, y + 54], radius=19, fill=(255, 255, 255))
    draw.text((px0 + 18, y + 22), est, font=f_b, fill=dark)
    draw.text((izq, y + CARD_H - 33), c["pie"], font=f_s, fill=SUAVE)


def encabezado(draw, titulo, sub):
    draw.text((MARGEN, 26), titulo, font=fuente(True, 40), fill=BLANCO)
    draw.text((MARGEN, 76), sub, font=fuente(False, 22), fill=(170, 176, 184))


def render(cards, titulo, sub, pagina=None, total=None):
    n = len(cards)
    h = HEADER_H + n * (CARD_H + GAP) + 10
    img = Image.new("RGB", (W, h), FONDO)
    d = ImageDraw.Draw(img)
    sub2 = sub if not total or total == 1 else f"{sub}  ·  parte {pagina} de {total}"
    encabezado(d, titulo, sub2)
    y = HEADER_H
    for c in cards:
        tarjeta(d, y, c)
        y += CARD_H + GAP
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def paginas(cards, titulo, sub, por_pagina=POR_PAGINA):
    trozos = [cards[i:i + por_pagina] for i in range(0, len(cards), por_pagina)] or [[]]
    return [render(t, titulo, sub, i + 1, len(trozos)) for i, t in enumerate(trozos)]


# ---- v4: tarjeta individual (layout del boceto del usuario) ----
CW, CH = 920, 200


def envolver(d, texto, fnt, ancho, max_lin=2):
    pal, lins, act = texto.split(), [], ""
    for p in pal:
        t = (act + " " + p).strip()
        if d.textlength(t, font=fnt) <= ancho:
            act = t
        else:
            lins.append(act); act = p
    lins.append(act)
    if len(lins) > max_lin:
        lins = lins[:max_lin]; lins[-1] = recortar(d, lins[-1] + " ...", fnt, ancho)
    return lins


def tarjeta_v4(c):
    """PNG RGBA de una tarjeta: titulo grande arriba; abajo izq lugar y hora, divisor, abajo der organizador."""
    fill, dark = COLORES[c["clave"]]
    img = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, CW - 1, CH - 1], radius=24, fill=fill, outline=dark, width=4)
    f_b = fuente(True, 20)
    est = c["fecha_corta"] + " · " + c["estado"].lower() if c["clave"] != "pasado" else c["fecha_corta"] + " · rendido"
    tw = d.textlength(est, font=f_b)
    px1 = CW - 22
    px0 = px1 - tw - 30
    d.rounded_rectangle([px0, 18, px1, 54], radius=18, fill=(255, 255, 255))
    d.text((px0 + 15, 24), est, font=f_b, fill=dark)
    f_t = fuente(True, 34)
    lins = envolver(d, c["titulo"], f_t, px0 - 30 - 20, 2)
    y = 16 if len(lins) == 2 else 24
    for l in lins:
        d.text((30, y), l, font=f_t, fill=BLANCO)
        y += 42
    f_n, f_s = fuente(False, 25), fuente(True, 25)
    mid = 500
    d.text((30, 112), recortar(d, c["lugar"], f_n, mid - 50), font=f_n, fill=BLANCO)
    d.text((30, 152), c["hora"], font=f_s, fill=BLANCO)
    d.rounded_rectangle([mid, 108, mid + 4, CH - 22], radius=2, fill=BLANCO)
    d.text((mid + 28, 100), "Organiza", font=fuente(False, 20), fill=SUAVE)
    org = envolver(d, c["organiza"], f_s, CW - mid - 28 - 24, 2)
    yy = 126
    for l in org:
        d.text((mid + 28, yy), l, font=f_s, fill=BLANCO)
        yy += 30
    b = io.BytesIO()
    img.save(b, "PNG", optimize=True)
    return b.getvalue()
