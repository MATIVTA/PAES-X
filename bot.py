#!/usr/bin/env python3
"""
PAES X - Bot de avisos automáticos para el canal #eventos-paes
----------------------------------------------------------------
Este script:
1. Lee events.json (la lista de eventos PAES).
2. Detecta eventos nuevos (nunca anunciados) y publica un anuncio
   inmediato el mismo día en que se agregan, sin esperar a la cuenta
   regresiva (útil cuando hay cupos limitados).
3. Calcula si HOY corresponde publicar un recordatorio de cuenta
   regresiva para algún evento, según su tipo y avisos_dias.
4. Genera un embed distinto según el tipo de evento y la cercanía.
5. Lo publica en Discord vía Webhook.
6. Registra en sent_log.json lo que ya se envió, para no repetirlo.

No requiere librerías externas (solo la librería estándar de Python),
para que el workflow de GitHub Actions no tenga que instalar nada.
"""

import json
import os
import sys
import urllib.parse
import urllib.request
import urllib.error
from datetime import date, datetime, timedelta

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("America/Santiago")
except Exception:
    TZ = None

EVENTS_FILE = "events.json"
LOG_FILE = "sent_log.json"
HITOS_STATE_FILE = "hitos_state.json"

# IDs de canales para que las menciones sean clickeables de verdad en Discord.
# Formato real de mención de canal: <#ID>. Cambia estos IDs si mueves los canales.
CANAL_GENERAL_ID = 1520940545868828735
CANAL_METAS_ID = 1520940547991273492
CANAL_EVENTOS_ID = 1520940540093272065
CANAL_ANUNCIOS_ID = 1520940538055102527

# Segundo webhook: los hitos del calendario DEMRE también se publican en
# #anuncios, con el mismo formato de contenedor que el resto de los avisos
# del servidor. Si la variable no existe (por ejemplo en una prueba local),
# el bot sigue funcionando y solo se salta esa publicación.
ANUNCIOS_WEBHOOK_ENV = "DISCORD_WEBHOOK_URL_ANUNCIOS"
HITO_ACCENT = 15548997  # rojo suave, el mismo del aviso fijo de #anuncios
ENLACE_EVENTOS = (
    f"https://discord.com/channels/1520940076614553650/{CANAL_EVENTOS_ID}"
)

# Reglas de anticipación por defecto si un evento no define "avisos_dias"
DEFAULTS_POR_TIPO = {
    "ensayo": [14, 7, 3, 1, 0],
    "inscripcion": [7, 3, 1, 0],
    "resultados": [0],
    "cierre_plazo": [3, 1, 0],
    "generico": [7, 3, 1, 0],
}

# El anuncio inmediato de "evento nuevo" solo se publica si al evento le
# quedan como máximo estos días. Si agregas un evento con más anticipación
# que esto (ej. algo a 5 meses), el bot NO lo anuncia todavía: espera y lo
# publicará automáticamente el día en que el evento entre en esta ventana,
# sin que tengas que hacer nada. Ajusta este número si quieres otra ventana.
UMBRAL_ANUNCIO_INMEDIATO_DIAS = 25

# ---------- Filtro de contenido no-PAES (defensa de último momento) ----------
# El scraper de universidades ya filtra antes de escribir events.json, pero el
# bot corre ANTES que él cada día (12:00 vs 16:45 UTC) y no escribe events.json.
# Si por cualquier razón queda una página suelta convertida en evento (una
# noticia, un ranking, una tienda, una comunidad), este filtro la descarta AQUÍ
# para que nunca llegue a Discord.
PALABRAS_NO_EVENTO = (
    "descargable", "descargar", "pdf", "banco de preguntas",
    "simulador online", "simulacros en línea", "simulacros en linea",
    "ensayo online gratis", "practica online", "práctica online",
    "ranking", "pack digital", "guía completa", "guia completa",
    "material imprescindible", "resumen", "resúmenes", "resumenes",
    "libro", "libros", "comunidad", "foro",
)
# Dominios de tiendas/comunidades/portales de resúmenes que jamás son un
# evento con fecha, pase lo que pase con el título que les hayan puesto.
DOMINIOS_NO_EVENTO = ("skool.com", "psulibros.com", "librospaes.com")


