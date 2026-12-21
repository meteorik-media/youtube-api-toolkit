# -*- coding: utf-8 -*-
"""
Baja videos y metricas diarias por video de UN canal de YouTube a CSV.

Uso (una vez por canal, la primera vez abre el navegador para autorizar):
  python yt_bajar.py --canal acards
  python yt_bajar.py --canal acards --actualizar      # re-baja los ultimos 10 dias
  python yt_bajar.py --canal acards --trafico         # ademas: fuentes de trafico por video
  python yt_bajar.py --canal acards --todo            # TODOS los extras (modo data freak)
  python yt_bajar.py --canal acards --extras retencion,paises,busquedas
  python yt_bajar.py --canal acards --sin-impresiones # si quieres saltarte impresiones/CTR

Extras disponibles (un CSV cada uno, por video, de toda su vida):
  trafico, trafico_diario (primeros 30 dias), busquedas (terminos de busqueda de YouTube),
  externo (sitios externos), paises, demografia, dispositivos, sistemas, ubicacion,
  suscritos, compartido, retencion (curva de retencion en 100 puntos).

Salida (misma carpeta):
  videos_<canal>.csv, metricas_<canal>.csv, trafico_<canal>.csv (opcional)

Cambio importante: las metricas van en GRUPOS independientes. Si un grupo falla
para un video (p. ej. impresiones/CTR en un Short), solo ESE grupo queda vacio
(null) para ese video; ya no se degrada todo el canal a metricas basicas.
"""
import argparse, csv, datetime as dt, json, os, re, sys, time

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

AQUI = os.path.dirname(os.path.abspath(__file__))
SECRET = os.path.join(AQUI, "client_secret.json")
SCOPES = [
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]

# (nombre, metricas, obligatorio)
GRUPOS = [
    ("core", ["views", "estimatedMinutesWatched", "averageViewDuration",
              "averageViewPercentage", "subscribersGained", "subscribersLost",
              "likes", "dislikes", "comments", "shares"], True),
    ("playlists", ["videosAddedToPlaylists", "videosRemovedFromPlaylists"], False),
    ("impresiones", ["videoThumbnailImpressions", "videoThumbnailImpressionsClickRate"], False),
]
COLS_METRICAS = [m for _, ms, _ in GRUPOS for m in ms]
CAB_METRICAS = ["video_id", "fecha", "dias_desde_publicacion"] + COLS_METRICAS

# las 5 primeras columnas se mantienen igual que antes para no romper Power BI
CAB_VIDEOS = ["video_id", "titulo", "publicado", "privacidad", "duracion",
              "duracion_s", "es_short", "descripcion", "tags", "categoria_id", "idioma",
              "idioma_audio", "definicion", "subtitulos", "licencia", "made_for_kids",
              "topics", "vistas_total", "likes_total", "comentarios_total", "miniatura_url",
              "es_stream", "tipo_contenido"]
UMBRAL_SHORT = 180  # s; aprox. (los Shorts llegan a 3 min, un video largo de 2:30 cuenta como short)
VENTANA_ACTUALIZAR = 10  # dias


