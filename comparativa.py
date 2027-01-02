# -*- coding: utf-8 -*-
"""
¿QUÉ VERSIÓN ES MEJOR? - Generador de comparativas de futbolistas


Qué hace este programa

Genera dos imágenes verticales (1080 x 1350, formato 4:5 de Instagram)
comparando a un mismo jugador en dos temporadas de una misma liga:

    1. comparativa_<jugador>.png : tabla de 15 métricas con barras
     enfrentadas. Gana el lado con la barra llena y el número en
     color vivo; el perdedor va apagado.
    2. veredicto_<jugador>.png   : marcador de métricas ganadas por
     cada versión (ej. 13-1), pastilla con el ganador y tres
     conclusiones redactadas a mano que lo explican.

De dónde salen los datos

De Sofascore, en directo, cada vez que se ejecuta. No hay ningún
dato escrito a mano salvo las conclusiones: si Sofascore actualiza
una estadística, la imagen sale actualizada sola.

Por qué Playwright y no requests

Sofascore bloquea las peticiones directas a su API (devuelve 403).
La solución es abrir su web en un navegador real con Playwright y
hacer las llamadas a la API desde dentro de esa página, donde ya
son peticiones legítimas del propio sitio.

Cómo se comparan las métricas

Casi todo se pasa a "por 90 minutos" (total / minutos * 90) para
comparar justo aunque una temporada tenga más minutos que la otra.
Excepciones: el rating y el % de pase, que ya son promedios.

Cómo usarlo con otro jugador

Solo hay que editar la sección 0 (CONFIGURACIÓN): nombre, liga,
temporadas, etiquetas, colores de los dos equipos y las tres
conclusiones. Todo lo demás es plantilla y no se toca.

Requisitos

  pip install pillow requests playwright
  playwright install chromium

Uso
---
  python que_version_es_mejor.py

Las fuentes (Permanent Marker, Anton e Inter, de Google Fonts) se
descargan solas la primera vez a la carpeta fonts/.
"""

import re
import random
import requests
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from playwright.sync_api import sync_playwright

# ============================================================
# 0. CONFIGURACIÓN
#    Única sección a editar para comparar a otro jugador.
#    "Anterior" es la versión de la izquierda y "actual" la de
#    la derecha, en las dos imágenes.
# ============================================================
PLAYER_NAME = "FLORIAN WIRTZ"      # Nombre tal como se dibuja
PLAYER_SEARCH = "Florian Wirtz"    # Nombre para buscar en Sofascore
TOURNAMENT_NAME = "Premier League"  # Debe coincidir con Sofascore
SEASON_ACTUAL = "26/27"             # Temporada de la derecha
SEASON_ANTERIOR = "25/26"           # Temporada de la izquierda
LABEL_ACTUAL = "LIVERPOOL 26/27"    # Pastilla superior derecha
LABEL_ANTERIOR = "LIVERPOOL 25/26"  # Pastilla superior izquierda
SLUG = "wirtz"                       # Para nombrar los archivos

# Colores de cada versión. Cada equipo necesita cuatro tonos:
# el vivo (barra y número cuando gana), el apagado (cuando pierde),
# el texto apagado (número perdedor, más claro para que se lea)
# y el fondo de su mitad de la imagen.
COLOR_ANTERIOR = (235, 238, 242)            # Blanco Newcastle
COLOR_ANTERIOR_APAGADO = (95, 102, 112)
COLOR_ANTERIOR_TEXTO_APAGADO = (140, 148, 160)
COLOR_ACTUAL = (198, 40, 58)                # Rojo Liverpool
COLOR_ACTUAL_MARCADOR = (238, 74, 90)       # Rojo más vivo, solo marcador
COLOR_ACTUAL_OSCURO = (166, 25, 46)         # Fondo de la pastilla
COLOR_ACTUAL_APAGADO = (126, 38, 50)
COLOR_ACTUAL_TEXTO_APAGADO = (196, 110, 118)
FONDO_IZQ = (28, 36, 48)                    # Mitad izquierda
FONDO_DER = (52, 12, 18)                    # Mitad derecha