def dominio_de(url: str) -> str:
    try:
        netloc = urllib.parse.urlparse(url).netloc.lower()
    except ValueError:
        return url
    return netloc[4:] if netloc.startswith("www.") else netloc


def es_contenido_no_evento(titulo: str, url: str = "") -> bool:
    """True si el evento es en realidad un recurso o contenido (PDF, ranking,
    tienda, comunidad, blog) disfrazado de evento. En ese caso NO se publica."""
    titulo_low = (titulo or "").lower()
    if any(p in titulo_low for p in PALABRAS_NO_EVENTO):
        return True
    if url:
        dominio = dominio_de(url)
        if any(dom in dominio for dom in DOMINIOS_NO_EVENTO):
            return True
    return False


EMOJI_TIPO = {
    "ensayo": "📝",
    "inscripcion": "📋",
    "resultados": "📊",
    "cierre_plazo": "⏰",
    "generico": "📌",
}

# Colores de la barra lateral del embed, decimal (hex -> decimal)
COLOR_TIPO = {
    "ensayo": 8141549,       # azul
    "inscripcion": 3066993,  # verde
    "resultados": 10181046,  # morado
    "cierre_plazo": 15158332,  # rojo
    "generico": 9807270,     # gris
}
COLOR_NUEVO = 15844367  # dorado, para destacar el anuncio de evento nuevo

CIERRE_COMUNIDAD = (
    f"Cuéntennos en <#{CANAL_GENERAL_ID}> o en <#{CANAL_METAS_ID}> cómo les fue."
)
CIERRE_MOTIVACIONAL = "**PAES X** — Tu esfuerzo de hoy es tu cupo de mañana. 💪"
CIERRE_ACCION = "No dejes todo para el último momento, organízate desde ya. 🚀"
CIERRE_URGENCIA = "⚠️ **No te quedes fuera.** Revisa que todo esté en orden."

FOOTER = {"text": "PAES X • Tu esfuerzo de hoy es tu cupo de mañana."}


MESES_ES = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]


def fecha_larga(fecha_evento: date) -> str:
    """Ej: 22 de julio de 2026"""
    return f"{fecha_evento.day} de {MESES_ES[fecha_evento.month - 1]} de {fecha_evento.year}"


def hoy() -> date:
    if TZ:
        return datetime.now(TZ).date()
    return date.today()


def dias_texto(dias: int) -> str:
    if dias == 0:
        return "hoy"
    if dias == 1:
        return "mañana"
    return f"en {dias} días"


def campos_evento(evento: dict) -> list:
    fecha_raw = evento.get("fecha")
    if fecha_raw:
        fields = [
            {"name": "📅 Fecha", "value": fecha_larga(date.fromisoformat(fecha_raw)), "inline": True}
        ]
    else:
        fields = [{"name": "📅 Fecha", "value": "Por confirmar", "inline": True}]
    if (evento.get("hora") or "").strip():
        fields.append({"name": "🕐 Hora", "value": evento["hora"], "inline": True})
    if (evento.get("modalidad") or "").strip():
        fields.append({"name": "📍 Modalidad", "value": evento["modalidad"], "inline": True})
    if (evento.get("notas") or "").strip():
        fields.append({"name": "🗒️ Notas", "value": evento["notas"], "inline": False})
    return fields


def construir_embed(evento: dict, titulo_embed: str, cuerpo: str, cierre: str,
                     color: int, link_texto: str = "Revisa aquí") -> dict:
    link = evento["link"]
    descripcion = f"{cuerpo}\n\n🔗 [{link_texto}]({link})\n\n{cierre}"
    return {
        "title": titulo_embed,
        "url": link,  # hace que el título del embed también sea clickeable
        "description": descripcion,
        "color": color,
        "fields": campos_evento(evento),
        "footer": FOOTER,
    }


