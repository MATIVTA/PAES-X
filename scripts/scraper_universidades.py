#!/usr/bin/env python3
"""
Scraper de páginas de ensayos/eventos universitarios
-------------------------------------------------------
Revisa cada página de PAGINAS_A_VIGILAR (más las descubiertas por sitemaps)
y publica en events.json TODOS los ensayos con fecha futura que encuentre,
TODO automático: no hace falta que nadie revise ni confirme nada a mano.

Reglas:
- Lee fechas en varios formatos ("5 de septiembre", "5 sep", "05/09/2026",
  listas "25, 26 y 27 de noviembre", rangos "5 al 7 de septiembre", con o sin
  año). En una página de ensayo, CADA fecha futura se publica como su propio
  evento (una U que hace 3 ensayos al año genera 3 eventos).
- Los rangos cortos (7 días o menos, "25 al 27 de noviembre") se publican día
  por día; un rango largo (vigencia de un formulario) solo aporta su inicio.
  Una fecha numérica marcada como "fecha término" NO es un evento: se omite.
- Si la única fecha es un PLAZO de inscripción ("inscríbete hasta el X"), se
  publica como inscripción/cierre de plazo, NO como la fecha del ensayo.
- Extrae la hora ("a las 9:30", "desde las 09:00", "09:00 hrs") cuando la
  página la muestra, y el link de inscripción real (formulario) cuando existe.
- Páginas con JS o con bloqueo anti-bot: reintenta con Chromium headless
  (si está instalado) y luego con un lector público de páginas. Si ninguna
  vía logra leer una fecha clara, no se publica nada de esa página.
- Descubrimiento amplio: revisa los sitemaps de los dominios vigilados y
  adopta páginas nuevas de ensayos (URL con "ensayo"/"simulacro") que tengan
  una fecha futura verificable; las guarda en discovered_pages.json.
- Si una página cambia la fecha de un ensayo futuro, reemplaza el evento
  viejo. Los eventos ya pasados NUNCA se borran solos.

Sin fecha clara -> no se publica nada: preferible no avisar a avisar mal.
No abre Issues en GitHub. Pruebas: SCRAPER_HOY=YYYY-MM-DD y
SCRAPER_OFFLINE_DIR=<carpeta con <sha1(url)>.html>.
"""

import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("America/Santiago")
except Exception:
    TZ = None


def hoy_santiago() -> date:
    """La "hoy" de Chile. SCRAPER_HOY la fija en pruebas (YYYY-MM-DD)."""
    fija = os.environ.get("SCRAPER_HOY", "").strip()
    if fija:
        return date.fromisoformat(fija)
    try:
        if TZ:
            return datetime.now(TZ).date()
    except Exception:
        pass
    return date.today()

EVENTS_FILE = os.environ.get("EVENTS_FILE", "events.json")

HEADERS_HTTP = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-CL,es;q=0.9",
}

# Semillas curadas: instituciones que ya sabemos que hacen ensayos PAES
# gratuitos. "titulo" es el nombre limpio para Discord; "link_inscripcion"
# (opcional) es el formulario/portal real de inscripción cuando la página
# informativa no lo enlaza.
PAGINAS_A_VIGILAR = [
    {"nombre": "Santo Tomás - Ensayo PAES", "titulo": "Ensayo PAES Santo Tomás",
     "url": "https://ensayo.santotomas.cl/", "tipo": "ensayo"},
    {"nombre": "UC - Ensayos PAES", "titulo": "Ensayo PAES UC",
     "url": "https://admision.uc.cl/informacion-para/futuro-estudiante-de-pregrado/ensayos-paes-uc/", "tipo": "ensayo"},
    {"nombre": "U. Autónoma - Ensayo PAES", "titulo": "Ensayo PAES Universidad Autónoma",
     "url": "https://admision.uautonoma.cl/ensayo-paes-gratuito/", "tipo": "ensayo"},
    {"nombre": "USM - Ensayo PAES", "titulo": "Ensayo PAES USM",
     "url": "https://usm.cl/eventos/ensayo-paes/", "tipo": "ensayo",
     "link_inscripcion": "https://ensayo.usm.cl"},
    {"nombre": "UAH - Ven y conócenos", "titulo": "UAH — Actividades para postulantes",
     "url": "https://admision.uahurtado.cl/ven-y-conocenos/", "tipo": "generico"},
    {"nombre": "U. San Sebastián - Ensayo PAES presencial", "titulo": "Ensayo PAES Universidad San Sebastián",
     "url": "https://preuniversitario.uss.cl/ensayo-presencial", "tipo": "ensayo"},
    {"nombre": "U. San Sebastián - Ensayo PAES online", "titulo": "Ensayo PAES online Universidad San Sebastián",
     "url": "https://preuniversitario.uss.cl/ensayo-online", "tipo": "ensayo"},
    {"nombre": "UNAB + PDV - Ensayo Masivo PAES", "titulo": "Ensayo Masivo PAES UNAB + PDV",
     "url": "https://explora.unab.cl/ensayo-masivo-paes-unab-pdv-2026-inscribete-aqui-y-preparate-con-un-ensayo-presencial-y-gratuito/", "tipo": "ensayo"},
    {"nombre": "UdeC - Ensayo PAES", "titulo": "Ensayo PAES UdeC",
     "url": "https://admision.udec.cl/ensayo-paes-udec/", "tipo": "ensayo"},
    {"nombre": "UDP - Ensayo PAES", "titulo": "Ensayo PAES UDP",
     "url": "https://admision.udp.cl/preparate-y-simula-con-el-ensayo-paes-udp-2026/", "tipo": "ensayo"},
]