# Las tres conclusiones de la segunda imagen. Se redactan a mano
# a partir de los datos que imprime el programa en consola.
# Truco de formato: la primera frase en MAYÚSCULAS (EL GOL.) sale
# en negrita automáticamente, igual que cualquier cifra, salvo el
# 90 de "por 90 minutos", que se deja normal a propósito.
VEREDICTO = [
    "Marca más y se atreve más: pasa de 0,19 a 0,25 goles por 90 minutos con el mismo xG, 0,26, sus tiros suben de 1,92 a 2,70 y falla menos de la mitad de ocasiones claras, de 0,30 a 0,13. Se le ve con más confianza y determinación, lejos del jugador intrascendente que era muchas veces la temporada pasada.",
    "El salto grande está en la creación: pases clave de 2,30 a 3,57 por 90 y grandes ocasiones generadas de 0,19 a 0,88. Las asistencias se disparan de 0,11 a 0,50, aunque ojo, su xA solo sube de 0,19 a 0,29, así que parte es mérito de quien remata. A cambio regatea algo menos y su % de pase baja del 84,5% al 82,9%: arriesga más en el último pase.",
    "Participa más, 73,3 toques por 90 frente a 70,7, y sin balón compite mejor, con más duelos ganados, 4,45 frente a 3,73. El rating sube de 6,85 a 7,37: este Wirtz ya se parece al que compró el Liverpool procedente del Leverkusen y es una pieza clave en el esquema de Iraola.",
]
GANADOR_TEXTO = "EL WIRTZ DE ESTA TEMPORADA ES MUY SUPERIOR"

BASE_DIR = Path(__file__).parent
FONTS_DIR = BASE_DIR / "fonts"
FONTS_DIR.mkdir(exist_ok=True)

# Métricas de la comparativa. Cada fila es:
#   (etiqueta, [claves en la API de Sofascore], decimales,
#    ¿pasar a por 90?, ¿menor es mejor?, suelo de la barra)
# - Se admiten varias claves porque Sofascore no siempre usa el
#   mismo nombre (ej. bigChancesCreated / bigChanceCreated).
# - "Menor es mejor" solo en ocasiones falladas: ahí gana el que
#   menos falla, al revés que en el resto.
# - El "suelo" evita barras engañosas en métricas con rango corto:
#   un rating de 6,5 contra 7,5 no debe verse como casi cero
#   contra lleno, así que la barra del rating arranca en 6,0 y
#   la del % de pase en 50.
METRICAS = [
    ("RATING",            ["rating"], 2, False, False, 6.0),
    ("GOLES",             ["goals"], 2, True, False, 0),
    ("xG",                ["expectedGoals"], 2, True, False, 0),
    ("ASISTENCIAS",       ["assists"], 2, True, False, 0),
    ("xA",                ["expectedAssists"], 2, True, False, 0),
    ("TIROS",             ["totalShots"], 2, True, False, 0),
    ("A PUERTA",          ["shotsOnTarget"], 2, True, False, 0),
    ("GRANDES OCAS.",     ["bigChancesCreated", "bigChanceCreated"], 2, True, False, 0),
    ("OCAS. FALLADAS",    ["bigChancesMissed", "bigChanceMissed"], 2, True, True, 0),
    ("PASES CLAVE",       ["keyPasses"], 2, True, False, 0),
    ("REGATES",           ["successfulDribbles"], 2, True, False, 0),
    ("DUELOS GAN.",       ["totalDuelsWon", "duelsWon"], 2, True, False, 0),
    ("DUELOS AÉREOS",     ["aerialDuelsWon"], 2, True, False, 0),
    ("TOQUES",            ["touches"], 1, True, False, 0),
    ("% PASE",            ["accuratePassesPercentage"], 1, False, False, 50),
]

