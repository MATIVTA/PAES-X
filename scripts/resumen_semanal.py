#!/usr/bin/env python3
"""
Resumen semanal de #anuncios.

Lee el ranking semanal que publica QX2 (nombre y puntos de la semana, sin ids),
y publica un mensaje con el Top 3 más el recordatorio del desafío diario.

Reglas:
- Si el JSON está vacío o no trae la semana cerrada de ayer, no publica nada
  y termina bien (exit 0). Así el workflow puede correr cualquier domingo sin
  inventar contenido.
- Guarda en resumen_semanal_state.json la última semana publicada, para no
  repetir el mensaje si el workflow corre dos veces.
- El Arcade no se nombra ni se enlaza: sigue cerrado.
"""

import datetime as dt
import json
import os
import sys
import urllib.request

RANKING_URL = (
    "https://raw.githubusercontent.com/MATIVTA/QX2/main/ranking_semanal.json"
)
STATE_FILE = "resumen_semanal_state.json"
ANUNCIOS_WEBHOOK_ENV = "DISCORD_WEBHOOK_URL_ANUNCIOS"
CANAL_DESAFIOS_ID = 1531136613885673533
CANAL_RANKING_ID = 1578990584977301615
GUILD_ID = 1520940076614553650
HITO_ACCENT = 15548997
TOP = 3
MEDALLAS = ["🥇", "🥈", "🥉"]

TZ = None
try:
    from zoneinfo import ZoneInfo

    TZ = ZoneInfo("America/Santiago")
except Exception:
    TZ = None


def hoy_chile() -> dt.date:
    return dt.datetime.now(TZ).date() if TZ else dt.date.today()


def leer_ranking() -> dict:
    # El parámetro extra evita que el CDN de GitHub sirva la versión anterior.
    url = f"{RANKING_URL}?t={int(dt.datetime.now().timestamp())}"
    req = urllib.request.Request(url, headers={"User-Agent": "PAES-X-Resumen/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def cargar_estado() -> dict:
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def guardar_estado(datos: dict) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")


def contenedor(semana: dict, top: list) -> dict:
    inicio = semana.get("inicio", "")
    fin = semana.get("fin", "")
    lineas = []
    for i, persona in enumerate(top):
        medalla = MEDALLAS[i] if i < len(MEDALLAS) else f"**{i + 1}.**"
        nombre = str(persona.get("nombre", "")).strip() or "Anonimo"
        puntos = int(persona.get("puntos", 0))
        plural = "punto" if puntos == 1 else "puntos"
        lineas.append(f"{medalla} **{nombre}** · {puntos} {plural}")

    bloques = [
        {
            "type": 10,
            "content": (
                "## 🏆 Ranking de la semana\n"
                f"Los que más acertaron entre el {inicio} y el {fin}."
            ),
        },
        {"type": 14, "divider": True, "spacing": 1},
        {"type": 10, "content": "\n".join(lineas)},
        {"type": 14, "divider": True, "spacing": 1},
        {
            "type": 10,
            "content": (
                "El desafío diario sigue abierto en "
                f"[⚔️・desafios](https://discord.com/channels/{GUILD_ID}/{CANAL_DESAFIOS_ID}): "
                "un voto al día, sin inscripción y sin requisitos. Cada acierto suma "
                "para el ranking de la próxima semana, y la tabla completa está en "
                f"[🏆・ranking](https://discord.com/channels/{GUILD_ID}/{CANAL_RANKING_ID})."
            ),
        },
        {"type": 10, "content": "-# PAES X • Tu esfuerzo de hoy es tu cupo de mañana."},
    ]
    return {
        "flags": 32768,
        "components": [{"type": 17, "accent_color": HITO_ACCENT, "components": bloques}],
        "allowed_mentions": {"parse": []},
    }


def enviar(payload: dict) -> None:
    url = os.environ.get(ANUNCIOS_WEBHOOK_ENV)
    if "with_components" not in url:
        url += ("&" if "?" in url else "?") + "with_components=true"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
        },
        method="POST",
    )
    with urllib.request.urlopen(req) as resp:
        resp.read()


def main() -> int:
    try:
        datos = leer_ranking()
    except Exception as e:
        print(f"No se pudo leer el ranking semanal ({type(e).__name__}: {e}). No se publica nada.")
        return 0

    semana = datos.get("semana") or {}
    ranking = datos.get("ranking") or []
    if not semana or not ranking:
        print("El ranking semanal todavía está vacío: no se publica nada.")
        return 0

    ayer = (hoy_chile() - dt.timedelta(days=1)).isoformat()
    if semana.get("fin") != ayer:
        print(
            f"El JSON no trae la semana cerrada de ayer (fin={semana.get('fin')!r}, "
            f"esperado={ayer!r}). No se publica nada."
        )
        return 0

    estado = cargar_estado()
    if estado.get("ultima_semana") == semana.get("inicio"):
        print(f"La semana {semana.get('inicio')} ya se publicó: no se repite.")
        return 0

    if not os.environ.get(ANUNCIOS_WEBHOOK_ENV):
        print(f"Falta {ANUNCIOS_WEBHOOK_ENV}: no se publica y se reintenta en la próxima corrida.")
        return 0

    top = sorted(
        (p for p in ranking if int(p.get("puntos", 0)) > 0),
        key=lambda p: (-int(p.get("puntos", 0)), str(p.get("nombre", ""))),
    )[:TOP]
    if not top:
        print("Nadie sumó puntos esta semana: no se publica nada.")
        return 0

    enviar(contenedor(semana, top))
    guardar_estado({"ultima_semana": semana.get("inicio")})
    print(f"Resumen publicado para la semana {semana.get('inicio')} a {semana.get('fin')} "
          f"con {len(top)} personas en el Top {TOP}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