def credenciales(canal):
    token = os.path.join(AQUI, "token_%s.json" % canal)
    creds = None
    if os.path.exists(token):
        creds = Credentials.from_authorized_user_file(token, SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception:
                creds = None
        if not creds or not creds.valid:
            flow = InstalledAppFlow.from_client_secrets_file(SECRET, SCOPES)
            print(">> Se abre el navegador. Elige la identidad del canal '%s'." % canal)
            creds = flow.run_local_server(port=0, prompt="consent")
        with open(token, "w") as f:
            f.write(creds.to_json())
    return creds


def segundos(iso):
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def una_linea(t):
    # Power BI ("Combinar archivos") rompe con saltos de linea dentro de un campo
    return re.sub(r"\s+", " ", t or "").strip()


def listar_videos(yt, esperado=None):
    ch = yt.channels().list(part="snippet,contentDetails", mine=True).execute()
    if not ch.get("items"):
        sys.exit("No se encontro el canal con esta autorizacion.")
    canal = ch["items"][0]
    handle = canal["snippet"].get("customUrl", "")
    print("Canal autorizado: %s | handle: %s | id: %s" %
          (canal["snippet"]["title"], handle, canal["id"]))
    if esperado:
        e = esperado.lower().lstrip("@")
        if e not in (handle.lower().lstrip("@"), canal["id"].lower(),
                     canal["snippet"]["title"].lower()):
            sys.exit("\n!! No coincide con el canal esperado '%s'. Para: borra "
                     "token_<canal>.json y vuelve a autorizar eligiendo otra identidad." % esperado)
    uploads = canal["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, vistos, token = [], set(), None
    while True:
        r = yt.playlistItems().list(part="contentDetails", playlistId=uploads,
                                    maxResults=50, pageToken=token).execute()
        for i in r["items"]:
            v = i["contentDetails"]["videoId"]
            if v not in vistos:          # la playlist repite items al paginar
                vistos.add(v)
                ids.append(v)
        token = r.get("nextPageToken")
        if not token:
            break
    videos = []
    for i in range(0, len(ids), 50):
        r = yt.videos().list(part="snippet,status,contentDetails,statistics,topicDetails,liveStreamingDetails",
                             id=",".join(ids[i:i + 50])).execute()
        for v in r["items"]:
            sn, st, cd = v["snippet"], v.get("statistics", {}), v["contentDetails"]
            dur = segundos(cd.get("duration"))
            stream = 1 if v.get("liveStreamingDetails") else 0
            corto = 1 if dur <= UMBRAL_SHORT else 0
            videos.append({
                "video_id": v["id"],
                "titulo": sn["title"],
                "publicado": sn["publishedAt"][:10],
                "privacidad": v["status"]["privacyStatus"],
                "duracion": cd["duration"],
                "duracion_s": dur,
                "es_short": 1 if dur <= UMBRAL_SHORT else 0,
                "descripcion": una_linea(sn.get("description")),
                "tags": "|".join(sn.get("tags", [])),
                "categoria_id": sn.get("categoryId", ""),
                "idioma": sn.get("defaultLanguage", ""),
                "idioma_audio": sn.get("defaultAudioLanguage", ""),
                "definicion": cd.get("definition", ""),
                "subtitulos": cd.get("caption", ""),
                "licencia": cd.get("licensedContent", ""),
                "made_for_kids": v["status"].get("madeForKids", ""),
                "topics": "|".join(v.get("topicDetails", {}).get("topicCategories", [])),
                "vistas_total": st.get("viewCount", ""),
                "likes_total": st.get("likeCount", ""),
                "comentarios_total": st.get("commentCount", ""),
                "miniatura_url": "https://i.ytimg.com/vi/%s/maxresdefault.jpg" % v["id"],
                "es_stream": stream,
                "tipo_contenido": "Stream" if stream else ("Short" if corto else "Video"),
            })
    print("Videos encontrados: %d (shorts por duracion <= %d s: %d)" %
          (len(videos), UMBRAL_SHORT, sum(v["es_short"] for v in videos)))
    return videos


def es_cuota(e):
    return e.resp.status == 403 and b"quota" in (e.content or b"").lower()


def consultar(an, video_id, desde, hasta, metricas, dimensions="day", sort="day",
              filtro="", maxr=None):
    kw = dict(ids="channel==MINE", startDate=desde, endDate=hasta,
              metrics=",".join(metricas), dimensions=dimensions,
              filters="video==" + video_id + filtro)
    if sort:
        kw["sort"] = sort
    if maxr:
        kw["maxResults"] = maxr
    for intento in range(6):
        try:
            return an.reports().query(**kw).execute()
        except HttpError as e:
            if e.resp.status in (429, 500, 503):
                time.sleep(2 ** intento)
                continue
            raise
    raise RuntimeError("Demasiados reintentos")


def metricas_de_video(an, vid, desde, hasta, sin_impresiones, fallos):
    """Devuelve {fecha: {metrica: valor}} o None si falla el grupo obligatorio.
    Un grupo opcional que falla deja esas columnas vacias (null)."""
    datos = {}
    for nombre, ms, obligatorio in GRUPOS:
        if nombre == "impresiones" and sin_impresiones:
            continue
        try:
            res = consultar(an, vid, desde, hasta, ms)
        except HttpError as e:
            if es_cuota(e):
                raise
            if obligatorio:
                print("  ! %s (%s): %s" % (vid, nombre, e))
                return None
            fallos[nombre] = fallos.get(nombre, 0) + 1
            continue
        for fila in res.get("rows", []):
            datos.setdefault(fila[0], {}).update(zip(ms, fila[1:]))
    return datos


def guardar(ruta, cab, filas):
    tmp = ruta + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cab)
        for vid in filas:
            w.writerows(filas[vid])
    os.replace(tmp, ruta)


# nombre: (dimensiones, metricas, sort, filtro extra, maxResults)
REPORTES = {
    "trafico": ("insightTrafficSourceType", ["views", "estimatedMinutesWatched"], "-views", "", None),
    "trafico_diario": ("day,insightTrafficSourceType", ["views", "estimatedMinutesWatched"], "day", "", None),
    "busquedas": ("insightTrafficSourceDetail", ["views", "estimatedMinutesWatched"], "-views",
                  ";insightTrafficSourceType==YT_SEARCH", 25),
    "externo": ("insightTrafficSourceDetail", ["views", "estimatedMinutesWatched"], "-views",
                ";insightTrafficSourceType==EXT_URL", 25),
    "paises": ("country", ["views", "estimatedMinutesWatched", "averageViewDuration"], "-views", "", 50),
    "demografia": ("ageGroup,gender", ["viewerPercentage"], "ageGroup,gender", "", None),
    "dispositivos": ("deviceType", ["views", "estimatedMinutesWatched"], "-views", "", None),
    "sistemas": ("operatingSystem", ["views", "estimatedMinutesWatched"], "-views", "", None),
    "ubicacion": ("insightPlaybackLocationType", ["views", "estimatedMinutesWatched"], "-views", "", None),
    "suscritos": ("subscribedStatus", ["views", "estimatedMinutesWatched"], "-views", "", None),
    "compartido": ("sharingService", ["shares"], "-shares", "", None),
    "retencion": ("elapsedVideoTimeRatio", ["audienceWatchRatio", "relativeRetentionPerformance"],
                  "elapsedVideoTimeRatio", "", None),
}


def correr_extras(an, videos, canal, nombres, dias_trafico):
    """Reportes extra por video (acumulado de su vida). Cada uno escribe su CSV y es
    reanudable: lo ya bajado se salta. Un video sin soporte para un reporte se marca
    como hecho (no se reintenta); cuota agotada para todo y guarda el avance."""
    hoy = dt.date.today()
    ruta_estado = os.path.join(AQUI, "extras_estado_%s.json" % canal)
    estado = json.load(open(ruta_estado, encoding="utf-8")) if os.path.exists(ruta_estado) else {}
    for nombre in nombres:
        dims, ms, sort, filtro, maxr = REPORTES[nombre]
        ruta = os.path.join(AQUI, "%s_%s.csv" % (nombre, canal))
        hechos = set(estado.get(nombre, []))
        nuevo = not os.path.exists(ruta)
        sin_datos = 0
        print("== %s ==" % nombre)
        with open(ruta, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if nuevo:
                w.writerow(["video_id"] + dims.split(",") + ms)
            for n, v in enumerate(videos, 1):
                vid = v["video_id"]
                if vid in hechos:
                    continue
                pub = dt.date.fromisoformat(v["publicado"])
                hasta = hoy
                if nombre == "trafico_diario":
                    hasta = min(hoy, pub + dt.timedelta(days=dias_trafico))
                try:
                    res = consultar(an, vid, pub.isoformat(), hasta.isoformat(), ms,
                                    dimensions=dims, sort=sort, filtro=filtro, maxr=maxr)
                except HttpError as e:
                    if es_cuota(e):
                        estado[nombre] = sorted(hechos)
                        json.dump(estado, open(ruta_estado, "w", encoding="utf-8"))
                        print("!! Cuota agotada. Vuelve a correr el mismo comando; continua donde se quedo.")
                        return
                    if e.resp.status in (400, 403, 404):
                        hechos.add(vid)   # no soportado para este video; no reintentar
                        sin_datos += 1
                        continue
                    raise
                filas = res.get("rows", [])
                if not filas:
                    sin_datos += 1
                for fila in filas:
                    w.writerow([vid] + fila)
                hechos.add(vid)
                if n % 50 == 0:
                    f.flush()
                    estado[nombre] = sorted(hechos)
                    json.dump(estado, open(ruta_estado, "w", encoding="utf-8"))
                    print("  %s: van %d de %d" % (nombre, n, len(videos)))
                time.sleep(0.05)
        estado[nombre] = sorted(hechos)
        json.dump(estado, open(ruta_estado, "w", encoding="utf-8"))
        print("  %s listo -> %s (videos sin datos o sin soporte: %d)" %
              (nombre, os.path.basename(ruta), sin_datos))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--canal", required=True, help="nombre corto: acards, starclacks...")
    ap.add_argument("--desde", default="2012-01-01")
    ap.add_argument("--actualizar", action="store_true")
    ap.add_argument("--sin-impresiones", action="store_true",
                    help="no pedir impresiones/CTR (mas rapido)")
    ap.add_argument("--trafico", action="store_true",
                    help="atajo de --extras trafico (fuentes de trafico por video)")
    ap.add_argument("--extras", default="",
                    help="lista separada por comas: " + ",".join(REPORTES))
    ap.add_argument("--todo", action="store_true", help="todos los extras")
    ap.add_argument("--dias-trafico", type=int, default=30,
                    help="ventana de trafico_diario desde la publicacion (dias)")
    ap.add_argument("--esperado", default=None,
                    help="handle (@thepinkyprom), id UC... o titulo del canal; para si no coincide")
    a = ap.parse_args()

    creds = credenciales(a.canal)
    yt = build("youtube", "v3", credentials=creds)
    an = build("youtubeAnalytics", "v2", credentials=creds)

    videos = listar_videos(yt, a.esperado)
    pv = os.path.join(AQUI, "videos_%s.csv" % a.canal)
    with open(pv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CAB_VIDEOS)
        w.writeheader(); w.writerows(videos)

    pm = os.path.join(AQUI, "metricas_%s.csv" % a.canal)
    hoy = dt.date.today().isoformat()
    filas = {}
    if os.path.exists(pm):
        cab, previas_filas = None, []
        with open(pm, newline="", encoding="utf-8") as f:
            rd = csv.reader(f)
            cab = next(rd, None)
            if cab == CAB_METRICAS:
                previas_filas = list(rd)
        # el archivo ya esta cerrado aqui (Windows no deja renombrar uno abierto)
        if cab != CAB_METRICAS:
            viejo = pm + ".bak"
            try:
                os.replace(pm, viejo)
            except PermissionError:
                sys.exit("\n!! No puedo renombrar %s: esta abierto en otro programa "
                         "(Power BI, Excel, el visor...). Cierralo y vuelve a correr." %
                         os.path.basename(pm))
            print("El archivo de metricas tenia otras columnas; lo guarde como %s y bajo todo de nuevo."
                  % os.path.basename(viejo))
        else:
            for r in previas_filas:
                filas.setdefault(r[0], []).append(r)

    fallos, hechos = {}, 0
    try:
        for n, v in enumerate(videos, 1):
            vid = v["video_id"]
            previas = filas.get(vid, [])
            desde = max(v["publicado"], a.desde)
            if previas:
                if not a.actualizar:
                    continue
                ult = max(r[1] for r in previas)
                corte = (dt.date.fromisoformat(ult) - dt.timedelta(days=VENTANA_ACTUALIZAR)).isoformat()
                desde = max(desde, corte)
                previas = [r for r in previas if r[1] < desde]
            datos = metricas_de_video(an, vid, desde, hoy, a.sin_impresiones, fallos)
            if datos is None:
                continue
            pub = dt.date.fromisoformat(v["publicado"])
            nuevas = []
            for fecha in sorted(datos):
                dias = (dt.date.fromisoformat(fecha) - pub).days
                nuevas.append([vid, fecha, dias] + [datos[fecha].get(m, "") for m in COLS_METRICAS])
            filas[vid] = previas + [[str(x) for x in r] for r in nuevas]
            hechos += 1
            if n % 25 == 0 or n == len(videos):
                print("Van %d de %d" % (n, len(videos)))
                guardar(pm, CAB_METRICAS, filas)
            time.sleep(0.05)
    except HttpError as e:
        if es_cuota(e):
            print("\n!! Cuota diaria de la API agotada. Vuelve a correr el mismo comando manana.")
        else:
            raise
    guardar(pm, CAB_METRICAS, filas)
    if fallos:
        print("Videos sin datos en grupos opcionales (quedan vacios): %s" % fallos)
    print("Listo. Videos procesados esta vez: %d. Archivos: %s y %s" % (hechos, pv, pm))
    nombres = list(REPORTES) if a.todo else [x.strip() for x in a.extras.split(",") if x.strip()]
    if a.trafico and "trafico" not in nombres:
        nombres.append("trafico")
    malos = [x for x in nombres if x not in REPORTES]
    if malos:
        sys.exit("Extras desconocidos: %s. Disponibles: %s" % (malos, ", ".join(REPORTES)))
    if nombres:
        correr_extras(an, videos, a.canal, nombres, a.dias_trafico)


if __name__ == "__main__":
    main()