# ---------- Plantillas por tipo de evento ----------

def msg_ensayo(evento: dict, dias: int) -> dict:
    titulo = evento["titulo"]
    color = COLOR_TIPO["ensayo"]
    fecha_evento = date.fromisoformat(evento["fecha"])
    fecha_txt = fecha_larga(fecha_evento)

    if dias == 0:
        titulo_embed = f"📝 ¡Hoy rindes el {titulo}!"
        cuerpo = (
            "Hoy es el gran día. Ya hiciste tu preparación — ahora toca confiar "
            "en ti mismo y dar lo mejor. Lleva tus materiales y llega con tiempo."
        )
        cierre = CIERRE_COMUNIDAD
    elif dias == 1:
        titulo_embed = f"📝 Mañana rindes el {titulo}"
        cuerpo = (
            f"Mañana, **{fecha_txt}**, es el día. Aprovecha hoy para un último "
            "repaso liviano, descansar bien y dejar todo listo para mañana."
        )
        cierre = CIERRE_MOTIVACIONAL
    elif dias <= 7:
        titulo_embed = f"📝 {titulo} — {dias_texto(dias)}"
        cuerpo = (
            f"El **{fecha_txt}** rindes el {titulo}. Buen momento para reforzar "
            "tus puntos más débiles con un repaso enfocado, sin agobiarte."
        )
        cierre = CIERRE_MOTIVACIONAL
    else:
        titulo_embed = f"📝 {titulo} — {dias_texto(dias)}"
        cuerpo = (
            f"El **{fecha_txt}** se realiza el {titulo}. Todavía tienes tiempo "
            "de sobra para armar un plan de estudio ordenado y llegar preparado."
        )
        cierre = CIERRE_MOTIVACIONAL

    return construir_embed(evento, titulo_embed, cuerpo, cierre, color, "Revisa aquí")


def msg_inscripcion(evento: dict, dias: int) -> dict:
    titulo = evento["titulo"]
    color = COLOR_TIPO["inscripcion"]
    fecha_evento = date.fromisoformat(evento["fecha"])
    fecha_txt = fecha_larga(fecha_evento)

    if dias == 0:
        titulo_embed = f"📋 ¡Último día para {titulo}!"
        cuerpo = (
            f"Hoy, **{fecha_txt}**, es el último día para inscribirte. Si todavía "
            "no lo haces, este es el momento — después de hoy ya no vas a poder."
        )
        cierre = CIERRE_URGENCIA
    elif dias == 1:
        titulo_embed = f"📋 Mañana cierra: {titulo}"
        cuerpo = (
            f"Mañana, **{fecha_txt}**, cierra la inscripción. Revisa que tengas "
            "todos tus documentos listos para no quedarte fuera por algo evitable."
        )
        cierre = CIERRE_URGENCIA
    else:
        titulo_embed = f"📋 {titulo} — {dias_texto(dias)}"
        cuerpo = (
            f"Puedes inscribirte hasta el **{fecha_txt}**. Te dejamos el link "
            "para que lo hagas con tiempo y sin apuro."
        )
        cierre = CIERRE_ACCION

    return construir_embed(evento, titulo_embed, cuerpo, cierre, color, "Inscríbete aquí")


def msg_resultados(evento: dict, dias: int) -> dict:
    titulo = evento["titulo"]
    color = COLOR_TIPO["resultados"]
    fecha_evento = date.fromisoformat(evento["fecha"])
    fecha_txt = fecha_larga(fecha_evento)
    titulo_embed = f"📊 ¡Ya están disponibles los {titulo}!"
    cuerpo = (
        f"Se publicaron hoy, **{fecha_txt}**. Es un buen momento para revisar "
        "cómo te fue, identificar qué reforzar y seguir avanzando en tu preparación."
    )

    return construir_embed(evento, titulo_embed, cuerpo, CIERRE_COMUNIDAD, color, "Consulta tus resultados aquí")


