# -*- coding: utf-8 -*-
"""
yt_reporte.py - impresiones y CTR por video con la YouTube Reporting API
(reportes en bloque, un CSV por dia). La Analytics API NO da estas metricas
por video y dia, por eso este script aparte.

Reutiliza client_secret.json y token_<canal>.json de yt_bajar.py.

Uso (una vez por canal):
  python yt_reporte.py --listar-tipos --canal starclacks     # ver ids de reporte disponibles
  python yt_reporte.py --crear-job --canal starclacks        # crea el job (una sola vez)
  # esperar 24-48 h para el primer reporte, luego (cada semana o cada pocos dias):
  python yt_reporte.py --descargar --canal starclacks
Todos los canales a la vez: cambia --canal X por --todos

Salida:
  impresiones_<canal>.csv        (una fila por video y dia, columnas tal cual las da YouTube)
  _reportes_raw/<canal>/*.raw    (CSV originales por dia; si YouTube reemplaza un dia, gana el mas nuevo)

OJO: YouTube solo guarda los reportes ~30-60 dias. Si pasas mas tiempo sin
descargar, esos dias se pierden. Lo anterior al job solo existe en Studio.
"""
import argparse, csv, glob, io, os, sys

from google.auth.transport.requests import Request, AuthorizedSession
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
TIPO_DEFECTO = "channel_reach_basic_a1"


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


def explicar(e):
    txt = str(e)
    if "accessNotConfigured" in txt or "has not been used" in txt or "SERVICE_DISABLED" in txt:
        print("\nLa YouTube Reporting API no esta activada en tu proyecto de Google Cloud.\n"
              "Activala en: https://console.cloud.google.com/apis/library/youtubereporting.googleapis.com\n"
              "(mismo proyecto que tus credenciales; es gratis) y vuelve a correr el comando.")
    else:
        print("\nError de la API:", txt)
    sys.exit(1)


def listar_tipos(rep):
    r = rep.reportTypes().list(includeSystemManaged=False, pageSize=100).execute()
    tipos = r.get("reportTypes", [])
    print("Tipos de reporte disponibles para este canal (%d):" % len(tipos))
    for t in tipos:
        marca = "   <-- alcance (impresiones/CTR)" if "reach" in t["id"] else ""
        print("  %s  (%s)%s" % (t["id"], t.get("name", ""), marca))
    if not any("reach" in t["id"] for t in tipos):
        print("\nNo aparece ningun reporte 'reach'. Puede que este canal no lo tenga habilitado.")


def jobs_de(rep):
    r = rep.jobs().list(includeSystemManaged=False, pageSize=100).execute()
    return r.get("jobs", [])


def crear_job(rep, canal, tipo):
    for j in jobs_de(rep):
        if j["reportTypeId"] == tipo:
            print("Ya existe un job para %s en '%s' (id %s). No se crea otro." % (tipo, canal, j["id"]))
            return
    j = rep.jobs().create(body={"reportTypeId": tipo, "name": "%s_%s" % (tipo, canal)}).execute()
    print("Job creado para '%s': %s (id %s)." % (canal, tipo, j["id"]))
    print("El primer reporte tarda hasta 24-48 h. Despues corre --descargar.")


def raw_dir(canal):
    d = os.path.join(AQUI, "_reportes_raw", canal)
    os.makedirs(d, exist_ok=True)
    return d


def descargar(rep, creds, canal, tipo):
    job = next((j for j in jobs_de(rep) if j["reportTypeId"] == tipo), None)
    if not job:
        print("'%s' no tiene job de %s. Corre primero --crear-job." % (canal, tipo))
        return
    d = raw_dir(canal)
    ya = {os.path.basename(f).split("__")[-1][:-4] for f in glob.glob(os.path.join(d, "*.raw"))}
    sesion = AuthorizedSession(creds)
    token, nuevos, total = None, 0, 0
    while True:
        r = rep.jobs().reports().list(jobId=job["id"], pageSize=100, pageToken=token).execute()
        for rp in r.get("reports", []):
            total += 1
            if rp["id"] in ya:
                continue
            resp = sesion.get(rp["downloadUrl"])
            if resp.status_code != 200:
                print("  aviso: no se pudo bajar el reporte %s (HTTP %s)" % (rp["id"], resp.status_code))
                continue
            nombre = "%s__%s__%s.raw" % (rp["startTime"][:10], rp["createTime"][:19].replace(":", ""), rp["id"])
            with open(os.path.join(d, nombre), "wb") as f:
                f.write(resp.content)
            nuevos += 1
        token = r.get("nextPageToken")
        if not token:
            break
    print("'%s': %d reportes en YouTube, %d nuevos descargados." % (canal, total, nuevos))
    if total == 0:
        print("  Todavia no hay reportes. El primero tarda 24-48 h desde la creacion del job.")
    unir(canal)


def unir(canal):
    """Junta los .raw en impresiones_<canal>.csv (por dia, gana el mas nuevo)."""
    d = raw_dir(canal)
    por_dia = {}
    for f in sorted(glob.glob(os.path.join(d, "*.raw"))):
        dia = os.path.basename(f).split("__")[0]
        por_dia[dia] = f  # el nombre ordena por createTime: el ultimo gana
    if not por_dia:
        return
    cab, filas = [], []
    for dia in sorted(por_dia):
        with open(por_dia[dia], "r", encoding="utf-8-sig", newline="") as f:
            lector = csv.DictReader(f)
            for c in lector.fieldnames or []:
                if c not in cab:
                    cab.append(c)
            filas.extend(lector)
    salida = os.path.join(AQUI, "impresiones_%s.csv" % canal)
    with open(salida, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cab, extrasaction="ignore")
        w.writeheader()
        w.writerows(filas)
    print("  -> %s: %d filas, %d dias (%s a %s)" % (os.path.basename(salida), len(filas),
          len(por_dia), min(por_dia), max(por_dia)))
    print("  columnas: %s" % ", ".join(cab))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--canal")
    ap.add_argument("--todos", action="store_true", help="todos los canales con token_*.json")
    ap.add_argument("--tipo", default=TIPO_DEFECTO)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--listar-tipos", action="store_true")
    g.add_argument("--crear-job", action="store_true")
    g.add_argument("--descargar", action="store_true")
    a = ap.parse_args()
    if a.todos:
        canales = sorted(os.path.basename(f)[6:-5] for f in glob.glob(os.path.join(AQUI, "token_*.json")))
    elif a.canal:
        canales = [a.canal]
    else:
        ap.error("falta --canal X o --todos")
    for canal in canales:
        print("== %s ==" % canal)
        creds = credenciales(canal)
        rep = build("youtubereporting", "v1", credentials=creds, cache_discovery=False)
        try:
            if a.listar_tipos:
                listar_tipos(rep)
            elif a.crear_job:
                crear_job(rep, canal, a.tipo)
            else:
                descargar(rep, creds, canal, a.tipo)
        except HttpError as e:
            explicar(e)


if __name__ == "__main__":
    main()
