# -*- coding: utf-8 -*-
"""
TFM - Recolector de datos PUBLICOS de canales de YouTube (YouTube Data API v3).
No usa OAuth: solo una clave de API. Cuesta ~1 unidad de cuota por llamada
(playlistItems, videos.list y channels.list); NUNCA usa search.list.

  python tfm_recolectar.py --semilla canales_semilla.csv        # captura inicial
  python tfm_recolectar.py --panel                              # captura diaria (panel prospectivo)

Entrada : canales_semilla.csv  con columnas  nicho,canal,idioma   (canal = @handle o id UC...)
Salida  : canales.csv, videos.csv, panel.csv, estado.json
Clave   : variable de entorno YT_API_KEY, o archivo api_key.txt en esta carpeta.
"""
import argparse, csv, datetime as dt, json, os, re, sys, time

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

AQUI = os.path.dirname(os.path.abspath(__file__))
F_SEMILLA = os.path.join(AQUI, "canales_semilla.csv")
F_CANALES = os.path.join(AQUI, "canales.csv")
F_VIDEOS = os.path.join(AQUI, "videos.csv")
F_PANEL = os.path.join(AQUI, "panel.csv")
F_ESTADO = os.path.join(AQUI, "estado.json")

COL_CANALES = ["canal_id", "handle", "titulo", "nicho", "idioma_semilla", "suscriptores",
               "vistas_totales", "n_videos", "pais", "creado", "topics", "uploads_playlist",
               "descripcion_canal", "fecha_captura"]
COL_VIDEOS = ["video_id", "canal_id", "nicho", "titulo", "descripcion", "tags", "publicado",
              "duracion_s", "categoria_id", "idioma", "idioma_audio", "topics", "vistas",
              "likes", "comentarios", "miniatura_url", "es_short", "definicion", "subtitulos",
              "licencia", "made_for_kids", "fecha_captura"]
COL_PANEL = ["video_id", "fecha_captura", "dias_desde_publicacion", "vistas", "likes", "comentarios"]


class Cuota(Exception):
    pass


class API:
    def __init__(self, clave, tope):
        self.yt = build("youtube", "v3", developerKey=clave, cache_discovery=False)
        self.usadas = 0
        self.tope = tope

    def run(self, req):
        if self.usadas >= self.tope:
            raise Cuota("Tope local de cuota alcanzado (%d)." % self.tope)
        for i in range(6):
            try:
                r = req.execute()
                self.usadas += 1
                return r
            except HttpError as e:
                s = e.resp.status
                if s == 403 and b"quota" in (e.content or b"").lower():
                    raise Cuota("La API dice cuota diaria agotada.")
                if s in (429, 500, 503):
                    time.sleep(2 ** i)
                    continue
                raise
        raise RuntimeError("Demasiados reintentos")


def clave_api():
    k = os.environ.get("YT_API_KEY")
    if not k:
        p = os.path.join(AQUI, "api_key.txt")
        if os.path.exists(p):
            k = open(p, encoding="utf-8").read().strip()
    if not k:
        sys.exit("Falta la clave de API: variable YT_API_KEY o archivo api_key.txt")
    return k