def msg_cierre_plazo(evento: dict, dias: int) -> dict:
    titulo = evento["titulo"]
    color = COLOR_TIPO["cierre_plazo"]
    fecha_evento = date.fromisoformat(evento["fecha"])
    fecha_txt = fecha_larga(fecha_evento)

    if dias == 0:
        titulo_embed = f"⏰ ¡Hoy vence el plazo de {titulo}!"
        cuerpo = (
            f"Hoy, **{fecha_txt}**, vence el plazo. Es tu última oportunidad — "
            "si te falta algún trámite, complétalo ahora."
        )
    elif dias == 1:
        titulo_embed = f"⏰ Mañana vence: {titulo}"
        cuerpo = (
            f"Mañana, **{fecha_txt}**, vence el plazo. Queda muy poco tiempo, "
            "verifica que no te falte nada."
        )
    else:
        titulo_embed = f"⏰ {titulo} — {dias_texto(dias)}"
        cuerpo = (
            f"El plazo vence el **{fecha_txt}**. Ve organizando lo que "
            "necesites para no dejarlo para el último momento."
        )

    return construir_embed(evento, titulo_embed, cuerpo, CIERRE_URGENCIA, color, "Revisa aquí")


def msg_generico(evento: dict, dias: int) -> dict:
    titulo = evento["titulo"]
    color = COLOR_TIPO["generico"]
    fecha_evento = date.fromisoformat(evento["fecha"])
    fecha_txt = fecha_larga(fecha_evento)
    titulo_embed = f"📌 {titulo} — {dias_texto(dias)}"
    cuerpo = f"Este evento se realiza el **{fecha_txt}**. Aquí tienes los detalles."

    return construir_embed(evento, titulo_embed, cuerpo, CIERRE_MOTIVACIONAL, color, "Revisa aquí")


def frase_plazo(dias_restantes: int) -> str:
    if dias_restantes < 0:
        return "el plazo ya pasó"
    if dias_restantes == 0:
        return "es **hoy**"
    if dias_restantes == 1:
        return "es **mañana**"
    return f"quedan **{dias_restantes} días**"


def msg_nuevo(evento: dict) -> dict:
    """Embed que se publica el MISMO día en que un evento se agrega
    a events.json (si está dentro de la ventana de anuncio inmediato).
    Da contexto explícito de la fecha y el estado real del plazo,
    para que no se preste a confusión (ej. que un 'cierre de inscripción'
    no se lea como si ya hubiera cerrado)."""
    titulo = evento["titulo"]
    tipo = evento.get("tipo", "generico")
    fecha_evento = date.fromisoformat(evento["fecha"])
    fecha_txt = fecha_larga(fecha_evento)
    dias_restantes = (fecha_evento - hoy()).days
    plazo = frase_plazo(dias_restantes)

    titulo_embed = f"🆕 Nuevo en la agenda — {titulo}"

    if tipo == "inscripcion":
        cuerpo = (
            f"Ya puedes inscribirte. El plazo cierra el **{fecha_txt}** "
            f"({plazo} para hacerlo) — todavía no se ha cerrado."
        )
    elif tipo == "cierre_plazo":
        cuerpo = (
            f"Este es el plazo límite de este trámite: **{fecha_txt}**. "
            f"**Aún no se cierra** — {plazo}."
        )
    elif tipo == "ensayo":
        cuerpo = f"Se agregó un nuevo ensayo a la agenda. Se rinde el **{fecha_txt}** ({plazo})."
    elif tipo == "resultados":
        cuerpo = f"Ya está agendada la publicación de resultados para el **{fecha_txt}** ({plazo})."
    else:
        cuerpo = f"Se agregó un nuevo evento a la agenda, programado para el **{fecha_txt}** ({plazo})."

    if tipo in ("ensayo", "inscripcion"):
        cuerpo += (
            "\n\n⚠️ Los cupos suelen ser limitados y se agotan rápido — "
            "no esperes a último momento para inscribirte."
        )

    return construir_embed(evento, titulo_embed, cuerpo, CIERRE_ACCION, COLOR_NUEVO, "Inscríbete/Revisa aquí")