PAGINAS_DESCUBIERTAS_FILE = os.environ.get("PAGINAS_DESCUBIERTAS_FILE", "discovered_pages.json")

PALABRAS_NO_EVENTO = (
    "descargable", "descargar", "pdf", "banco de preguntas",
    "simulador online", "simulacros en línea", "simulacros en linea",
    "ensayo online gratis", "practica online", "práctica online",
    "ranking", "pack digital", "guía completa", "guia completa",
    "material imprescindible", "resumen", "resúmenes", "resumenes",
    "libro", "libros", "comunidad", "foro",
)
DOMINIOS_NO_EVENTO = ("skool.com", "psulibros.com", "librospaes.com")
# Páginas agregadoras (archivos de etiqueta/categoría): mezclan fechas de
# muchos posts y no son un evento.
PATRONES_URL_ARCHIVO = ("/tag/", "/tags/", "/category/", "/categoria/", "/author/", "/page/")


def dominio_de(url: str) -> str:
    try:
        netloc = urllib.parse.urlparse(url).netloc.lower()
    except ValueError:
        return url
    return netloc[4:] if netloc.startswith("www.") else netloc


def es_contenido_no_evento(titulo: str, url: str = "") -> bool:
    titulo_low = (titulo or "").lower()
    if any(p in titulo_low for p in PALABRAS_NO_EVENTO):
        return True
    if url:
        dominio = dominio_de(url)
        if any(dom in dominio for dom in DOMINIOS_NO_EVENTO):
            return True
        path = urllib.parse.urlparse(url).path.lower()
        if any(pat in path for pat in PATRONES_URL_ARCHIVO):
            return True
    return False


def cargar_paginas_a_revisar() -> list:
    """Semillas curadas + páginas descubiertas (sitemaps), sin duplicar URLs
    ni dominios (una página por dominio, la primera)."""
    paginas = list(PAGINAS_A_VIGILAR)
    urls_ya_incluidas = {p["url"] for p in paginas}
    dominios_ya_incluidos = {dominio_de(p["url"]) for p in paginas}

    if os.path.exists(PAGINAS_DESCUBIERTAS_FILE):
        try:
            with open(PAGINAS_DESCUBIERTAS_FILE, "r", encoding="utf-8") as f:
                descubiertas = json.load(f)
        except (json.JSONDecodeError, OSError):
            descubiertas = []
        for d in descubiertas:
            titulo_d = d.get("titulo") or ""
            url_d = d.get("url") or ""
            if es_contenido_no_evento(titulo_d, url_d):
                continue
            if not url_d or url_d in urls_ya_incluidas:
                continue
            dominio = dominio_de(url_d)
            if dominio in dominios_ya_incluidos:
                continue
            paginas.append({
                "nombre": titulo_d or url_d,
                "titulo": titulo_d or url_d,
                "url": url_d,
                "tipo": "ensayo",
            })
            urls_ya_incluidas.add(url_d)
            dominios_ya_incluidos.add(dominio)

    return paginas


# ---------- Extracción de fechas ----------