def segundos(iso):
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def leer_csv(ruta):
    if not os.path.exists(ruta):
        return []
    with open(ruta, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def anexar(ruta, cols, filas):
    nuevo = not os.path.exists(ruta)
    if not nuevo:
        with open(ruta, newline="", encoding="utf-8") as f:
            cab = next(csv.reader(f), [])
        if cab != cols:
            sys.exit("!! %s tiene otras columnas (version anterior del script). "
                     "Renombralo a prueba_%s o borralo y vuelve a correr." %
                     (os.path.basename(ruta), os.path.basename(ruta)))
    with open(ruta, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        if nuevo:
            w.writeheader()
        w.writerows(filas)


def cargar_estado():
    if os.path.exists(F_ESTADO):
        return json.load(open(F_ESTADO, encoding="utf-8"))
    return {"canales_hechos": []}


def guardar_estado(e):
    json.dump(e, open(F_ESTADO, "w", encoding="utf-8"), indent=1)


def resolver_canal(api, texto):
    texto = texto.strip()
    parte = "snippet,statistics,contentDetails,topicDetails"
    if re.fullmatch(r"UC[\w-]{22}", texto):
        r = api.run(api.yt.channels().list(part=parte, id=texto))
    else:
        r = api.run(api.yt.channels().list(part=parte, forHandle=texto.lstrip("@")))
    return (r.get("items") or [None])[0]


def fila_canal(c, nicho, idioma, hoy):
    sn, st = c["snippet"], c.get("statistics", {})
    return {
        "canal_id": c["id"], "handle": sn.get("customUrl", ""), "titulo": sn.get("title", ""),
        "nicho": nicho, "idioma_semilla": idioma,
        "suscriptores": st.get("subscriberCount", ""), "vistas_totales": st.get("viewCount", ""),
        "n_videos": st.get("videoCount", ""), "pais": sn.get("country", ""),
        "creado": sn.get("publishedAt", "")[:10],
        "topics": "|".join(c.get("topicDetails", {}).get("topicCategories", [])),
        "uploads_playlist": c["contentDetails"]["relatedPlaylists"]["uploads"],
        "descripcion_canal": " ".join(sn.get("description", "").split()),
        "fecha_captura": hoy,
    }


def ids_subidas(api, playlist, maximo):
    ids, token = [], None
    while len(ids) < maximo:
        r = api.run(api.yt.playlistItems().list(part="contentDetails", playlistId=playlist,
                                                maxResults=50, pageToken=token))
        ids += [i["contentDetails"]["videoId"] for i in r.get("items", [])]
        token = r.get("nextPageToken")
        if not token:
            break
    return ids[:maximo]


def detalles_videos(api, ids, canal_id, nicho, hoy, min_seg):
    filas = []
    for i in range(0, len(ids), 50):
        r = api.run(api.yt.videos().list(part="snippet,contentDetails,statistics,topicDetails,status",
                                         id=",".join(ids[i:i + 50])))
        for v in r.get("items", []):
            sn, st = v["snippet"], v.get("statistics", {})
            dur = segundos(v["contentDetails"].get("duration"))
            if dur < min_seg:
                continue
            cd, stt = v["contentDetails"], v.get("status", {})
            filas.append({
                "video_id": v["id"], "canal_id": canal_id, "nicho": nicho,
                "titulo": sn.get("title", ""), "descripcion": sn.get("description", ""),
                "tags": "|".join(sn.get("tags", [])), "publicado": sn.get("publishedAt", ""),
                "duracion_s": dur, "categoria_id": sn.get("categoryId", ""),
                "idioma": sn.get("defaultLanguage", ""), "idioma_audio": sn.get("defaultAudioLanguage", ""),
                "topics": "|".join(v.get("topicDetails", {}).get("topicCategories", [])),
                "vistas": st.get("viewCount", ""), "likes": st.get("likeCount", ""),
                "comentarios": st.get("commentCount", ""),
                "miniatura_url": "https://i.ytimg.com/vi/%s/maxresdefault.jpg" % v["id"],
                "es_short": 1 if dur <= 180 else 0,
                "definicion": cd.get("definition", ""), "subtitulos": cd.get("caption", ""),
                "licencia": cd.get("licensedContent", ""),
                "made_for_kids": stt.get("madeForKids", ""),
                "fecha_captura": hoy,
            })
    return filas


def recolectar_canal(api, playlist, canal_id, nicho, hoy, a, ya):
    """Recorre las subidas (mas recientes primero) hasta juntar --max-por-canal videos
    que pasen el filtro de duracion, o hasta escanear --max-escaneo. Asi un canal con
    muchos Shorts mezclados no se queda con 'solo 20 videos largos'."""
    filas, vistos, token, escaneados = [], set(), None, 0
    while len(filas) < a.max_por_canal and escaneados < a.max_escaneo:
        r = api.run(api.yt.playlistItems().list(part="contentDetails", playlistId=playlist,
                                                maxResults=50, pageToken=token))
        items = r.get("items", [])
        escaneados += len(items)
        ids = []
        for i in items:
            v = i["contentDetails"]["videoId"]
            if v not in vistos and v not in ya:
                vistos.add(v)
                ids.append(v)
        if ids:
            filas += detalles_videos(api, ids, canal_id, nicho, hoy, a.min_segundos)
        token = r.get("nextPageToken")
        if not token:
            break
    return filas[:a.max_por_canal], escaneados


def captura_inicial(api, a):
    hoy = dt.date.today().isoformat()
    semilla = leer_csv(a.semilla)
    if not semilla:
        sys.exit("No hay canales en %s (columnas: nicho,canal,idioma)" % a.semilla)
    estado = cargar_estado()
    hechos = set(estado["canales_hechos"])
    ya_videos = {r["video_id"] for r in leer_csv(F_VIDEOS)}
    for n, s in enumerate(semilla, 1):
        clave = s["canal"].strip()
        if clave in hechos:
            continue
        c = resolver_canal(api, clave)
        if not c:
            print("  ! no encontrado: %s" % clave)
            continue
        try:
            filas, escaneados = recolectar_canal(
                api, c["contentDetails"]["relatedPlaylists"]["uploads"], c["id"], s["nicho"],
                hoy, a, ya_videos)
        except HttpError as e:
            print("  ! %s (%s): no se pudo leer su lista de subidas (¿sin videos publicos?). Se omite." %
                  (c["snippet"]["title"], clave))
            continue
        anexar(F_CANALES, COL_CANALES, [fila_canal(c, s["nicho"], s.get("idioma", ""), hoy)])
        anexar(F_VIDEOS, COL_VIDEOS, filas)
        ya_videos.update(f["video_id"] for f in filas)
        hechos.add(clave)
        estado["canales_hechos"] = sorted(hechos)
        guardar_estado(estado)
        print("[%d/%d] %s (%s): %d videos (de %d revisados) | cuota usada ~%d" %
              (n, len(semilla), c["snippet"]["title"], s["nicho"], len(filas), escaneados, api.usadas))


def panel(api, a):
    """1) agrega videos nuevos de cada canal  2) guarda vistas/likes/comentarios de los videos recientes."""
    hoy_d = dt.date.today()
    hoy = hoy_d.isoformat()
    canales = leer_csv(F_CANALES)
    videos = leer_csv(F_VIDEOS)
    conocidos = {v["video_id"] for v in videos}
    nuevos = 0
    for c in canales:
        try:
            ids = ids_subidas(api, c["uploads_playlist"], 50)
        except HttpError:
            print("  ! sin lista de subidas: %s" % c["titulo"])
            continue
        faltan = [i for i in ids if i not in conocidos]
        if faltan:
            filas = detalles_videos(api, faltan, c["canal_id"], c["nicho"], hoy, a.min_segundos)
            anexar(F_VIDEOS, COL_VIDEOS, filas)
            conocidos.update(f["video_id"] for f in filas)
            videos += filas
            nuevos += len(filas)
    print("Videos nuevos agregados: %d" % nuevos)
    ya_hoy = {r["video_id"] for r in leer_csv(F_PANEL) if r["fecha_captura"] == hoy}
    recientes = []
    for v in videos:
        pub = dt.date.fromisoformat(v["publicado"][:10])
        if (hoy_d - pub).days <= a.dias_panel and v["video_id"] not in ya_hoy:
            recientes.append((v["video_id"], (hoy_d - pub).days))
    filas = []
    for i in range(0, len(recientes), 50):
        lote = recientes[i:i + 50]
        r = api.run(api.yt.videos().list(part="statistics", id=",".join(x[0] for x in lote)))
        dias = dict(lote)
        for v in r.get("items", []):
            st = v.get("statistics", {})
            filas.append({"video_id": v["id"], "fecha_captura": hoy,
                          "dias_desde_publicacion": dias[v["id"]], "vistas": st.get("viewCount", ""),
                          "likes": st.get("likeCount", ""), "comentarios": st.get("commentCount", "")})
    anexar(F_PANEL, COL_PANEL, filas)
    print("Panel: %d videos capturados hoy | cuota usada ~%d" % (len(filas), api.usadas))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--semilla", default=F_SEMILLA)
    ap.add_argument("--panel", action="store_true", help="captura diaria del panel prospectivo")
    ap.add_argument("--max-por-canal", type=int, default=300, help="videos mas recientes por canal")
    ap.add_argument("--min-segundos", type=int, default=181,
                    help="descarta Shorts: duracion minima (los Shorts llegan a 3 min)")
    ap.add_argument("--incluir-shorts", action="store_true",
                    help="no descarta nada por duracion; la columna es_short los marca")
    ap.add_argument("--max-escaneo", type=int, default=1500,
                    help="maximo de videos a revisar por canal buscando largos")
    ap.add_argument("--dias-panel", type=int, default=30, help="edad maxima de videos en el panel")
    ap.add_argument("--cuota", type=int, default=9000, help="tope local de unidades por ejecucion")
    a = ap.parse_args()
    if a.incluir_shorts:
        a.min_segundos = 0
    api = API(clave_api(), a.cuota)
    try:
        panel(api, a) if a.panel else captura_inicial(api, a)
    except Cuota as e:
        print("\n!! %s Vuelve a lanzar el mismo comando manana: continua donde se quedo." % e)
    print("Cuota usada en esta ejecucion: ~%d unidades" % api.usadas)


if __name__ == "__main__":
    main()