# ============================================================
# 1. FUENTES
#    Tres tipografías de Google Fonts, cada una con su papel:
#    Permanent Marker para el nombre del jugador (identidad de
#    la sección), Anton para titulares, cifras y etiquetas, e
#    Inter para el texto de las conclusiones.
#    Se descargan solas la primera vez; si fallara la descarga,
#    se usa Arial como red de seguridad.
# ============================================================
FUENTES_GOOGLE = [
    ("Permanent Marker", "PermanentMarker-Regular.ttf"),
    ("Anton", "Anton-Regular.ttf"),
    ("Inter", "Inter.ttf"),
]

def descargar_fuente(nombre_google, archivo):
    """Descarga una fuente de Google Fonts si aún no está en disco."""
    destino = FONTS_DIR / archivo
    if destino.exists() and destino.stat().st_size > 5000:
        return
    try:
        # Con un User-Agent antiguo, Google devuelve la URL del
        # archivo TTF directamente en el CSS.
        css = requests.get("https://fonts.googleapis.com/css2",
                           params={"family": nombre_google},
                           headers={"User-Agent": "Mozilla/4.0"}, timeout=30)
        css.raise_for_status()
        urls = re.findall(r"url\((https://[^)]+)\)", css.text)
        r = requests.get(urls[0], timeout=30)
        r.raise_for_status()
        destino.write_bytes(r.content)
        print(f"Fuente descargada: {nombre_google}")
    except Exception as e:
        print(f"Aviso: falló {nombre_google}: {e}")

def preparar_fuentes():
    for nombre_google, archivo in FUENTES_GOOGLE:
        descargar_fuente(nombre_google, archivo)

def F_MARKER(s):
    try:
        return ImageFont.truetype(str(FONTS_DIR / "PermanentMarker-Regular.ttf"), s)
    except OSError:
        return F_TITULO(s)

def F_TITULO(s):
    try:
        return ImageFont.truetype(str(FONTS_DIR / "Anton-Regular.ttf"), s)
    except OSError:
        return ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", s)

def F_TEXTO(s, negrita=False):
    """Inter es una fuente variable: la negrita se pide por nombre."""
    try:
        f = ImageFont.truetype(str(FONTS_DIR / "Inter.ttf"), s)
        if negrita:
            try:
                f.set_variation_by_name("Bold")
            except Exception:
                pass
        return f
    except OSError:
        return ImageFont.truetype(
            "C:/Windows/Fonts/arialbd.ttf" if negrita
            else "C:/Windows/Fonts/arial.ttf", s)

# ============================================================
# 2. SOFASCORE CON PLAYWRIGHT
#    Se abre sofascore.com en Chromium y las llamadas a su API
#    se hacen con fetch() desde dentro de la página. Así la
#    petición lleva las cookies y cabeceras del sitio y no la
#    bloquean, cosa que sí pasa pidiendo la API desde fuera.
# ============================================================
class Sofascore:
    def __enter__(self):
        self._pw = sync_playwright().start()
        self._nav = self._pw.chromium.launch(headless=False)
        self._pag = self._nav.new_page()
        self._pag.goto("https://www.sofascore.com/",
                       wait_until="domcontentloaded", timeout=60000)
        self._pag.wait_for_timeout(4000)  # Que cargue del todo
        return self

    def __exit__(self, *args):
        self._nav.close()
        self._pw.stop()

    def get(self, path):
        """GET a /api/v1/<path> ejecutado dentro de la página."""
        datos = self._pag.evaluate(
            """async (path) => {
                const r = await fetch('/api/v1/' + path);
                return {status: r.status, json: await r.json()};
            }""", path)
        if datos["status"] != 200:
            raise RuntimeError(f"Sofascore devolvió {datos['status']} en {path}")
        return datos["json"]