MESES = {
    "enero": 1, "ene": 1,
    "febrero": 2, "feb": 2,
    "marzo": 3, "mar": 3,
    "abril": 4, "abr": 4,
    "mayo": 5, "may": 5,
    "junio": 6, "jun": 6,
    "julio": 7, "jul": 7,
    "agosto": 8, "ago": 8,
    "septiembre": 9, "setiembre": 9, "sep": 9, "set": 9,
    "octubre": 10, "oct": 10,
    "noviembre": 11, "nov": 11,
    "diciembre": 12, "dic": 12,
}
_RE_MESES = "|".join(sorted(MESES, key=len, reverse=True))
# Rango "5 al 7 de septiembre" (también "5 a 7 de septiembre").
RE_FECHA_RANGO = re.compile(
    r"\b(\d{1,2})\s+(?:al|a)\s+(\d{1,2})\s+(?:de\s+)?(" + _RE_MESES + r")(?:\s+(?:de\s+)?(\d{4}))?\b",
    re.IGNORECASE,
)
# Lista "25, 26 y 27 de noviembre" / "26 y 27 de septiembre".
RE_FECHA_LISTA = re.compile(
    r"\b((?:\d{1,2}\s*,\s*)*\d{1,2})\s*y\s*(\d{1,2})\s+(?:de\s+)?(" + _RE_MESES + r")(?:\s+(?:de\s+)?(\d{4}))?\b",
    re.IGNORECASE,
)
RE_FECHA_TEXTO = re.compile(
    r"\b(\d{1,2})(?:º|°)?\s*(?:de\s+)?(" + _RE_MESES + r")(?:\s+(?:de\s+)?(\d{4}))?\b",
    re.IGNORECASE,
)
RE_FECHA_NUM = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b")
# "Fecha término: 17/10/2026" marca el fin de la vigencia de un formulario,
# NO un evento. Si la fecha numérica viene precedida por "término"/"tÃ©rmino"
# se descarta (las fechas reales del evento aparecen además en texto).
RE_NUM_TERMINO = re.compile(r"(?:t[eé]rmino|termino|hasta)\s*[:.]?\s*$", re.IGNORECASE)
RE_TAG = re.compile(r"<[^>]+>")

RE_ETIQUETA_METADATO = re.compile(
    r"(?:^|[\s>])(fecha|publicado|actualizado|publicaci[oó]n)\s*[:.]?\s*$", re.IGNORECASE)

PALABRAS_CLAVE = ("ensayo", "simulacro")
VENTANA_CONTEXTO = 150
MAX_DIAS_RANGO = 7  # rangos más largos son vigencias de formulario, no eventos


def _tiene_palabra_clave(texto: str) -> bool:
    t = (texto or "").lower()
    return any(p in t for p in PALABRAS_CLAVE)


def inferir_anio(mes: int, dia: int, hoy: date):
    """Sin año explícito: se usa el año actual si la fecha aún no pasa; si ya
    pasó, se descarta (evita fechas fantasma del próximo año a partir de
    anuncios viejos)."""
    try:
        f = date(hoy.year, mes, dia)
    except ValueError:
        return None
    return hoy.year if f >= hoy else None


def _cerca_de_palabra_clave(texto_lower: str, ini: int, fin: int) -> bool:
    ventana = texto_lower[max(0, ini - VENTANA_CONTEXTO): fin + VENTANA_CONTEXTO]
    return any(p in ventana for p in PALABRAS_CLAVE)


RE_PLAZO_INSCRIPCION = re.compile(
    r"\b(hasta el|antes del?|último\s+d[ií]a|(?:se\s+)?cierra|vence|"
    r"fecha\s+l[ií]mite|tope|fin\s+de\s+inscripci[oó]n)\b",
    re.IGNORECASE,
)
RE_FECHA_DEL_EVENTO = re.compile(
    r"\b(se\s+realiza|realizar[áa]|se\s+rendir|se\s+rinde|rendir[áa]s|"
    r"el ensayo (?:es|ser[áa]|se har[áa])|tendr[áa] lugar|se har[áa]|"
    r"fecha del ensayo|fecha\s+de\s+rendici[oó]n)\b",
    re.IGNORECASE,
)
RE_TIPO_CIERRE = re.compile(r"\b(cierra|vence|fecha\s+l[ií]mite|tope)\b", re.IGNORECASE)


def contexto_sugiere_plazo(texto: str, ini: int, fin: int) -> bool:
    ventana = texto[max(0, ini - 30): fin + 20]
    if not RE_PLAZO_INSCRIPCION.search(ventana):
        return False
    if RE_FECHA_DEL_EVENTO.search(ventana):
        return False
    return True