def msg_pendiente(evento: dict) -> dict:
    """Embed para un evento con "fecha por confirmar". Los scrapers ya NO
    crean este tipo de evento (prefieren no publicar nada a publicar una
    fecha incierta o pedir revisión manual); este embed queda solo para
    eventos que quedaron así en events.json antes de ese cambio."""
    titulo = evento["titulo"]
    tipo = evento.get("tipo", "generico")
    etiqueta = {
        "ensayo": "Ensayo",
        "inscripcion": "Inscripción",
        "resultados": "Resultados",
        "cierre_plazo": "Plazo",
    }.get(tipo, "Evento")
    emoji = EMOJI_TIPO.get(tipo, "🔎")
    titulo_embed = f"{emoji} {etiqueta} detectado — {titulo} (fecha por confirmar)"
    cuerpo = (
        f"Encontramos indicios de un próximo **{titulo}**, pero no pudimos "
        "leer la fecha exacta automáticamente (la página no la indica con "
        "claridad, o tiene más de una fecha mencionada). Entra al link para "
        "confirmar cuándo es."
    )
    return construir_embed(evento, titulo_embed, cuerpo, CIERRE_ACCION, COLOR_NUEVO, "Revisa la fecha aquí")


CONSTRUCTORES = {
    "ensayo": msg_ensayo,
    "inscripcion": msg_inscripcion,
    "resultados": msg_resultados,
    "cierre_plazo": msg_cierre_plazo,
    "generico": msg_generico,
}


def construir_mensaje(evento: dict, dias: int) -> dict:
    tipo = evento.get("tipo", "generico")
    fn = CONSTRUCTORES.get(tipo, msg_generico)
    return fn(evento, dias)


def url_webhook(url: str, con_componentes: bool = False) -> str:
    """Los mensajes con Components V2 necesitan ?with_components=true."""
    if not con_componentes or "with_components" in url:
        return url
    separador = "&" if "?" in url else "?"
    return f"{url}{separador}with_components=true"