def cargar_comparativa():
    """
    Busca al jugador, localiza las dos temporadas pedidas dentro
    de la liga indicada y devuelve sus estadísticas totales de
    cada una: (actual, anterior).
    """
    with Sofascore() as sofa:
        busqueda = sofa.get(f"search/all?q={PLAYER_SEARCH.replace(' ', '%20')}")
        jugador = next(
            i["entity"] for i in busqueda.get("results", [])
            if i.get("type") == "player"
            and PLAYER_SEARCH.lower() in i["entity"]["name"].lower())
        print(f"Jugador: {jugador['name']} (id {jugador['id']})")

        # Todas las ligas y temporadas en las que ha jugado;
        # nos quedamos con las dos que coinciden con la config.
        temporadas = sofa.get(f"player/{jugador['id']}/statistics/seasons")
        elegidas = {}
        for bloque in temporadas.get("uniqueTournamentSeasons", []):
            torneo = bloque["uniqueTournament"]
            if torneo["name"] != TOURNAMENT_NAME:
                continue
            for t in bloque["seasons"]:
                if t["year"] == SEASON_ACTUAL:
                    elegidas["actual"] = (torneo["id"], t["id"])
                if t["year"] == SEASON_ANTERIOR:
                    elegidas["anterior"] = (torneo["id"], t["id"])
        if len(elegidas) < 2:
            raise ValueError("No están las dos temporadas")

        stats = {}
        for clave, (torneo_id, temporada_id) in elegidas.items():
            datos = sofa.get(f"player/{jugador['id']}/unique-tournament/{torneo_id}"
                             f"/season/{temporada_id}/statistics/overall")
            stats[clave] = datos.get("statistics", {})
        return stats["actual"], stats["anterior"]

# ============================================================
# 3. CÁLCULO
#    Convierte los totales de Sofascore en las filas de la
#    comparativa y decide quién gana cada métrica.
# ============================================================
def valor(stats, claves, por_90):
    """Primer valor disponible entre las claves, pasado a por 90 si toca."""
    for clave in claves:
        if stats.get(clave) is not None:
            minutos = stats.get("minutesPlayed") or 0
            bruto = float(stats[clave])
            return bruto / (minutos / 90) if por_90 and minutos else bruto
    return None

def filas(actual, anterior):
    """Una fila por métrica con el valor de cada versión."""
    resultado = []
    for etiqueta, claves, dec, por_90, menor_mejor, suelo in METRICAS:
        v_act = valor(actual, claves, por_90)
        v_ant = valor(anterior, claves, por_90)
        if v_act is None and v_ant is None:
            print(f"Aviso: no encontrada {etiqueta}")
            continue
        resultado.append({"etiqueta": etiqueta, "ant": v_ant or 0,
                          "act": v_act or 0, "dec": dec,
                          "menor_mejor": menor_mejor, "suelo": suelo})
    return resultado

def es_empate(f):
    # Empate si al redondear a 2 decimales quedan iguales,
    # que es lo que va a ver el lector en la imagen.
    return abs(f["act"] - f["ant"]) < 0.005

def gana_actual(f):
    if es_empate(f):
        return False
    return f["act"] < f["ant"] if f["menor_mejor"] else f["act"] > f["ant"]

def gana_anterior(f):
    if es_empate(f):
        return False
    return f["ant"] < f["act"] if f["menor_mejor"] else f["ant"] > f["act"]

# ============================================================
# 4. FONDO Y PIEZAS COMUNES
#    Todo lo que comparten las dos imágenes: fondo dividido en
#    dos mitades con el color de cada equipo, cabecera con el
#    nombre de la serie, el jugador, las pastillas de equipo y
#    el pie con la fuente.
# ============================================================
W, H = 1080, 1350  # 4:5, el formato que más pantalla ocupa en el feed
HUESO, HUESO_SUAVE = (245, 238, 221), (195, 197, 205)
LINEA = (90, 92, 105)

