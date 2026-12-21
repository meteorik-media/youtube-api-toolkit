# -*- coding: utf-8 -*-
"""
TFM - Descubrimiento de canales candidatos (YouTube Data API v3, solo clave de API).

Busca canales por nicho, los mide (suscriptores, pais, actividad) y los reparte en 3 tamanos:
chico / mediano / grande. Al final deja un CSV para revisar y exporta canales_semilla.csv.

  python tfm_descubrir.py --buscar          # search.list (100 unidades c/u). Reanudable.
  python tfm_descubrir.py --agregar mis_canales.csv   # agrega canales a mano (nicho,canal)
  python tfm_descubrir.py --enriquecer      # channels.list + playlistItems (1 unidad c/u)
  python tfm_descubrir.py --auto 30         # marca 30 canales por nicho (--sin-tamano: sin repartir por tamano)
  python tfm_descubrir.py --resumen         # tabla nicho x tamano (cuantos hay / marcados)
  python tfm_descubrir.py --exportar        # escribe canales_semilla.csv con los marcados

Sin banderas hace --buscar y luego --enriquecer.
Entrada : nichos_consultas.csv  (nicho,rol,tipo,consulta)
          tipo = canal (busca canales) | video (busca videos recientes) |
                 categoria (consulta = id de categoria oficial de YT; sin palabras, por ventanas de tiempo)
Salida  : descubiertos.csv (ids crudos), candidatos.csv (para revisar), estado_descubrir.json
Clave   : variable YT_API_KEY o archivo api_key.txt en esta carpeta.
"""
import argparse, csv, datetime as dt, json, math, os, re, sys, time

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

AQUI = os.path.dirname(os.path.abspath(__file__))
F_CONSULTAS = os.path.join(AQUI, "nichos_consultas.csv")
F_DESC = os.path.join(AQUI, "descubiertos.csv")
F_CAND = os.path.join(AQUI, "candidatos.csv")
F_ESTADO = os.path.join(AQUI, "estado_descubrir.json")
F_SEMILLA = os.path.join(AQUI, "canales_semilla.csv")
F_CANALES = os.path.join(AQUI, "canales.csv")

REGIONES = ["MX", "ES", "AR", "CO", "CL", "PE"]
PAISES_ES = {"MX", "ES", "AR", "CO", "CL", "PE", "VE", "EC", "UY", "BO", "PY", "CR", "PA", "GT",
             "HN", "SV", "NI", "DO", "CU", "PR"}
# Canales propios de Alan: nunca entran al TFM
PROPIOS_HANDLES = {"itsmereach", "a_cards", "provideospro_", "alancards", "starsinstudios",
                   "thepinkyprom"}
PALABRAS_ES = set("el la los las un una unos unas de del y o que en con por para es son como mas "
                  "pero se su sus al lo este esta estos estas muy todo todos bienvenidos canal "
                  "videos aqui nuestro mi te tu si no ya".split())

COL_DESC = ["canal_id", "nicho", "tipo", "consulta", "region", "fecha"]
COL_CAND = ["seleccionar", "nicho", "rol", "tamano", "canal_id", "handle", "titulo", "suscriptores",
            "vistas_totales", "n_videos", "pais", "idioma_canal", "pista_es", "es_ok", "es_musica",
            "kids", "dias_desde_ultima", "subidas_90d", "n_consultas", "descripcion_corta",
            "creado", "fecha_captura", "metodos", "topics"]


class Cuota(Exception):
    pass


class API:
    def __init__(self, clave, tope):
        self.yt = build("youtube", "v3", developerKey=clave, cache_discovery=False)
        self.usadas = 0
        self.tope = tope

    def run(self, req, costo=1):
        if self.usadas + costo > self.tope:
            raise Cuota("Tope local de cuota alcanzado (%d de %d)." % (self.usadas, self.tope))
        for i in range(6):
            try:
                r = req.execute()
                self.usadas += costo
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