def extraer_fechas_candidatas(texto: str, titulo: str = "", url: str = "",
                              hoy: date = None) -> list:
    """Todas las fechas FUTURAS mencionadas en la página. Si la página es de
    un ensayo (título o URL lo dicen), TODAS sus fechas cuentan. Devuelve
    (fecha, contexto, ini, fin) ordenado por fecha."""
    hoy = hoy or date.today()
    texto_lower = texto.lower()
    es_pagina_ensayo = _tiene_palabra_clave(titulo) or _tiene_palabra_clave(url)
    candidatas = {}

    def _agregar(f: date, ini: int, fin: int) -> None:
        if f < hoy:
            return
        if RE_ETIQUETA_METADATO.search(texto[max(0, ini - 30): ini]):
            return  # "Fecha 30 de sep..." = metadato del artículo, no el ensayo
        candidatas.setdefault(
            f, (texto[max(0, ini - 40): fin + 40].strip(), ini, fin)
        )

    # Listas primero: "25, 26 y 27 de noviembre" -> cada día.
    for m in RE_FECHA_LISTA.finditer(texto):
        dias = [int(d) for d in re.findall(r"\d{1,2}", m.group(1))] + [int(m.group(2))]
        mes = MESES[m.group(3).lower()]
        anio = int(m.group(4)) if m.group(4) else inferir_anio(mes, dias[-1], hoy)
        if anio is None:
            continue
        for dia in dias[:8]:
            try:
                _agregar(date(anio, mes, dia), m.start(), m.end())
            except ValueError:
                continue

    # Rangos: "5 al 7 de septiembre" -> cada día si el rango es corto (un
    # evento de varias jornadas); si es largo (vigencia de formulario), solo
    # el día de inicio.
    for m in RE_FECHA_RANGO.finditer(texto):
        dia1, dia2 = int(m.group(1)), int(m.group(2))
        mes = MESES[m.group(3).lower()]
        anio = int(m.group(4)) if m.group(4) else inferir_anio(mes, dia1, hoy)
        if anio is None:
            continue
        try:
            f1 = date(anio, mes, dia1)
        except ValueError:
            continue
        try:
            f2 = date(anio, mes, dia2) if dia2 > dia1 else date(anio, mes + 1, dia2)
        except ValueError:
            try:
                f2 = date(anio + 1, 1, dia2)
            except ValueError:
                f2 = f1
        span = (f2 - f1).days
        if 0 < span <= MAX_DIAS_RANGO:
            for i in range(span + 1):
                _agregar(f1 + timedelta(days=i), m.start(), m.end())
        else:
            _agregar(f1, m.start(), m.end())

    for m in RE_FECHA_TEXTO.finditer(texto):
        dia = int(m.group(1))
        mes = MESES[m.group(2).lower()]
        anio = int(m.group(3)) if m.group(3) else inferir_anio(mes, dia, hoy)
        if anio is None:
            continue
        try:
            f = date(anio, mes, dia)
        except ValueError:
            continue
        if es_pagina_ensayo or _cerca_de_palabra_clave(texto_lower, m.start(), m.end()):
            _agregar(f, m.start(), m.end())

    for m in RE_FECHA_NUM.finditer(texto):
        if RE_ETIQUETA_METADATO.search(texto[max(0, m.start() - 30): m.start()]):
            continue  # "Fecha: 16/05/2026" = metadato; la fecha real va en texto
        if RE_NUM_TERMINO.search(texto[max(0, m.start() - 30): m.start()]):
            continue  # fin de vigencia de un formulario, no el evento
        dia, mes, anio = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            f = date(anio, mes, dia)
        except ValueError:
            continue
        if es_pagina_ensayo or _cerca_de_palabra_clave(texto_lower, m.start(), m.end()):
            _agregar(f, m.start(), m.end())

    return sorted((f, ctx, ini, fin) for f, (ctx, ini, fin) in candidatas.items())


def _elegir_candidata(candidatas: list, texto: str):
    """Para páginas genéricas (una sola fecha): prefiere las enmarcadas como
    fecha del evento y, entre ellas, la más próxima."""
    como_evento = [
        c for c in candidatas
        if not contexto_sugiere_plazo(texto, c[2], c[3])
    ]
    fuente = como_evento or candidatas
    return min(fuente, key=lambda c: c[0])


# ---------- Descarga (varias vías) y limpieza ----------

OFFLINE_DIR = os.environ.get("SCRAPER_OFFLINE_DIR", "").strip()
MIN_TEXTO_UTIL = 400  # menos que esto suele ser una carcasa JS sin contenido


def _limpiar_html(crudo: str) -> str:
    crudo = re.sub(r"(?is)<(script|style).*?</\1>", "", crudo)
    texto = RE_TAG.sub(" ", crudo)
    return re.sub(r"[ \t]+", " ", texto).strip()


def _parece_carcasa_js(texto: str, crudo: str) -> bool:
    if len(texto) >= MIN_TEXTO_UTIL:
        return False
    pistas = ("loading", "bailout_to_client_side_rendering", "enable javascript",
              "javascript is required", "__next_f", "id=\"root\"", "id=\"app\"")
    base = (texto + " " + crudo[:3000]).lower()
    return any(p in base for p in pistas) or len(texto) < 120


def _descargar_stdlib(url: str):
    req = urllib.request.Request(url, headers=HEADERS_HTTP)
    with urllib.request.urlopen(req, timeout=25) as resp:
        crudo = resp.read().decode("utf-8", errors="replace")
    return _limpiar_html(crudo), crudo, False


