#!/usr/bin/env python3
"""
Tablero de ensayos PAES (UN solo mensaje)
-----------------------------------------
Mantiene UN unico mensaje en el canal #tablero-ensayos. Ese mensaje lleva:
  - una o mas IMAGENES con tarjetas de color (una tarjeta por ensayo, de arriba
    hacia abajo por fecha), generadas con tablero_img.py (Pillow), y
  - debajo, en el mismo mensaje, los links "Inscribirme" de cada ensayo que
    todavia no se rinde (los links no se pueden hacer clic dentro de una imagen).
Cada dia el mensaje se EDITA (se reemplazan las imagenes y el texto); nunca se
manda un mensaje nuevo para actualizar. Al cambiar el ano, el mensaje del ano
anterior queda como historial y se crea uno nuevo para el ano nuevo.

Limites de Discord: maximo 10 imagenes por mensaje (6 tarjetas por imagen, es
decir 60 ensayos) y 6000 caracteres en total de texto de embeds. Si se pasaran,
primero se dejan de dibujar los ensayos ya rendidos mas antiguos.

Usa su propio webhook (secreto DISCORD_WEBHOOK_TABLERO_URL). Estado en
tablero_state.json (id del mensaje + huella del contenido).
Pruebas: TABLERO_DRY_RUN=1 TABLERO_OUT_DIR=/tmp/out python3 tablero.py
"""
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import uuid
import urllib.request
from datetime import date, datetime

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("America/Santiago")
except Exception:
    TZ = None

EVENTS_FILE = os.environ.get("EVENTS_FILE", "events.json")
STATE_FILE = os.environ.get("TABLERO_STATE_FILE", "tablero_state.json")
WEBHOOK = os.environ.get("DISCORD_WEBHOOK_TABLERO_URL", "").strip()
ALERTAS_CANAL = os.environ.get("ALERTAS_CANAL_ID", "1521013457766322297").strip()
DRY = os.environ.get("TABLERO_DRY_RUN") == "1"
HOY_ENV = os.environ.get("TABLERO_HOY")  # solo para pruebas: YYYY-MM-DD

MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]

# Un ensayo solo entra al tablero si tiene fecha real y es un ensayo de verdad.
PALABRAS_BASURA = ("guía completa", "guia completa", "libros", "material imprescindible",
                   "pack digital", "simulacros filadd")


def hoy() -> date:
    if HOY_ENV:
        return date.fromisoformat(HOY_ENV)
    return datetime.now(TZ).date() if TZ else date.today()


def cargar(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def guardar(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def ensayos_validos(eventos, anio):
    out = []
    for ev in eventos:
        if ev.get("tipo") != "ensayo" or not ev.get("fecha") or ev.get("origen") == "scraper_demre":
            continue
        titulo = (ev.get("titulo") or "").lower()
        if any(p in titulo for p in PALABRAS_BASURA):
            continue
        try:
            f = date.fromisoformat(ev["fecha"])
        except ValueError:
            continue
        if f.year != anio:
            continue
        out.append((f, ev))
    out.sort(key=lambda x: (x[0], x[1].get("titulo", "")))
    return out


PREUS = {  # dominio -> nombre de quien organiza (solo los que verificamos)
    "uautonoma.cl": "Universidad Autónoma",
    "usm.cl": "U. Técnica Federico Santa María (USM)",
    "ugm.cl": "Universidad Gabriela Mistral (UGM)",
    "uss.cl": "Universidad San Sebastián (USS)",
    "preupdv.cl": "Preuniversitario Pedro de Valdivia",
    "uc.cl": "Pontificia Universidad Católica",
    "cpech.cl": "Cpech",
    "udec.cl": "Universidad de Concepción",
    "udp.cl": "Universidad Diego Portales",
    "unab.cl": "Universidad Andrés Bello",
    "uah.cl": "Universidad Alberto Hurtado",
}


def dominio(url):
    try:
        h = urllib.parse.urlparse(url).netloc.lower()
    except Exception:
        return ""
    return h[4:] if h.startswith("www.") else h


def organizador(ev):
    d = dominio(ev.get("link", ""))
    for k, v in PREUS.items():
        if d == k or d.endswith("." + k):
            return v
    return None


def titulo_limpio(t):
    t = t.split(":")[0].strip() if ":" in t and len(t) > 60 else t
    t = t.replace("...", "").replace("…", "").strip(" |-")
    return t[:200]


def es_gratis(ev):
    txt = (ev.get("titulo", "") + " " + ev.get("link", "")).lower()
    if ev.get("costo"):
        return ev["costo"]
    return "Gratis" if ("gratis" in txt or "gratuit" in txt) else None


def fecha_larga(f):
    dias = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    return f"{dias[f.weekday()]} {f.day} de {MESES_LARGO[f.month - 1]} de {f.year}"


MESES_LARGO = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
               "septiembre", "octubre", "noviembre", "diciembre"]



MAX_IMAGENES = 10
POR_PAGINA = 6
MAX_TEXTO = 3800
DIAS_CORTO = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]


def fecha_corta(f):
    return f"{DIAS_CORTO[f.weekday()]} {f.day} {MESES[f.month - 1]} {f.year}"