def leer_csv(ruta):
    if not os.path.exists(ruta):
        return []
    with open(ruta, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def escribir_csv(ruta, cols, filas):
    tmp = ruta + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(filas)
    os.replace(tmp, ruta)


def anexar(ruta, cols, filas):
    nuevo = not os.path.exists(ruta)
    with open(ruta, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        if nuevo:
            w.writeheader()
        w.writerows(filas)


def cargar_estado():
    if os.path.exists(F_ESTADO):
        return json.load(open(F_ESTADO, encoding="utf-8"))
    return {"busquedas": []}


def guardar_estado(e):
    json.dump(e, open(F_ESTADO, "w", encoding="utf-8"), indent=1)


def rango(txt):
    a, b = txt.replace("k", "000").replace("K", "000").replace("m", "000000") \
        .replace("M", "000000").split("-")
    return int(a), int(b)


def ahora():
    return dt.datetime.now(dt.timezone.utc)


def parse_fecha(s):
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


# ---------------------------------------------------------------- BUSCAR
def plan_busquedas(paginas, ventanas, regiones_cat=None):
    """Una busqueda por (consulta, region rotando, pagina). Cada una cuesta 100 unidades."""
    filas = leer_csv(F_CONSULTAS)
    if not filas:
        sys.exit("Falta nichos_consultas.csv (nicho,rol,tipo,consulta).")
    plan = []
    por_nicho = {}
    for f in filas:
        n = por_nicho.setdefault(f["nicho"], 0)
        region = REGIONES[n % len(REGIONES)]
        por_nicho[f["nicho"]] += 1
        tipo = f["tipo"].strip().lower()
        if tipo == "categoria":
            for reg in (regiones_cat or [region]):
                for v in range(ventanas):
                    plan.append({"nicho": f["nicho"], "tipo": tipo, "consulta": f["consulta"].strip(),
                                 "region": reg, "pagina": 0, "ventana": v})
            continue
        for p in range(paginas):
            plan.append({"nicho": f["nicho"], "tipo": tipo, "consulta": f["consulta"].strip(),
                         "region": region, "pagina": p, "ventana": 0})
    # intercala nichos para que, si se corta, todos tengan algo
    plan.sort(key=lambda x: (x["pagina"], x["consulta"] == "", hash(x["nicho"]) % 997))
    ordenado, vistos = [], {}
    for x in plan:
        vistos.setdefault(x["nicho"], []).append(x)
    while any(vistos.values()):
        for n in list(vistos):
            if vistos[n]:
                ordenado.append(vistos[n].pop(0))
    return ordenado


def clave_de(p, con_pagina=True):
    partes = [p["nicho"], p["tipo"], p["consulta"], p["region"]]
    if con_pagina:
        partes.append(str(p["pagina"]))
    partes.append(str(p.get("ventana", 0)))
    return "|".join(partes)


def buscar(api, paginas, dias_video, ventanas, dias_cat, max_busq=None, solo_nichos=None, solo_tipos=None,
           regiones_cat=None):
    estado = cargar_estado()
    hechas = set(estado["busquedas"])
    plan = plan_busquedas(paginas, ventanas, regiones_cat)
    if solo_nichos:
        plan = [p for p in plan if p["nicho"] in solo_nichos]
    if solo_tipos:
        plan = [p for p in plan if p["tipo"] in solo_tipos]
    pend = [p for p in plan if clave_de(p) not in hechas]
    if max_busq is not None:
        pend = pend[:max_busq]
    print("Busquedas pendientes en esta corrida: %d (~%d unidades)" % (len(pend), len(pend) * 100))
    print("Busquedas planeadas: %d | hechas: %d | pendientes: %d (100 unidades c/u)" %
          (len(plan), len(plan) - len(pend), len(pend)))
    desde = (ahora() - dt.timedelta(days=dias_video)).strftime("%Y-%m-%dT%H:%M:%SZ")
    tokens = estado.setdefault("tokens", {})
    nuevos_total = 0
    try:
        for p in pend:
            clave = clave_de(p)
            base = clave_de(p, con_pagina=False)
            if p["pagina"] > 0 and base not in tokens:
                estado["busquedas"].append(clave)  # no hay pagina siguiente
                continue
            args = dict(part="snippet", maxResults=50, regionCode=p["region"],
                        relevanceLanguage="es")
            if p["tipo"] != "categoria":
                args["q"] = p["consulta"]
            if p["tipo"] == "categoria":
                largo = max(1, dias_cat // max(1, ventanas))
                fin = ahora() - dt.timedelta(days=largo * p["ventana"])
                ini = fin - dt.timedelta(days=largo)
                if p["consulta"] not in ("", "0", "ninguna", "ghost"):
                    args["videoCategoryId"] = p["consulta"]   # "0" = sin categoria (ghost)
                args.update(type="video", videoDuration="medium",
                            publishedAfter=ini.strftime("%Y-%m-%dT%H:%M:%SZ"),
                            publishedBefore=fin.strftime("%Y-%m-%dT%H:%M:%SZ"), order="date")
            elif p["tipo"] == "video":
                args.update(type="video", videoDuration="medium", publishedAfter=desde,
                            order="relevance")
            else:
                args.update(type="channel", order="relevance")
            if p["pagina"] > 0:
                args["pageToken"] = tokens[base]
            r = api.run(api.yt.search().list(**args), costo=100)
            ids = []
            for it in r.get("items", []):
                cid = it.get("snippet", {}).get("channelId") or it.get("id", {}).get("channelId")
                if cid:
                    ids.append(cid)
            if r.get("nextPageToken"):
                tokens[base] = r["nextPageToken"]
            else:
                tokens.pop(base, None)
            hoy = ahora().strftime("%Y-%m-%d")
            anexar(F_DESC, COL_DESC, [{"canal_id": c, "nicho": p["nicho"], "tipo": p["tipo"],
                                       "consulta": p["consulta"], "region": p["region"],
                                       "fecha": hoy} for c in ids])
            estado["busquedas"].append(clave)
            guardar_estado(estado)
            nuevos_total += len(ids)
            print("  [%s/%s] %s%s (%s) -> %d canales | cuota usada %d" %
                  (p["nicho"], p["tipo"], p["consulta"],
                   (" v%d" % p["ventana"]) if p["tipo"] == "categoria" else "",
                   p["region"], len(ids), api.usadas))
    except Cuota as e:
        print("\n!! %s\nVuelve a lanzar el MISMO comando manana: continua donde se quedo." % e)
    guardar_estado(estado)
    print("Busqueda terminada por ahora. Cuota usada: %d. Resultados anotados: %d" %
          (api.usadas, nuevos_total))


# ---------------------------------------------------------------- AGREGAR
def agregar(api, archivo):
    """Archivo CSV con columnas nicho,canal (canal = @handle, id UC... o URL del canal)."""
    if not os.path.exists(archivo):
        sys.exit("No existe %s" % archivo)
    hoy = ahora().strftime("%Y-%m-%d")
    out = []
    for f in leer_csv(archivo):
        texto = (f.get("canal") or "").strip()
        nicho = (f.get("nicho") or "").strip()
        if not texto or not nicho:
            continue
        m = re.search(r"(UC[\w-]{22})", texto)
        try:
            if m:
                r = api.run(api.yt.channels().list(part="id", id=m.group(1)))
            else:
                h = texto.rstrip("/").split("/")[-1]
                h = h if h.startswith("@") else "@" + h
                r = api.run(api.yt.channels().list(part="id", forHandle=h))
        except HttpError as e:
            print("  error con %s: %s" % (texto, e))
            continue
        items = r.get("items", [])
        if not items:
            print("  no encontrado: %s" % texto)
            continue
        out.append({"canal_id": items[0]["id"], "nicho": nicho, "tipo": "manual",
                    "consulta": texto, "region": "", "fecha": hoy})
        print("  ok: %s -> %s (%s)" % (texto, items[0]["id"], nicho))
    anexar(F_DESC, COL_DESC, out)
    print("%d canales agregados. Ahora corre --enriquecer (los deja marcados como 'manual')." % len(out))


# ------------------------------------------------------------- ENRIQUECER
def pista_espanol(texto):
    pal = re.findall(r"[a-záéíóúñü]+", (texto or "").lower())
    if len(pal) < 5:
        return 0.0
    sin_acentos = [p.translate(str.maketrans("áéíóúü", "aeiouu")) for p in pal]
    return round(sum(1 for p in sin_acentos if p in PALABRAS_ES) / len(pal), 3)


def enriquecer(api, rangos, min_videos):
    desc = leer_csv(F_DESC)
    if not desc:
        sys.exit("No hay descubiertos.csv: corre primero --buscar.")
    existentes = {r["canal_id"]: r for r in leer_csv(F_CAND)}
    origen = {}
    for d in desc:
        o = origen.setdefault(d["canal_id"], {"consultas": set(), "nichos": {}, "tipos": set()})
        o["consultas"].add(d["nicho"] + "|" + d["consulta"])
        o["tipos"].add(d["tipo"])
        if d["tipo"] == "manual":
            o["manual_nicho"] = d["nicho"]
        o["nichos"][d["nicho"]] = o["nichos"].get(d["nicho"], 0) + 1
    roles = {r["nicho"]: r["rol"] for r in leer_csv(F_CONSULTAS)}
    propios_ids = {r["canal_id"] for r in leer_csv(F_CANALES) if r.get("nicho") == "prueba"}

    for cid, o in origen.items():   # canal ya medido y luego agregado a mano
        if cid in existentes and o.get("manual_nicho"):
            existentes[cid]["seleccionar"] = "manual"
            existentes[cid]["nicho"] = o["manual_nicho"]
        if cid in existentes:
            existentes[cid]["metodos"] = "|".join(sorted(o["tipos"]))
    pendientes = [c for c in origen if c not in existentes and c not in propios_ids]
    print("Canales unicos descubiertos: %d | nuevos por medir: %d" % (len(origen), len(pendientes)))
    hoy = ahora()
    filas = list(existentes.values())
    try:
        for i in range(0, len(pendientes), 50):
            lote = pendientes[i:i + 50]
            r = api.run(api.yt.channels().list(
                part="snippet,statistics,contentDetails,topicDetails,status",
                id=",".join(lote), maxResults=50))
            for it in r.get("items", []):
                sn, st = it.get("snippet", {}), it.get("statistics", {})
                if st.get("hiddenSubscriberCount") or "subscriberCount" not in st:
                    continue
                cid = it["id"]
                handle = (sn.get("customUrl") or "").lstrip("@")
                if handle.lower() in PROPIOS_HANDLES:
                    print("  (omitido, es canal propio: @%s)" % handle)
                    continue
                subs = int(st["subscriberCount"])
                nicho = origen[cid].get("manual_nicho") or max(origen[cid]["nichos"],
                                                              key=origen[cid]["nichos"].get)
                manual = bool(origen[cid].get("manual_nicho"))
                tam = ""
                for nombre, (a, b) in rangos.items():
                    if a <= subs <= b:
                        tam = nombre
                topics = "|".join(it.get("topicDetails", {}).get("topicCategories", []))
                fila = {
                    "seleccionar": "manual" if manual else "", "nicho": nicho, "rol": roles.get(nicho, "entrena"),
                    "tamano": tam, "canal_id": cid, "handle": handle,
                    "titulo": sn.get("title", ""), "suscriptores": subs,
                    "vistas_totales": st.get("viewCount", ""), "n_videos": st.get("videoCount", ""),
                    "pais": sn.get("country", ""), "idioma_canal": sn.get("defaultLanguage", ""),
                    "pista_es": pista_espanol(sn.get("title", "") + " " + sn.get("description", "")),
                    "es_musica": 1 if re.search(r"/Music|_music", topics) else 0,
                    "kids": 1 if it.get("status", {}).get("madeForKids") else 0,
                    "dias_desde_ultima": "", "subidas_90d": "",
                    "n_consultas": len(origen[cid]["consultas"]),
                    "descripcion_corta": re.sub(r"\s+", " ", sn.get("description", ""))[:120],
                    "creado": (sn.get("publishedAt") or "")[:10],
                    "fecha_captura": hoy.strftime("%Y-%m-%d"),
                    "metodos": "|".join(sorted(origen[cid]["tipos"])), "topics": topics,
                    "_uploads": it.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads", ""),
                }
                idi = (fila["idioma_canal"] or "").lower()
                fila["es_ok"] = 1 if (idi.startswith("es") or fila["pista_es"] >= 0.15 or
                                      (fila["pais"] in PAISES_ES and fila["pista_es"] >= 0.08)) else 0
                filas.append(fila)
            print("  canales medidos: %d | cuota usada %d" % (len(filas), api.usadas))
        # actividad: solo canales que caen en algun tamano y pasan filtros baratos
        por_medir = [f for f in filas if f.get("dias_desde_ultima") in ("", None) and (
                     f.get("seleccionar") == "manual" or
                     ((SIN_TAMANO or f.get("tamano")) and (CUALQUIER_IDIOMA or str(f.get("es_ok")) == "1") and str(f.get("es_musica")) == "0"
                      and str(f.get("kids")) == "0"
                      and (f["n_videos"] == "" or int(f["n_videos"] or 0) >= min_videos)))]
        print("Midiendo actividad de %d canales (1 unidad c/u)..." % len(por_medir))
        for n, f in enumerate(por_medir):
            up = f.get("_uploads") or ("UU" + f["canal_id"][2:])
            try:
                r = api.run(api.yt.playlistItems().list(part="contentDetails", playlistId=up,
                                                         maxResults=50))
            except Cuota:
                raise
            except HttpError:
                f["dias_desde_ultima"] = 9999
                f["subidas_90d"] = 0
                continue
            fechas = [parse_fecha(x["contentDetails"].get("videoPublishedAt", ""))
                      for x in r.get("items", [])]
            fechas = [d for d in fechas if d]
            f["dias_desde_ultima"] = (hoy - max(fechas)).days if fechas else 9999
            f["subidas_90d"] = sum(1 for d in fechas if (hoy - d).days <= 90)
            if n % 100 == 99:
                escribir_csv(F_CAND, COL_CAND, filas)
    except Cuota as e:
        print("\n!! %s\nVuelve a lanzar el MISMO comando manana." % e)
    escribir_csv(F_CAND, COL_CAND, filas)
    print("candidatos.csv guardado con %d canales. Cuota usada: %d" % (len(filas), api.usadas))


# ------------------------------------------------------------------- AUTO
def centro(rangos, tam):
    a, b = rangos[tam]
    return math.sqrt(a * b)


CUALQUIER_IDIOMA = False   # --cualquier-idioma: no exigir es_ok
SIN_TAMANO = False   # --sin-tamano: no usar los 3 tamanos para medir ni para elegir


def auto(rangos, por_nicho, max_dias, min_subidas, min_videos, rehacer):
    filas = leer_csv(F_CAND)
    if not filas:
        sys.exit("No hay candidatos.csv: corre --enriquecer.")
    por_tam = max(1, por_nicho // len(rangos))
    if rehacer:
        for f in filas:
            if f["seleccionar"] == "auto":
                f["seleccionar"] = ""

    def apto(f):
        try:
            return ((SIN_TAMANO or f["tamano"]) and (CUALQUIER_IDIOMA or f["es_ok"] == "1") and f["es_musica"] == "0" and f["kids"] == "0"
                    and f["dias_desde_ultima"] != "" and int(f["dias_desde_ultima"]) <= max_dias
                    and int(f["subidas_90d"] or 0) >= min_subidas
                    and int(f["n_videos"] or 0) >= min_videos)
        except ValueError:
            return False

    marcados = 0
    if SIN_TAMANO:
        for nicho in sorted({f["nicho"] for f in filas}):
            ya = [f for f in filas if f["nicho"] == nicho and f["seleccionar"]
                  and f["seleccionar"].lower() not in ("no", "n")]
            falta = por_nicho - len(ya)
            if falta <= 0:
                continue
            cand = [f for f in filas if f["nicho"] == nicho and apto(f) and not f["seleccionar"]]
            cand.sort(key=lambda f: (-float(f["pista_es"] or 0) // 0.1, -int(f["n_consultas"] or 0),
                                     -int(f["suscriptores"] or 0)))
            for f in cand[:falta]:
                f["seleccionar"] = "auto"
                marcados += 1
        escribir_csv(F_CAND, COL_CAND, filas)
        print("Marcados %d canales nuevos como 'auto' (sin filtrar por tamano).\n" % marcados)
        for nicho in sorted({f["nicho"] for f in filas}):
            n = sum(1 for f in filas if f["nicho"] == nicho and f["seleccionar"]
                    and f["seleccionar"].lower() not in ("no", "n"))
            print("%-24s %d marcados%s" % (nicho, n, "  <-- FALTAN" if n < por_nicho else ""))
        return
    for nicho in sorted({f["nicho"] for f in filas}):
        for tam in rangos:
            ya = [f for f in filas if f["nicho"] == nicho and f["tamano"] == tam and f["seleccionar"]
                  and f["seleccionar"].lower() not in ("no", "n")]
            falta = por_tam - len(ya)
            if falta <= 0:
                continue
            c = math.log(centro(rangos, tam))
            cand = [f for f in filas if f["nicho"] == nicho and f["tamano"] == tam and apto(f)
                    and not f["seleccionar"]]
            cand.sort(key=lambda f: (-float(f["pista_es"] or 0) // 0.1,
                                     abs(math.log(max(1, int(f["suscriptores"]))) - c)))
            for f in cand[:falta]:
                f["seleccionar"] = "auto"
                marcados += 1
    escribir_csv(F_CAND, COL_CAND, filas)
    print("Marcados %d canales nuevos como 'auto'.\n" % marcados)
    resumen(rangos, por_tam, filas)


def resumen(rangos, por_tam=10, filas=None):
    filas = filas if filas is not None else leer_csv(F_CAND)
    if SIN_TAMANO:
        print("%-26s %8s %9s %9s" % ("nicho", "total", "medidos", "marcados"))
        for nicho in sorted({f["nicho"] for f in filas}):
            fn = [f for f in filas if f["nicho"] == nicho]
            med = sum(1 for f in fn if f["dias_desde_ultima"] not in ("", "9999"))
            mar = sum(1 for f in fn if f["seleccionar"] and f["seleccionar"].lower() not in ("no", "n"))
            print("%-26s %8d %9d %9d" % (nicho, len(fn), med, mar))
        return
    print("%-24s %s" % ("nicho", "  ".join("%-18s" % (t + " (hay/marc)") for t in rangos)))
    for nicho in sorted({f["nicho"] for f in filas}):
        celdas = []
        for tam in rangos:
            hay = sum(1 for f in filas if f["nicho"] == nicho and f["tamano"] == tam and
                      f["es_ok"] == "1" and f["es_musica"] == "0" and f["kids"] == "0" and
                      f["dias_desde_ultima"] not in ("", "9999"))
            mar = sum(1 for f in filas if f["nicho"] == nicho and f["tamano"] == tam and
                      f["seleccionar"] and f["seleccionar"].lower() not in ("no", "n"))
            marca = " <-- FALTAN" if mar < por_tam else ""
            celdas.append("%-18s" % ("%d / %d%s" % (hay, mar, marca)))
        print("%-24s %s" % (nicho, "  ".join(celdas)))


# --------------------------------------------------------------- EXPORTAR
def exportar():
    filas = [f for f in leer_csv(F_CAND)
             if f["seleccionar"] and f["seleccionar"].strip().lower() not in ("no", "n")]
    if not filas:
        sys.exit("No hay canales marcados (columna seleccionar) en candidatos.csv.")
    if os.path.exists(F_SEMILLA) and len(leer_csv(F_SEMILLA)) > 0:
        os.replace(F_SEMILLA, F_SEMILLA.replace(".csv", "_prev.csv"))
        print("Semilla anterior guardada como canales_semilla_prev.csv")
    with open(F_SEMILLA, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["nicho", "canal", "idioma"])
        for f in sorted(filas, key=lambda x: (x["nicho"], x["tamano"])):
            w.writerow([f["nicho"], f["canal_id"], "es"])
    print("canales_semilla.csv escrito con %d canales." % len(filas))
    print("Siguiente paso: python tfm_recolectar.py --semilla canales_semilla.csv")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--buscar", action="store_true")
    ap.add_argument("--enriquecer", action="store_true")
    ap.add_argument("--agregar", metavar="ARCHIVO.csv", help="agrega canales a mano (columnas nicho,canal)")
    ap.add_argument("--ventanas", type=int, default=4, help="busquedas por categoria: ventanas de tiempo (default 4)")
    ap.add_argument("--dias-categoria", type=int, default=180, help="busquedas por categoria: cuantos dias hacia atras (default 180)")
    ap.add_argument("--max-busquedas", type=int, help="maximo de search.list en esta corrida (100 unidades c/u)")
    ap.add_argument("--nichos", help="solo estos nichos, separados por coma (ej. gaming,cocina)")
    ap.add_argument("--cualquier-idioma", action="store_true",
                    help="no exige espanol: --enriquecer mide actividad de todos y --auto puede elegir cualquiera")
    ap.add_argument("--sin-tamano", action="store_true",
                    help="no filtra ni reparte por tamano: mide actividad de todos los canales en espanol y --auto elige N por nicho")
    ap.add_argument("--regiones-cat", help="busquedas por categoria: cada fila se hace en CADA region (ej. MX,ES,AR,CO)")
    ap.add_argument("--tipos", help="solo estos tipos de busqueda, separados por coma (canal,video,categoria)")
    ap.add_argument("--auto", type=int, metavar="N", help="canales por nicho a marcar (reparte entre tamanos)")
    ap.add_argument("--rehacer", action="store_true", help="con --auto: desmarca los 'auto' y vuelve a elegir")
    ap.add_argument("--resumen", action="store_true")
    ap.add_argument("--exportar", action="store_true")
    ap.add_argument("--paginas", type=int, default=1, help="paginas por busqueda (50 resultados c/u). Default 1")
    ap.add_argument("--dias-video", type=int, default=90, help="en busquedas de video: solo videos de los ultimos N dias")
    ap.add_argument("--tope", type=int, default=9000, help="tope local de cuota por corrida (default 9000)")
    ap.add_argument("--chico", default="5000-20000")
    ap.add_argument("--mediano", default="50000-200000")
    ap.add_argument("--grande", default="700000-2000000")
    ap.add_argument("--max-dias-ultima", type=int, default=30, help="--auto: ultima subida hace <= N dias")
    ap.add_argument("--min-subidas-90d", type=int, default=8, help="--auto: subidas en 90 dias >= N")
    ap.add_argument("--min-videos", type=int, default=50, help="videos totales minimos del canal")
    a = ap.parse_args()
    global SIN_TAMANO, CUALQUIER_IDIOMA
    SIN_TAMANO = a.sin_tamano
    CUALQUIER_IDIOMA = a.cualquier_idioma
    rangos = {"chico": rango(a.chico), "mediano": rango(a.mediano), "grande": rango(a.grande)}

    solo_local = a.resumen or a.exportar or a.auto
    todo = not (a.buscar or a.enriquecer or a.agregar or solo_local)
    api = None if (solo_local and not (a.buscar or a.enriquecer or a.agregar)) else API(clave_api(), a.tope)
    if a.agregar:
        agregar(api, a.agregar)
    if a.buscar or todo:
        buscar(api, a.paginas, a.dias_video, a.ventanas, a.dias_categoria,
               a.max_busquedas, set(a.nichos.split(",")) if a.nichos else None,
               set(a.tipos.split(",")) if a.tipos else None,
               a.regiones_cat.upper().split(",") if a.regiones_cat else None)
    if a.enriquecer or todo:
        enriquecer(api, rangos, a.min_videos)
    if a.auto:
        auto(rangos, a.auto, a.max_dias_ultima, a.min_subidas_90d, a.min_videos, a.rehacer)
    if a.resumen:
        resumen(rangos)
    if a.exportar:
        exportar()


if __name__ == "__main__":
    main()