def fondo():
    """
    Fondo en capas, de atrás a adelante: dos mitades de color
    difuminadas, dos brillos suaves en esquinas opuestas,
    pinceladas diagonales translúcidas, chispas naranjas,
    grano fino y un marco interior. Las semillas fijas hacen
    que el fondo sea idéntico en cada ejecución y en cada
    jugador: es parte de la identidad de la sección.
    """
    img = Image.new("RGB", (W, H), (10, 12, 18))
    capa = Image.new("RGB", (W, H), (0, 0, 0))
    dc = ImageDraw.Draw(capa)
    dc.rectangle([0, 0, W // 2, H], fill=FONDO_IZQ)
    dc.rectangle([W // 2, 0, W, H], fill=FONDO_DER)
    img = Image.blend(img, capa.filter(ImageFilter.GaussianBlur(120)), 0.9)
    brillo = Image.new("RGB", (W, H), (0, 0, 0))
    db = ImageDraw.Draw(brillo)
    db.ellipse([-420, -560, 420, 260], fill=(58, 76, 105))
    db.ellipse([W - 560, H - 640, W + 420, H + 280], fill=(86, 16, 24))
    img = Image.blend(img, brillo.filter(ImageFilter.GaussianBlur(190)), 0.42)
    pincel = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dp = ImageDraw.Draw(pincel)
    rng = random.Random(42)
    for _ in range(26):
        if rng.random() < 0.5:
            x0 = rng.randint(-260, 60)
            tono = (255, 255, 255, rng.randint(10, 26))
        else:
            x0 = rng.randint(W - 320, W - 40)
            tono = (255, 90, 80, rng.randint(10, 28))
        y0 = rng.randint(0, H)
        largo = rng.randint(220, 480)
        dp.line([(x0, y0), (x0 + largo, y0 - largo * 0.28)],
                fill=tono, width=rng.randint(10, 30))
    pincel = pincel.filter(ImageFilter.GaussianBlur(14))
    img.paste(pincel, (0, 0), pincel)
    d = ImageDraw.Draw(img, "RGBA")
    for _ in range(80):
        x, y = rng.randint(0, W), rng.randint(0, H)
        largo = rng.randint(4, 16)
        d.line([(x, y), (x + largo, y - largo * 0.4)],
               fill=(255, 140, 40, rng.randint(70, 190)), width=2)
    rng = random.Random(123)
    for _ in range(1200):
        d.point((rng.randint(0, W), rng.randint(0, H)), fill=(255, 255, 255, 7))
    d.rectangle([22, 22, W - 23, H - 23], outline=(255, 255, 255, 45), width=2)
    return img

def centrado(d, cx, y, texto, f, color):
    """Dibuja texto centrado horizontalmente en cx."""
    d.text((cx - d.textlength(texto, font=f) / 2, y), texto, font=f, fill=color)

def titulo_marker(d, cx, y, texto, tamano, color=HUESO):
    """
    Nombre del jugador en Permanent Marker con contorno negro
    (se dibuja desplazado en varias direcciones antes que el
    texto bueno) y autoajuste: si el nombre es largo, la letra
    encoge hasta caber.
    """
    f = F_MARKER(tamano)
    while d.textlength(texto, font=f) > W - 110 and tamano > 30:
        tamano -= 4
        f = F_MARKER(tamano)
    x = cx - d.textlength(texto, font=f) / 2
    for dx, dy in [(4, 4), (-3, 3), (3, -3), (-3, -3), (0, 5)]:
        d.text((x + dx, y + dy), texto, font=f, fill=(0, 0, 0))
    d.text((x, y), texto, font=f, fill=color)

def fmt(v, dec):
    """Número con coma decimal, como se escribe en español."""
    return f"{v:.{dec}f}".replace(".", ",")

def fmt_miles(n):
    """Entero con punto de miles: 2769 -> 2.769."""
    return f"{int(n):,}".replace(",", ".")

def pill(d, cx, y, texto, fondo_color, texto_color, tamano=25, borde=None):
    """Pastilla redondeada con texto, ancho según el contenido."""
    f = F_TITULO(tamano)
    ancho = d.textlength(texto, font=f) + 44
    d.rounded_rectangle([cx - ancho / 2, y, cx + ancho / 2, y + 44],
                        radius=22, fill=fondo_color,
                        outline=borde, width=2 if borde else 1)
    centrado(d, cx, y + 7, texto, f, texto_color)
    return y + 44

def pill_grande(d, cx, cy, texto):
    """
    Pastilla con el ganador. El texto se centra usando su caja
    real (textbbox), no la altura de la fuente, para que quede
    centrado de verdad en vertical.
    """
    tamano = 40
    f = F_TITULO(tamano)
    while d.textlength(texto, font=f) > W - 160 and tamano > 24:
        tamano -= 2
        f = F_TITULO(tamano)
    ancho = d.textlength(texto, font=f) + 88
    alto = 84
    d.rounded_rectangle([cx - ancho / 2, cy - alto / 2,
                         cx + ancho / 2, cy + alto / 2],
                        radius=alto // 2, fill=(8, 8, 12),
                        outline=COLOR_ACTUAL, width=3)
    caja = d.textbbox((0, 0), texto, font=f)
    d.text((cx - (caja[2] - caja[0]) / 2 - caja[0],
            cy - (caja[3] - caja[1]) / 2 - caja[1]),
           texto, font=f, fill=(255, 255, 255))

def cabecera_serie(d):
    """
    Nombre de la sección arriba del todo: letras separadas a
    mano (Pillow no tiene tracking) y una línea roja a cada
    lado, para que se lea como cabecera y no como un título más.
    """
    texto = "¿QUÉ VERSIÓN ES MEJOR?"
    f = F_TITULO(27)
    separacion = 6
    ancho = sum(d.textlength(c, font=f) for c in texto) \
                + separacion * (len(texto) - 1)
    x = W // 2 - ancho / 2
    for c in texto:
        d.text((x, 44), c, font=f, fill=HUESO_SUAVE)
        x += d.textlength(c, font=f) + separacion
    y_linea = 58
    d.line([(W // 2 - ancho / 2 - 86, y_linea),
            (W // 2 - ancho / 2 - 26, y_linea)], fill=COLOR_ACTUAL, width=3)
    d.line([(W // 2 + ancho / 2 + 26, y_linea),
            (W // 2 + ancho / 2 + 86, y_linea)], fill=COLOR_ACTUAL, width=3)

def indicador(d, pagina):
    """1/2 o 2/2 en la esquina, para que se sepa que hay carrusel."""
    texto = f"{pagina}/2"
    f = F_TITULO(20)
    ancho = d.textlength(texto, font=f) + 28
    x1 = W - 44
    d.rounded_rectangle([x1 - ancho, 40, x1, 76], radius=18,
                        fill=(8, 8, 12, 190), outline=(255, 255, 255, 70), width=1)
    centrado(d, x1 - ancho / 2, 47, texto, f, HUESO_SUAVE)

def cabecera(img, actual, anterior, pagina):
    """
    Parte superior común: serie, indicador, nombre del jugador,
    pastillas de equipo con el VS en el centro y partidos/minutos
    de cada temporada (para que se vea el tamaño de la muestra).
    """
    d = ImageDraw.Draw(img, "RGBA")
    cabecera_serie(d)
    indicador(d, pagina)
    titulo_marker(d, W // 2, 80, PLAYER_NAME, 104)
    pill(d, 272, 240, LABEL_ANTERIOR, COLOR_ANTERIOR, (10, 10, 10))
    pill(d, W - 272, 240, LABEL_ACTUAL, COLOR_ACTUAL_OSCURO, (255, 255, 255))
    d.ellipse([W // 2 - 34, 230, W // 2 + 34, 298], fill=(8, 8, 12),
              outline=COLOR_ACTUAL, width=3)
    centrado(d, W // 2, 246, "VS", F_TITULO(30), HUESO)
    centrado(d, 272, 292,
             f"{anterior.get('appearances', 0)} PARTIDOS · "
             f"{fmt_miles(anterior.get('minutesPlayed', 0))} MIN",
             F_TITULO(22), HUESO)
    centrado(d, W - 272, 292,
             f"{actual.get('appearances', 0)} PARTIDOS · "
             f"{fmt_miles(actual.get('minutesPlayed', 0))} MIN",
             F_TITULO(22), HUESO)
    d.line([(60, 334), (W - 60, 334)], fill=LINEA, width=1)

def pie(d):
    """Fuente y aclaración de que los datos van por 90 minutos."""
    centrado(d, W // 2, H - 62,
             "FUENTE: SOFASCORE · PREMIER LEAGUE · DATOS POR 90 SALVO RATING Y % PASE",
             F_TITULO(18), HUESO_SUAVE)

# ============================================================
# 5. IMAGEN 1: COMPARATIVA
#    Una fila por métrica. En el centro, la etiqueta; a cada
#    lado, una pista tenue de ancho completo y encima la barra
#    con el valor. La pista completa importa: sin ella, una
#    barra corta no dice si es corta porque el valor es bajo
#    o porque la escala es otra.
# ============================================================
def imagen_comparativa(actual, anterior, datos):
    img = fondo()
    cabecera(img, actual, anterior, pagina=1)
    d = ImageDraw.Draw(img, "RGBA")
    centro, hueco, max_ancho, y = W // 2, 118, 222, 356
    alto_fila = (H - 356 - 92) // max(len(datos), 1)
    for i, f in enumerate(datos):
        empate = es_empate(f)
        # La barra más larga de la fila marca el 100%; la otra
        # se escala en proporción, respetando el suelo de la
        # métrica y con un mínimo visible del 4%.
        techo = max(f["ant"], f["act"], f["suelo"] + 0.01)
        ancho_ant = int(max_ancho * max(0.04, (f["ant"] - f["suelo"]) / (techo - f["suelo"])))
        ancho_act = int(max_ancho * max(0.04, (f["act"] - f["suelo"]) / (techo - f["suelo"])))
        # Ganador en color vivo, perdedor apagado. En empate,
        # los dos vivos: nadie ha perdido esa métrica.
        color_ant = COLOR_ANTERIOR if gana_anterior(f) else COLOR_ANTERIOR_APAGADO
        color_act = COLOR_ACTUAL if gana_actual(f) else COLOR_ACTUAL_APAGADO
        texto_ant = COLOR_ANTERIOR if gana_anterior(f) else COLOR_ANTERIOR_TEXTO_APAGADO
        texto_act = COLOR_ACTUAL if gana_actual(f) else COLOR_ACTUAL_TEXTO_APAGADO
        if empate:
            color_ant, color_act = COLOR_ANTERIOR, COLOR_ACTUAL
            texto_ant, texto_act = COLOR_ANTERIOR, COLOR_ACTUAL
        if i > 0:
            d.line([(64, y - 5), (W - 64, y - 5)], fill=(255, 255, 255, 22), width=1)

        # Pistas tenues de fondo, ancho completo
        d.rounded_rectangle([centro - hueco - max_ancho, y + 16,
                             centro - hueco, y + 44],
                            radius=10, fill=(255, 255, 255, 26))
        d.rounded_rectangle([centro + hueco, y + 16,
                             centro + hueco + max_ancho, y + 44],
                            radius=10, fill=(255, 90, 80, 38))
        # Barras con el valor, creciendo desde el centro
        d.rounded_rectangle([centro - hueco - ancho_ant, y + 16,
                             centro - hueco, y + 44],
                            radius=10, fill=color_ant)
        d.rounded_rectangle([centro + hueco, y + 16,
                             centro + hueco + ancho_act, y + 44],
                            radius=10, fill=color_act)

        centrado(d, centro, y + 20, f["etiqueta"], F_TITULO(19), HUESO)

        # Cifras fuera de las barras, alineadas hacia el centro
        t_ant, t_act = fmt(f["ant"], f["dec"]), fmt(f["act"], f["dec"])
        d.text((centro - hueco - max_ancho - 14
                                - d.textlength(t_ant, font=F_TITULO(27)), y + 15),
               t_ant, font=F_TITULO(27), fill=texto_ant)
        d.text((centro + hueco + max_ancho + 14, y + 15), t_act,
               font=F_TITULO(27), fill=texto_act)
        y += alto_fila
    pie(d)
    salida = BASE_DIR / f"comparativa_{SLUG}.png"
    img.save(salida)
    print(f"Guardado: {salida}")

# ============================================================
# 6. IMAGEN 2: VEREDICTO
#    Orden de lectura pensado: primero el marcador, luego la
#    pastilla con el ganador (la respuesta) y debajo las tres
#    conclusiones que lo explican. El marcador se calcula solo
#    a partir de las mismas filas de la comparativa.
# ============================================================
def es_negrita(palabra):
    """
    Qué palabras van en negrita en las conclusiones: el arranque
    en mayúsculas (EL GOL.) y las cifras, salvo el 90 de
    "por 90 minutos", que competiría con los datos de verdad.
    La Y suelta de empezar frase tampoco, por eso se exige más
    de una letra en las mayúsculas.
    """
    limpia = palabra.strip(".,;:()")
    if limpia == "90":
        return False
    if any(c.isdigit() for c in palabra):
        return True
    return limpia in ("EL", "LA", "LOS", "LAS") or \
        (limpia.isupper() and len(limpia) > 1)

def dibujar_punto(d, texto, x, y, ancho_max):
    """
    Dibuja un párrafo palabra a palabra (para poder mezclar
    negrita y normal) saltando de línea al llegar al ancho
    máximo. Devuelve la y donde termina.
    """
    f_normal, f_negrita = F_TEXTO(26), F_TEXTO(26, negrita=True)
    espacio = d.textlength(" ", font=f_normal)
    cx = x
    for palabra in texto.split():
        f = f_negrita if es_negrita(palabra) else f_normal
        ancho = d.textlength(palabra, font=f)
        if cx > x and cx + ancho > x + ancho_max:
            cx = x
            y += 35
        d.text((cx, y), palabra, font=f, fill=HUESO)
        cx += ancho + espacio
    return y + 35

def imagen_veredicto(actual, anterior, datos):
    img = fondo()
    cabecera(img, actual, anterior, pagina=2)
    d = ImageDraw.Draw(img, "RGBA")

    # Marcador: métricas ganadas por cada versión
    ganadas_act = sum(1 for f in datos if gana_actual(f))
    ganadas_ant = sum(1 for f in datos if gana_anterior(f))
    empates = sum(1 for f in datos if es_empate(f))
    centrado(d, 330, 362, str(ganadas_ant), F_TITULO(110), COLOR_ANTERIOR)
    centrado(d, W - 330, 362, str(ganadas_act), F_TITULO(110), COLOR_ACTUAL_MARCADOR)
    centrado(d, W // 2, 386, "-", F_TITULO(84), HUESO_SUAVE)
    if empates:
        centrado(d, W // 2, 492, f"{empates} EMPATE" + ("S" if empates > 1 else ""),
                 F_TITULO(20), HUESO_SUAVE)

    # Pastilla con el ganador, antes de las conclusiones:
    # primero la respuesta, luego el porqué.
    pill_grande(d, W // 2, 572, GANADOR_TEXTO)

    # Conclusiones con su punto rojo
    y = 648
    for texto in VEREDICTO:
        d.ellipse([78, y + 10, 94, y + 26], fill=COLOR_ACTUAL)
        y = dibujar_punto(d, texto, 120, y, 840)
        y += 24

    pie(d)
    salida = BASE_DIR / f"veredicto_{SLUG}.png"
    img.save(salida)
    print(f"Guardado: {salida}")

# ============================================================
# 7. PROGRAMA PRINCIPAL
#    Descarga fuentes, trae los datos, imprime la tabla en
#    consola (útil para redactar las conclusiones de un jugador
#    nuevo) y genera las dos imágenes.
# ============================================================
if __name__ == "__main__":
    preparar_fuentes()
    stats_actual, stats_anterior = cargar_comparativa()
    datos = filas(stats_actual, stats_anterior)
    print(f"\n{'Métrica':<24} {LABEL_ANTERIOR:>16} {LABEL_ACTUAL:>16}")
    for f in datos:
        print(f"{f['etiqueta']:<24} {fmt(f['ant'], f['dec']):>16} "
              f"{fmt(f['act'], f['dec']):>16}")
    imagen_comparativa(stats_actual, stats_anterior, datos)
    imagen_veredicto(stats_actual, stats_anterior, datos)