def enviar_payload(payload: dict, variable: str, con_componentes: bool = False,
                   metodo: str = "POST", esperar: bool = False, mensaje_id: str = ""):
    """Manda un payload al webhook de la variable indicada.

    Devuelve el JSON de la respuesta cuando esperar=True (solo POST con
    ?wait=true); en cualquier otro caso devuelve None.
    """
    webhook_url = os.environ.get(variable)
    if not webhook_url:
        print(f"ERROR: falta la variable de entorno {variable}", file=sys.stderr)
        sys.exit(1)

    # El id del mensaje va en la ruta y la query (with_components, wait) al
    # final: /webhooks/<id>/<token>/messages/<mensaje_id>?with_components=true
    destino = webhook_url.rstrip("/")
    if mensaje_id:
        destino += f"/messages/{mensaje_id}"
    if con_componentes and "with_components" not in destino:
        destino += ("&" if "?" in destino else "?") + "with_components=true"
    if esperar:
        destino += ("&" if "?" in destino else "?") + "wait=true"

    cuerpo = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        destino,
        data=cuerpo,
        headers={
            "Content-Type": "application/json",
            # Discord/Cloudflare bloquea el User-Agent por defecto de urllib
            # (error 1010). Con un User-Agent de navegador normal funciona.
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
        },
        method=metodo,
    )
    try:
        with urllib.request.urlopen(req) as resp:
            datos = resp.read()
            if esperar and datos:
                try:
                    return json.loads(datos.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    return None
            return None
    except urllib.error.HTTPError as e:
        print(f"ERROR al enviar a Discord: {e.code} {e.read()}", file=sys.stderr)
        raise


def enviar_webhook(embed: dict) -> None:
    enviar_payload({"embeds": [embed]}, "DISCORD_WEBHOOK_URL")


# ---------- Hitos: aviso corto también en #anuncios ----------

def es_hito(evento: dict) -> bool:
    """¿Este evento merece además un aviso propio en #anuncios?

    El campo "hito" de events.json manda siempre (true o false). Si no está,
    se publican solos los dos días que no se pueden pasar por alto: la
    publicación de puntajes y el cierre de las postulaciones. Cualquier otro
    hito se marca a mano con "hito": true.
    """
    marca = evento.get("hito")
    if marca is True:
        return True
    if marca is False:
        return False

    tipo = evento.get("tipo", "")
    titulo = (evento.get("titulo") or "").lower().strip()
    # Publicación de puntajes: "Resultados de Puntajes...". Las etapas de
    # verificación de puntajes también mencionan la palabra, pero no son un
    # hito: por eso se exige que el título empiece con "resultados".
    if tipo == "resultados" and titulo.startswith("resultados") and "puntaje" in titulo:
        return True
    if tipo == "cierre_plazo" and "postulaci" in titulo:
        return True
    return False


DIAS_ES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def fecha_con_dia(fecha_evento: date) -> str:
    """Ej: sábado 29 de diciembre"""
    return f"{DIAS_ES[fecha_evento.weekday()]} {fecha_evento.day} de {MESES_ES[fecha_evento.month - 1]}"


def hitos_vigentes(eventos: list) -> list:
    """Hitos del calendario que todavía no pasan, ordenados por fecha y hora."""
    hoy_fecha = hoy()
    vigentes = []
    for evento in eventos:
        if evento.get("retirado") or not evento.get("fecha") or not es_hito(evento):
            continue
        if es_contenido_no_evento(evento.get("titulo") or "", evento.get("link") or ""):
            continue
        try:
            fecha_evento = date.fromisoformat(evento["fecha"])
        except ValueError:
            continue
        if fecha_evento < hoy_fecha:
            continue
        vigentes.append((fecha_evento, (evento.get("hora") or "").strip(), evento))
    vigentes.sort(key=lambda x: (x[0], x[1]))
    return [evento for _, _, evento in vigentes]


def contenedor_hitos(eventos: list) -> dict:
    """El único mensaje de hitos de #anuncios, con el formato de contenedores."""
    bloques_lineas = []
    for evento in eventos:
        fecha_evento = date.fromisoformat(evento["fecha"])
        dias = (fecha_evento - hoy()).days
        if dias == 0:
            cuando = "es hoy"
        elif dias == 1:
            cuando = "es mañana"
        else:
            cuando = f"en {dias} días"
        cabecera = f"**{fecha_con_dia(fecha_evento)}**"
        hora = (evento.get("hora") or "").strip()
        if hora:
            cabecera += f" · 🕐 {hora}"
        emoji = EMOJI_TIPO.get(evento.get("tipo", "generico"), "📌")
        bloques_lineas.append(f"{cabecera} · {cuando}\n{emoji} {evento['titulo']}")

    bloques = [
        {
            "type": 10,
            "content": (
                "## 🗓️ Próximos hitos DEMRE\n"
                "Las fechas oficiales del proceso Admisión 2027 que no puedes "
                "perderte. Este mensaje se actualiza solo: no hace falta buscar "
                "el aviso nuevo cada vez."
            ),
        },
        {"type": 14, "divider": True, "spacing": 1},
        {"type": 10, "content": "\n\n".join(bloques_lineas)},
        {"type": 14, "divider": True, "spacing": 1},
        {
            "type": 10,
            "content": (
                "La agenda completa, con todos los eventos y no solo los hitos, "
                f"está en [🗓️・eventos-paes]({ENLACE_EVENTOS})."
            ),
        },
        {"type": 10, "content": "-# PAES X • Tu esfuerzo de hoy es tu cupo de mañana."},
    ]
    return {
        "flags": 32768,
        "components": [{"type": 17, "accent_color": HITO_ACCENT, "components": bloques}],
        "allowed_mentions": {"parse": []},
    }


def publicar_hitos(eventos: list) -> None:
    """Publica o edita el único mensaje de hitos de #anuncios.

    El id queda en hitos_state.json para poder editarlo en el mismo lugar,
    igual que el tablero. Si el mensaje ya no existe (404), se publica uno
    nuevo y se guarda el id nuevo.
    """
    if not os.environ.get(ANUNCIOS_WEBHOOK_ENV):
        print(
            f"AVISO: falta {ANUNCIOS_WEBHOOK_ENV}; no se actualiza el mensaje de hitos.",
            file=sys.stderr,
        )
        return

    vigentes = hitos_vigentes(eventos)
    if not vigentes:
        print("No hay hitos vigentes: no se toca el mensaje de #anuncios.")
        return

    estado = cargar_json(HITOS_STATE_FILE, {})
    payload = contenedor_hitos(vigentes)
    mensaje_id = estado.get("mensaje")

    if mensaje_id:
        try:
            enviar_payload(
                payload,
                ANUNCIOS_WEBHOOK_ENV,
                con_componentes=True,
                metodo="PATCH",
                mensaje_id=mensaje_id,
            )
            print(f"Mensaje de hitos editado en el mismo lugar ({mensaje_id}).")
            return
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            print(f"El mensaje de hitos {mensaje_id} ya no existe: se publica uno nuevo.")

    respuesta = enviar_payload(
        payload, ANUNCIOS_WEBHOOK_ENV, con_componentes=True, metodo="POST", esperar=True
    )
    nuevo_id = (respuesta or {}).get("id")
    if nuevo_id:
        guardar_json(HITOS_STATE_FILE, {"mensaje": nuevo_id})
        print(f"Mensaje de hitos publicado ({nuevo_id}).")
    else:
        print(
            "AVISO: no se pudo leer el id del mensaje de hitos; se reintenta en la próxima corrida.",
            file=sys.stderr,
        )


def cargar_json(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        contenido = f.read()
    if not contenido.strip():
        return default
    try:
        return json.loads(contenido)
    except json.JSONDecodeError as e:
        print(
            f"AVISO: {path} tiene un error de sintaxis JSON ({e}). "
            "Se usará un valor por defecto para no detener la ejecución. "
            "Revisa y corrige el archivo (comas de más/menos son la causa más común).",
            file=sys.stderr,
        )
        return default


def guardar_json(path: str, data) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)


def main():
    data = cargar_json(EVENTS_FILE, {"eventos": []})
    eventos = data.get("eventos", [])
    log = cargar_json(LOG_FILE, {})

    hoy_fecha = hoy()
    enviados = 0

    for evento in eventos:
        # Eventos que el calendario oficial ya no lista quedan marcados como
        # "retirado" en events.json (ver scripts/scraper_demre.py) y no se
        # anuncian más.
        if evento.get("retirado"):
            print(f"Omitido (retirado del calendario oficial): {evento.get('id')}")
            continue

        # Los hitos del DEMRE ya viven en #calendario-demre, con su cuenta
        # regresiva en tarjetas y sus recordatorios propios. Aquí no se
        # repiten, para no publicar lo mismo en dos canales.
        if evento.get("origen") == "scraper_demre" or str(evento.get("id", "")).startswith("demre-auto-"):
            print(f"Omitido (sus fechas viven en #calendario-demre): {evento.get('id')}")
            continue

        # Nunca publicar contenido que no es un evento (noticia, ranking,
        # tienda, comunidad) aunque haya quedado en events.json.
        if es_contenido_no_evento(
            evento.get("titulo") or "",
            evento.get("link") or "",
        ):
            print(f"Omitido (no es un evento con fecha): {evento.get('id')}")
            continue

        fecha_raw = evento.get("fecha")

        if not fecha_raw:
            # Evento con fecha por confirmar (lo agrega scraper_universidades.py
            # cuando detecta un posible ensayo pero no una fecha clara). Se
            # avisa UNA sola vez -- no hay fecha para calcular cuenta regresiva.
            key_pendiente = f"{evento.get('id', evento['titulo'])}_pendiente"
            if not log.get(key_pendiente):
                print(f"Enviando aviso de evento pendiente de confirmar: {key_pendiente}")
                enviar_webhook(msg_pendiente(evento))
                log[key_pendiente] = True
                enviados += 1
            continue

        try:
            fecha_evento = date.fromisoformat(fecha_raw)
        except ValueError:
            print(f"AVISO: evento '{evento.get('id')}' tiene fecha inválida, se omite.")
            continue

        tipo = evento.get("tipo", "generico")
        dias_restantes = (fecha_evento - hoy_fecha).days

        # Un evento que ya pasó nunca debe generar avisos (ni el de "nuevo"
        # ni ningún recordatorio), sin importar qué diga sent_log.json o
        # avisos_dias. Esto es lo que antes producía mensajes del tipo
        # "ensayo en -7 días" después de la fecha del evento.
        if dias_restantes < 0:
            continue


        # --- Anuncio inmediato: si este evento nunca se ha anunciado Y está
        # dentro de la ventana razonable (o se fuerza con "anuncio_inmediato"),
        # se publica HOY sin importar los avisos_dias (útil cuando un evento
        # se anuncia con poca anticipación y hay cupos limitados). Si el
        # evento está muy lejos todavía, se espera y se revisa de nuevo cada
        # día hasta que entre en la ventana. ---
        forzar = evento.get("anuncio_inmediato")  # true/false explícito, o None = automático
        if forzar is True:
            debe_anunciar_ahora = True
        elif forzar is False:
            debe_anunciar_ahora = False
        else:
            debe_anunciar_ahora = dias_restantes <= UMBRAL_ANUNCIO_INMEDIATO_DIAS

        key_nuevo = f"{evento.get('id', evento['titulo'])}_nuevo"
        if debe_anunciar_ahora and not log.get(key_nuevo):
            print(f"Enviando anuncio de evento nuevo: {key_nuevo}")
            enviar_webhook(msg_nuevo(evento))
            log[key_nuevo] = True
            enviados += 1

        avisos_dias = evento.get("avisos_dias")
        if avisos_dias is None:
            avisos_dias = DEFAULTS_POR_TIPO.get(tipo, [0])
        elif isinstance(avisos_dias, (int, float)):
            avisos_dias = [int(avisos_dias)]  # tolerar un único int ("avisos_dias": 7)
        elif not isinstance(avisos_dias, list):
            print(
                f"AVISO: evento '{evento.get('id')}' tiene avisos_dias inválido "
                f"({type(avisos_dias).__name__}); se usan los defaults.",
                file=sys.stderr,
            )
            avisos_dias = DEFAULTS_POR_TIPO.get(tipo, [0])
        else:
            avisos_dias = [d for d in avisos_dias if isinstance(d, int)]
        avisos_dias_negativos = [d for d in avisos_dias if d < 0]
        if avisos_dias_negativos:
            print(
                f"AVISO: evento '{evento.get('id')}' tiene avisos_dias negativos "
                f"{avisos_dias_negativos} (deben ser días ANTES del evento, "
                "positivos). Se ignoran esos valores."
            )
        avisos_dias = [d for d in avisos_dias if d >= 0]

        for dias in avisos_dias:
            fecha_aviso = fecha_evento - timedelta(days=dias)
            if fecha_aviso != hoy_fecha:
                continue

            key = f"{evento.get('id', evento['titulo'])}_{dias}"
            if log.get(key):
                continue  # ya enviado antes, no duplicar

            embed = construir_mensaje(evento, dias)
            print(f"Enviando aviso: {key}")
            enviar_webhook(embed)
            log[key] = True
            enviados += 1

    # Un solo mensaje con los próximos hitos en #anuncios, que se edita a sí
    # mismo cuando cambian las fechas.
    publicar_hitos(eventos)

    guardar_json(LOG_FILE, log)
    print(f"Listo. Avisos enviados hoy: {enviados}")


if __name__ == "__main__":
    main()