def datos_tarjeta(f, ev, hoy_):
    dias = (f - hoy_).days
    if dias < 0:
        clave, estado = "pasado", "Rendido"
    elif dias == 0:
        clave, estado = "hoy", "HOY"
    elif dias <= 7:
        clave, estado = "pronto", f"En {dias} día{'s' if dias != 1 else ''}"
    else:
        clave, estado = "proximo", f"En {dias} días"
    return {
        "clave": clave, "estado": estado,
        "titulo": titulo_limpio(ev["titulo"]),
        "organiza": organizador(ev) or "Por confirmar",
        "fecha": fecha_corta(f),
        "hora": (ev["hora"] + " hrs") if ev.get("hora") else "Hora por confirmar",
        "modalidad": ev.get("modalidad") or "Por confirmar",
        "fecha_corta": f"{DIAS_CORTO[f.weekday()]} {f.day} {MESES[f.month - 1]}",
        "lugar": ev.get("sede") or ("Presencial · sede por confirmar" if ev.get("modalidad") == "Presencial"
                                    else (ev.get("modalidad") or "Lugar por confirmar")),
        "pie": "Fuente: " + (dominio(ev.get("link", "")) or "sin enlace")
               + ("" if dias < 0 else f" · revisado {hoy_.day} {MESES[hoy_.month - 1]}"),
    }


def texto_links(lista, hoy_):
    lineas = []
    for f, ev in lista:
        if f < hoy_ or not ev.get("link"):
            continue
        t = titulo_limpio(ev["titulo"]).replace("[", "(").replace("]", ")")
        lineas.append(f"`{f.day:02d} {MESES[f.month - 1]}` [{t}]({ev.get('link_inscripcion') or ev['link']})")
    out, total = [], 0
    for l in lineas:
        if total + len(l) + 1 > MAX_TEXTO:
            out.append("… y más ensayos: revisa las tarjetas de arriba.")
            break
        out.append(l); total += len(l) + 1
    return "\n".join(out) if out else "No hay ensayos próximos con fecha confirmada por ahora."


COLOR_BORDE = {"proximo": 0x2A8A55, "pronto": 0xD97D1E, "hoy": 0xD4AF37, "pasado": 0x6B7280}
MAX_TARJETAS = 10  # 10 archivos por mensaje; con boton son 3 componentes c/u (limite 40)


def armar(lista, h):
    from tablero_img import tarjeta_v4
    proximos = [(f, ev) for f, ev in lista if f >= h]
    pasados = [(f, ev) for f, ev in lista if f < h]
    elegidos = proximos[:MAX_TARJETAS]
    sobran = len(proximos) - len(elegidos)
    libres = MAX_TARJETAS - len(elegidos)
    if libres > 0:
        elegidos = pasados[-libres:] + elegidos
    archivos, inner = [], []
    for f, ev in elegidos:
        c = datos_tarjeta(f, ev, h)
        n = f"ensayo_{len(archivos) + 1}.png"
        archivos.append((n, tarjeta_v4(c)))
        inner.append({"type": 12, "items": [{"media": {"url": "attachment://" + n}}]})
        if f >= h and ev.get("link"):
            etiqueta = ("Inscribirme · " + c["titulo"])[:80]
            inner.append({"type": 1, "components": [{"type": 2, "style": 5, "label": etiqueta, "url": ev.get("link_inscripcion") or ev["link"]}]})
    cab = (f"# 📅 Tablero de ensayos PAES {h.year}\n-# Se actualiza solo cada día · verde próximo · naranja esta semana"
           f" · dorado hoy · gris rendido · revisado {h.day} {MESES[h.month - 1]}")
    if sobran > 0:
        cab += f"\n-# Hay {sobran} ensayo(s) más adelante que aún no caben; aparecerán al pasar los primeros."
    if not elegidos:
        cab += "\nNo hay ensayos con fecha confirmada por ahora."
    comps = [{"type": 17, "accent_color": 0x5865F2,
              "components": [{"type": 10, "content": cab}, {"type": 14, "divider": True, "spacing": 1}] + inner}]
    return {"flags": 32768, "components": comps}, archivos


def huella(payload, archivos):
    m = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode())
    for n, b in archivos:
        m.update(n.encode()); m.update(b)
    return m.hexdigest()


def multipart(payload, archivos):
    payload = dict(payload, allowed_mentions={"parse": []},
                   attachments=[{"id": i, "filename": n} for i, (n, _) in enumerate(archivos)])
    bnd = uuid.uuid4().hex
    partes = [f'--{bnd}\r\nContent-Disposition: form-data; name="payload_json"\r\n'
              f'Content-Type: application/json\r\n\r\n'.encode()
              + json.dumps(payload, ensure_ascii=False).encode() + b"\r\n"]
    for i, (n, b) in enumerate(archivos):
        partes.append(f'--{bnd}\r\nContent-Disposition: form-data; name="files[{i}]"; filename="{n}"\r\n'
                      f'Content-Type: image/png\r\n\r\n'.encode() + b + b"\r\n")
    partes.append(f"--{bnd}--\r\n".encode())
    return b"".join(partes), f"multipart/form-data; boundary={bnd}"