def _descargar_playwright(url: str):
    """Chromium headless para páginas que son una carcasa JS (SPA). Solo se
    usa si playwright está instalado (el workflow lo instala)."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        navegador = p.chromium.launch()
        try:
            ctx = navegador.new_context(user_agent=HEADERS_HTTP["User-Agent"], locale="es-CL")
            pagina = ctx.new_page()
            resp = pagina.goto(url, timeout=45000)
            if resp is not None and resp.status >= 400:
                raise urllib.error.URLError(f"HTTP {resp.status}")
            pagina.wait_for_timeout(6000)
            texto = pagina.inner_text("body")
            crudo = pagina.content()
        finally:
            navegador.close()
    return re.sub(r"[ \t]+", " ", texto).strip(), crudo, False


def _descargar_lector(url: str):
    """Lector público (r.jina.ai) como última vía para páginas que bloquean
    el tráfico de datacenter (403). Devuelve Markdown."""
    req = urllib.request.Request("https://r.jina.ai/" + url, headers=HEADERS_HTTP)
    with urllib.request.urlopen(req, timeout=40) as resp:
        md = resp.read().decode("utf-8", errors="replace")
    md = re.sub(r"(?m)^\s*(Title:|URL Source:|Markdown Content:).*$", " ", md)
    texto = re.sub(r"\[([^\]]*)\]\((https?://[^)]+)\)", r"\1", md)  # links md -> texto
    texto = re.sub(r"[#*`>]+", " ", texto)
    return re.sub(r"[ \t]+", " ", texto).strip(), md, True


def descargar_pagina(url: str):
    """Devuelve (texto_plano, crudo, es_markdown, via). Prueba en orden:
    fixture local (pruebas), descarga directa, Chromium headless si la
    página es una carcasa JS o falta, y lector público como última vía.
    Lanza URLError si ninguna vía entrega texto útil."""
    if OFFLINE_DIR:
        clave = hashlib.sha1(url.encode()).hexdigest()
        ruta = os.path.join(OFFLINE_DIR, clave + ".html")
        if os.path.exists(ruta):
            with open(ruta, "r", encoding="utf-8", errors="replace") as f:
                crudo = f.read()
            return _limpiar_html(crudo), crudo, False, "fixture"
        raise urllib.error.URLError("sin fixture para esta URL (modo offline)")

    errores = []
    try:
        texto, crudo, es_md = _descargar_stdlib(url)
        if not _parece_carcasa_js(texto, crudo):
            return texto, crudo, es_md, "directa"
        errores.append("carcasa JS")
    except Exception as e:  # URLError, TimeoutError, HTTP 403...
        errores.append(str(e))
        texto = ""

    try:
        texto, crudo, es_md = _descargar_playwright(url)
        if not _parece_carcasa_js(texto, crudo):
            return texto, crudo, es_md, "chromium"
        errores.append("chromium: carcasa JS")
    except Exception as e:
        errores.append(f"chromium: {e}")

    try:
        texto, crudo, es_md = _descargar_lector(url)
        if len(texto) >= 120:
            return texto, crudo, es_md, "lector"
        errores.append("lector: texto muy corto")
    except Exception as e:
        errores.append(f"lector: {e}")

    raise urllib.error.URLError("sin texto útil (" + " | ".join(errores)[:200] + ")")


# ---------- Hora y link de inscripción ----------

# "a las 9:30", "desde las 09:00", "a partir de las 8:30".
RE_HORA_FUERTE = re.compile(
    r"(?:a\s+las|desde\s+las|a\s+partir\s+de\s+las)\s+(\d{1,2})[:.](\d{2})",
    re.IGNORECASE,
)
# "09:00 hrs", "9:30 horas".
RE_HORA_SIMPLE = re.compile(r"\b(\d{1,2})[:.](\d{2})\s*(?:hrs|horas)\b", re.IGNORECASE)


RE_HORA_EXCLUIR = re.compile(
    r"descarga|respuesta|clavijero|resultado|t[eé]rmino|termino|cierre|hasta|fin\b",
    re.IGNORECASE,
)


def _horas_fuertes(texto: str) -> list:
    """Horas "a las/desde las/a partir de las HH:MM" que NO se refieren a la
    descarga de respuestas, resultados o cierre (eso no es la hora del
    ensayo). Devuelve las horas como 'HH:MM'."""
    out = []
    for m in RE_HORA_FUERTE.finditer(texto):
        alrededor = texto[max(0, m.start() - 60): m.end() + 60]
        if RE_HORA_EXCLUIR.search(alrededor):
            continue
        out.append(f"{int(m.group(1)):02d}:{m.group(2)}")
    return out


def extraer_hora(texto: str, ini: int = None, fin: int = None) -> str:
    """La hora del evento, solo cuando la página la muestra clara:
    1) la más temprana "a las/desde las/a partir de las HH:MM" cerca de la
       fecha (la apertura/acreditación es a la que hay que llegar);
    2) igual, en toda la página;
    3) una hora "HH:MM hrs" solo si es la ÚNICA distinta de la página
       (varias = itinerario ambiguo -> sin hora, mejor que una mala)."""
    if ini is not None:
        candidatas = _horas_fuertes(texto[max(0, ini - 400): fin + 400])
        if candidatas:
            return min(candidatas)
    candidatas = _horas_fuertes(texto)
    if candidatas:
        return min(candidatas)
    distintas = {f"{int(a):02d}:{b}" for a, b in RE_HORA_SIMPLE.findall(texto)}
    if len(distintas) == 1:
        return distintas.pop()
    return None


DOMINIOS_FORMULARIO = (
    "forms.cloud.microsoft", "forms.office.com", "forms.gle",
    "docs.google.com/forms", "typeform.com", "jotform",
    "salesforce-sites.com", "surveymonkey.com", "eventbrite",
)
RE_HREF_INSCRIPCION = re.compile(r"inscri|registr|postula|reserva|formulario", re.IGNORECASE)
RE_ANCLA_HTML = re.compile(r'(?is)<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>')


def _enlaces_de(crudo: str, es_markdown: bool, url_base: str) -> list:
    """(url, texto_del_enlace) desde HTML o Markdown, absolutos."""
    enlaces = []
    if es_markdown:
        for texto_a, href in re.findall(r"\[([^\]]*)\]\((https?://[^)]+)\)", crudo):
            enlaces.append((href.strip(), texto_a.strip()))
    else:
        for href, texto_a in RE_ANCLA_HTML.findall(crudo):
            href = urllib.parse.urljoin(url_base, href.strip())
            if href.startswith("http"):
                enlaces.append((href, RE_TAG.sub(" ", texto_a).strip()))
    return enlaces


RE_LINK_EXCLUIR = re.compile(
    r"admisi[oó]n directa|admision-directa|matr[ií]cula|carrera|simulador|"
    r"postulacion|traspaso|gratuidad|beca", re.IGNORECASE)


def elegir_link_inscripcion(crudo: str, es_markdown: bool, url: str):
    """El link de inscripción real al ENSAYO: un enlace cuyo texto o URL dice
    inscripción/registro/reserva (nunca un ancla de la misma página, nunca
    postulación a carreras/admisión directa). Entre varios, prefiere un
    formulario conocido."""
    base = urllib.parse.urldefrag(url)[0].rstrip("/")
    mejor_form, mejor_texto = None, None
    for href, texto_a in _enlaces_de(crudo, es_markdown, url):
        href_limpio = urllib.parse.urldefrag(href)[0]
        if href_limpio.rstrip("/") == base:
            continue  # ancla o variante de la misma página
        if "wp-json" in href_limpio or "oembed" in href_limpio:
            continue
        conjunto = href_limpio + " " + texto_a
        if RE_LINK_EXCLUIR.search(conjunto):
            continue
        if not (RE_HREF_INSCRIPCION.search(href_limpio) or RE_HREF_INSCRIPCION.search(texto_a)):
            continue
        if any(d in dominio_de(href_limpio) for d in DOMINIOS_FORMULARIO):
            mejor_form = mejor_form or href_limpio
        else:
            mejor_texto = mejor_texto or href_limpio
    return mejor_form or mejor_texto


def detectar_modalidad(texto: str, ini: int, fin: int) -> str:
    ventana = texto[max(0, ini - VENTANA_CONTEXTO): fin + VENTANA_CONTEXTO].lower()
    tiene_presencial = "presencial" in ventana
    tiene_online = "online" in ventana or "virtual" in ventana
    if tiene_presencial and tiene_online:
        return "Presencial y online"
    if tiene_presencial:
        return "Presencial"
    if tiene_online:
        return "Online"
    return ""


# ---------- events.json ----------

def cargar_events(path: str) -> dict:
    if not os.path.exists(path):
        return {"eventos": []}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def guardar_events(path: str, data: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def slug(texto: str) -> str:
    texto = texto.lower()
    texto = re.sub(r"[^a-z0-9]+", "-", texto)
    return texto.strip("-")[:60]


def evento_ya_existe(titulo_pagina: str, fecha: date, eventos: list) -> bool:
    clave = slug(titulo_pagina)
    for ev in eventos:
        if ev.get("fecha") == fecha.isoformat() and clave in (ev.get("id") or ""):
            return True
    return False


# ---------- Descubrimiento amplio por sitemaps ----------

# Dominios sin página de ensayo vigente hoy; si publican una, su sitemap la
# delata y se adopta automáticamente (Cpech hoy no tiene página de ensayos).
DOMINIOS_EXTRA_SITEMAP = ["https://www.cpech.cl/", "https://www.preupdv.cl/"]
MAX_NUEVAS_POR_CORRIDA = 8
RE_URL_ENSAYO = re.compile(r"ensayo|simulacro", re.IGNORECASE)
RE_SUBSITEMA_UTIL = re.compile(r"post|page|event|news|noticia|agenda", re.IGNORECASE)


def _urls_sitemap(url_sitemap: str, profundidad: int = 0) -> list:
    """URLs <loc> de un sitemap; si es un índice, baja a los sub-sitemaps de
    posts/páginas/eventos (máx. 6). Devuelve [] si no se puede leer."""
    try:
        req = urllib.request.Request(url_sitemap, headers=HEADERS_HTTP)
        with urllib.request.urlopen(req, timeout=15) as resp:
            crudo = resp.read().decode("utf-8", errors="replace")
    except Exception:
        return []
    locs = re.findall(r"<loc>\s*([^<]+?)\s*</loc>", crudo)
    subs = [l for l in locs if l.lower().endswith(".xml")]
    if not subs:
        return [l for l in locs if l.startswith("http")]
    urls = []
    utiles = [s for s in subs if RE_SUBSITEMA_UTIL.search(s)][:6]
    for sub in utiles:
        urls.extend(_urls_sitemap(sub, profundidad + 1))
    return urls


def _titulo_de(crudo: str, es_markdown: bool, url: str) -> str:
    if es_markdown:
        m = re.search(r"(?m)^#\s+(.+)$", crudo)
        if m:
            return m.group(1).strip()
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", crudo)
    titulo = RE_TAG.sub(" ", m.group(1)).strip() if m else ""
    titulo = re.split(r"\s+[|–—]\s+", titulo)[0].strip()
    return titulo.replace("...", "").replace("…", "").strip(" |-") or url


def descubrir_paginas_nuevas(paginas_conocidas: list, hoy: date) -> int:
    """Revisa los sitemaps de los dominios vigilados (y DOMINIOS_EXTRA_SITEMAP)
    y adopta páginas de ensayos aún no vigiladas que tengan una fecha futura
    verificable en su propio contenido. Las guarda en discovered_pages.json.
    Sin fecha verificable -> no se adopta ni se publica nada."""
    if OFFLINE_DIR:
        return 0
    try:
        conocidas = cargar_events(PAGINAS_DESCUBIERTAS_FILE) if False else None
        if os.path.exists(PAGINAS_DESCUBIERTAS_FILE):
            with open(PAGINAS_DESCUBIERTAS_FILE, "r", encoding="utf-8") as f:
                descubiertas = json.load(f)
        else:
            descubiertas = []
    except (json.JSONDecodeError, OSError):
        descubiertas = []

    urls_conocidas = {p["url"] for p in paginas_conocidas} | {d.get("url") for d in descubiertas}
    dominios = sorted({dominio_de(p["url"]) for p in paginas_conocidas}
                      | {dominio_de(u) for u in DOMINIOS_EXTRA_SITEMAP})

    candidatas = []
    for dominio in dominios:
        for nombre_sm in ("wp-sitemap.xml", "sitemap_index.xml", "sitemap.xml"):
            urls = _urls_sitemap(f"https://{dominio}/{nombre_sm}")
            if urls:
                for u in urls:
                    if RE_URL_ENSAYO.search(urllib.parse.urlparse(u).path):
                        candidatas.append(u)
                break

    agregadas = 0
    for u in candidatas:
        if agregadas >= MAX_NUEVAS_POR_CORRIDA:
            break
        if u in urls_conocidas or es_contenido_no_evento("", u):
            continue
        try:
            texto, crudo, es_md, via = descargar_pagina(u)
        except (urllib.error.URLError, TimeoutError):
            continue
        titulo = _titulo_de(crudo, es_md, u)
        if es_contenido_no_evento(titulo, u):
            continue
        if not (_tiene_palabra_clave(titulo) or _tiene_palabra_clave(u)):
            continue
        if not extraer_fechas_candidatas(texto, titulo, u, hoy):
            continue  # sin fecha futura verificable: no se adopta
        descubiertas.append({"url": u, "titulo": titulo})
        urls_conocidas.add(u)
        agregadas += 1
        print(f"Descubierta por sitemap: {u} (\"{titulo}\", vía {via})")

    if agregadas:
        with open(PAGINAS_DESCUBIERTAS_FILE, "w", encoding="utf-8") as f:
            json.dump(descubiertas, f, ensure_ascii=False, indent=2)
            f.write("\n")
    return agregadas


# ---------- Main ----------

def _eventos_deseados(pagina: dict, texto: str, candidatas: list):
    """Lista de (fecha, tipo, contexto, ini, fin) a publicar para la página.
    Página de ensayo: CADA fecha futura enmarcada como evento. Si solo hay
    plazos, el más próximo como inscripción. Página genérica: una sola, la
    más confiable."""
    tipo = pagina.get("tipo", "generico")
    if tipo == "generico":
        f, ctx, ini, fin = _elegir_candidata(candidatas, texto)
        es_plazo = contexto_sugiere_plazo(texto, ini, fin)
        tipo_r = ("cierre_plazo" if RE_TIPO_CIERRE.search(ctx) else "inscripcion") if es_plazo else tipo
        return [(f, tipo_r, ctx, ini, fin, es_plazo)]
    evento = [c for c in candidatas if not contexto_sugiere_plazo(texto, c[2], c[3])]
    if evento:
        return [(f, tipo, ctx, ini, fin, False) for f, ctx, ini, fin in evento]
    f, ctx, ini, fin = min(candidatas, key=lambda c: c[0])
    tipo_r = "cierre_plazo" if RE_TIPO_CIERRE.search(ctx) else "inscripcion"
    return [(f, tipo_r, ctx, ini, fin, True)]


def main() -> int:
    data = cargar_events(EVENTS_FILE)
    eventos = data.setdefault("eventos", [])
    hoy = hoy_santiago()
    cambios = False

    # Limpieza global (solo lo de origen scraper_universidades): eventos de
    # contenido que no es evento, y eventos sin fecha de versiones viejas.
    antes = len(eventos)
    eventos[:] = [
        e for e in eventos
        if e.get("origen") != "scraper_universidades"
        or (e.get("fecha")
            and not es_contenido_no_evento(e.get("titulo") or "", e.get("link") or ""))
    ]
    if len(eventos) != antes:
        print(f"Limpieza: se eliminaron {antes - len(eventos)} eventos viejos (sin fecha clara o de contenido no-PAES).")
        cambios = True

    semillas = list(PAGINAS_A_VIGILAR)
    descubiertas_nuevas = descubrir_paginas_nuevas(semillas, hoy)
    if descubiertas_nuevas:
        cambios = True
    paginas = cargar_paginas_a_revisar()
    overrides = {p["url"]: p.get("link_inscripcion") for p in semillas if p.get("link_inscripcion")}

    agregados = actualizados = 0

    for pagina in paginas:
        nombre = pagina["nombre"]
        titulo_limpio = (pagina.get("titulo") or nombre).replace("...", "").replace("…", "").strip(" |-")
        url = pagina["url"]
        try:
            texto, crudo, es_md, via = descargar_pagina(url)
        except (urllib.error.URLError, TimeoutError) as e:
            print(f"AVISO: no se pudo revisar '{nombre}' ({url}): {e}", file=sys.stderr)
            continue

        candidatas = extraer_fechas_candidatas(texto, titulo_limpio, url, hoy)
        if not candidatas:
            print(f"Sin fecha clara en '{nombre}' (vía {via}) — no se publica nada.")
            continue

        deseados = _eventos_deseados(pagina, texto, candidatas)
        link_ins = overrides.get(url) or elegir_link_inscripcion(crudo, es_md, url)
        prefijo_auto = f"auto-{slug(titulo_limpio)}-"
        fechas_deseadas = {f.isoformat() for f, *_ in deseados}

        # Si un ensayo FUTURO ya publicado desapareció de la página (fecha
        # movida o leída mal antes), se reemplaza. Los pasados no se tocan.
        quitados = 0
        for e in list(eventos):
            eid = e.get("id") or ""
            if not eid.startswith(prefijo_auto):
                continue
            try:
                f_ev = date.fromisoformat(e.get("fecha") or "")
            except ValueError:
                continue
            if f_ev >= hoy and e.get("fecha") not in fechas_deseadas:
                eventos.remove(e)
                quitados += 1
        if quitados:
            print(f"Reemplazo en '{nombre}': {quitados} evento(s) futuros con fecha que ya no aparece.")

        for f, tipo_r, ctx, ini, fin, es_plazo in deseados:
            nuevo_id = f"{prefijo_auto}{f.isoformat()}"
            existente = next((e for e in eventos if (e.get("id") or "") == nuevo_id), None)
            if existente is None and evento_ya_existe(titulo_limpio, f, eventos):
                existente = next((e for e in eventos
                                  if e.get("fecha") == f.isoformat()
                                  and slug(titulo_limpio) in (e.get("id") or "")), None)
            if existente is not None:
                # Rellenar solo campos vacíos; nunca pisar datos existentes.
                if link_ins and not existente.get("link_inscripcion"):
                    existente["link_inscripcion"] = link_ins
                    actualizados += 1
                    cambios = True
                    print(f"Completado link de inscripción: {nuevo_id}")
                continue
            evento_nuevo = {
                "id": nuevo_id,
                "tipo": tipo_r,
                "titulo": titulo_limpio,
                "fecha": f.isoformat(),
                "hora": extraer_hora(texto, ini, fin),
                "link": url,
                "origen": "scraper_universidades",
            }
            if link_ins:
                evento_nuevo["link_inscripcion"] = link_ins
            modalidad = detectar_modalidad(texto, ini, fin)
            if modalidad:
                evento_nuevo["modalidad"] = modalidad
            if es_plazo:
                evento_nuevo["notas"] = (
                    "La página lo anuncia como plazo de inscripción, no como la "
                    "fecha del ensayo (la fecha del ensayo no aparece en la página)."
                )
            eventos.append(evento_nuevo)
            agregados += 1
            cambios = True
            print(f"Agregado automáticamente: {nuevo_id} hora={evento_nuevo['hora']} (vía {via})")

    if cambios:
        guardar_events(EVENTS_FILE, data)

    print(f"Listo. Agregados: {agregados}. Actualizados: {actualizados}. "
          f"Páginas descubiertas: {descubiertas_nuevas}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