def enviar(method, url, payload, archivos):
    if DRY:
        print(f"[dry-run] {method} {len(archivos)} imagen(es), {len(json.dumps(payload))} chars de texto")
        return {"id": "dry-run"}
    data, ctype = multipart(payload, archivos)
    for _ in range(4):
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": ctype, "User-Agent": "paes-x-tablero"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read()
                return json.loads(body) if body else {}
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(float(e.headers.get("Retry-After", "2")) + 0.5)
                continue
            if e.code == 404 and method == "PATCH":
                return {"_missing": True}
            raise
    raise RuntimeError("Discord rate limit persistente")


def base():
    return WEBHOOK.split("?")[0].rstrip("/")


def avisar(texto: str) -> None:
    """Avisa en el canal privado del staff que el tablero no pudo actualizarse."""
    print(f"AVISO: {texto}", file=sys.stderr)
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not token or not ALERTAS_CANAL:
        print("AVISO: sin DISCORD_TOKEN o sin canal de alertas; queda solo en el log.", file=sys.stderr)
        return
    cuerpo = json.dumps({"content": texto[:1900], "allowed_mentions": {"parse": []}}).encode()
    req = urllib.request.Request(
        f"https://discord.com/api/v10/channels/{ALERTAS_CANAL}/messages",
        data=cuerpo, method="POST",
        headers={"Authorization": f"Bot {token}", "Content-Type": "application/json",
                 "User-Agent": "paes-x-tablero"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            r.read()
        print("Aviso enviado al canal del staff.")
    except Exception as e:  # el error del tablero ya quedo en el log igual
        print(f"AVISO: no se pudo mandar el aviso al staff: {e}", file=sys.stderr)


def borrar(mensaje_id: str) -> bool:
    """Borra un mensaje publicado por este webhook. True si quedo borrado."""
    if DRY:
        print(f"[dry-run] DELETE mensaje {mensaje_id}")
        return True
    req = urllib.request.Request(f"{base()}/messages/{mensaje_id}", method="DELETE",
                                 headers={"User-Agent": "paes-x-tablero"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            r.read()
        print(f"Tablero anterior borrado ({mensaje_id}).")
        return True
    except urllib.error.HTTPError as e:
        if e.code == 404:  # ya no existia: cuenta como hecho
            print(f"El tablero anterior ({mensaje_id}) ya no existia.")
            return True
        print(f"ERROR al borrar el tablero anterior ({mensaje_id}): {e.code} {e.read()[:200]!r}", file=sys.stderr)
        return False
    except Exception as e:
        print(f"ERROR al borrar el tablero anterior ({mensaje_id}): {e}", file=sys.stderr)
        return False


def main():
    if not WEBHOOK and not DRY:
        print("AVISO: falta DISCORD_WEBHOOK_TABLERO_URL; el tablero no hace nada.")
        return 0
    h = hoy()
    eventos = cargar(EVENTS_FILE, {}).get("eventos", [])
    lista = ensayos_validos(eventos, h.year)
    estado = cargar(STATE_FILE, {})
    if estado.get("anio") != h.year:
        # Un tablero por ano: se publica el del ano nuevo y se borra el anterior,
        # para que no quede un tablero muerto arriba del nuevo.
        anterior = estado.get("mensaje")
        if anterior and not borrar(anterior):
            avisar(f"⚠️ Tablero de ensayos: no pude borrar el tablero del año {estado.get('anio')} "
                   f"({anterior}). Publiqué el nuevo igual; ese mensaje viejo hay que borrarlo a mano.")
        estado = {"anio": h.year, "mensaje": None, "huella": None}
    payload, archivos = armar(lista, h)
    out = os.environ.get("TABLERO_OUT_DIR")
    if out:
        os.makedirs(out, exist_ok=True)
        for n, b in archivos:
            open(os.path.join(out, n), "wb").write(b)
    hf = huella(payload, archivos)
    if estado.get("mensaje") and estado.get("huella") == hf:
        print(f"Sin cambios. Ensayos en el tablero: {len(lista)}.")
        return 0
    if estado.get("mensaje"):
        r = enviar("PATCH", f"{base()}/messages/{estado['mensaje']}?with_components=true", payload, archivos)
        if r.get("_missing"):
            # El mensaje guardado ya no existe: NO se publica a ciegas.
            avisar(f"⚠️ Tablero de ensayos: el mensaje guardado ({estado['mensaje']}) ya no existe, "
                   "así que hoy no se actualizó nada. No publiqué uno nuevo para no duplicar el tablero. "
                   "Si hay que republicarlo: borrar el id en tablero_state.json y correr el workflow a mano.")
            return 1
        print("Mensaje editado.")
    else:
        estado["mensaje"] = enviar("POST", base() + "?wait=true&with_components=true", payload, archivos)["id"]
        print("Mensaje publicado.")
    estado["huella"] = hf
    if not DRY:
        guardar(STATE_FILE, estado)
    print(f"Listo. Ensayos en el tablero: {len(lista)}. Imágenes: {len(archivos)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
