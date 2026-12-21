# -*- coding: utf-8 -*-
"""
TFM - Descarga de miniaturas (solo libreria estandar, sin API ni cuota).
Lee videos.csv y guarda miniaturas/<video_id>.jpg
Prueba maxresdefault y, si no existe, hqdefault.

  python tfm_miniaturas.py --limite 20      # prueba con 20
  python tfm_miniaturas.py                  # todas las que falten (se puede reanudar)

Las imagenes son solo para extraer variables en local: NO se redistribuyen.
"""
import argparse, csv, os, time, urllib.error, urllib.request

AQUI = os.path.dirname(os.path.abspath(__file__))
F_VIDEOS = os.path.join(AQUI, "videos.csv")
CARPETA = os.path.join(AQUI, "miniaturas")
F_FALLOS = os.path.join(AQUI, "miniaturas_fallos.csv")
VARIANTES = ["maxresdefault", "hqdefault"]


def bajar(video_id):
    for v in VARIANTES:
        url = "https://i.ytimg.com/vi/%s/%s.jpg" % (video_id, v)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (TFM research)"})
            with urllib.request.urlopen(req, timeout=20) as r:
                datos = r.read()
            if len(datos) > 1500:  # descarta imagenes placeholder diminutas
                return v, datos
        except urllib.error.HTTPError as e:
            if e.code == 404:
                continue
            return None, ("HTTP %s" % e.code)
        except Exception as e:
            return None, str(e)
    return None, "sin miniatura disponible"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limite", type=int, default=0, help="maximo de imagenes a bajar en esta corrida (0 = todas)")
    ap.add_argument("--pausa", type=float, default=0.1, help="segundos entre descargas")
    ap.add_argument("--carpeta", help="donde guardar las imagenes (ej. D:\\TFM_miniaturas); sirve para usar el disco duro")
    ap.add_argument("--calidad", choices=["alta", "media"], default="alta",
                    help="alta = maxresdefault (~200 KB), media = hqdefault 480x360 (~30-40 KB)")
    a = ap.parse_args()
    global CARPETA, VARIANTES
    if a.carpeta:
        CARPETA = a.carpeta
    if a.calidad == "media":
        VARIANTES = ["hqdefault"]
    if not os.path.exists(F_VIDEOS):
        raise SystemExit("No existe videos.csv. Corre primero tfm_recolectar.py")
    os.makedirs(CARPETA, exist_ok=True)
    with open(F_VIDEOS, newline="", encoding="utf-8") as f:
        ids = [r["video_id"] for r in csv.DictReader(f)]
    pendientes = [i for i in ids if not os.path.exists(os.path.join(CARPETA, i + ".jpg"))]
    if a.limite:
        pendientes = pendientes[:a.limite]
    print("Videos: %d | por descargar ahora: %d" % (len(ids), len(pendientes)))
    ok = fallos = 0
    nuevos = not os.path.exists(F_FALLOS)
    with open(F_FALLOS, "a", newline="", encoding="utf-8") as ff:
        w = csv.writer(ff)
        if nuevos:
            w.writerow(["video_id", "motivo"])
        for n, vid in enumerate(pendientes, 1):
            var, res = bajar(vid)
            if var:
                with open(os.path.join(CARPETA, vid + ".jpg"), "wb") as out:
                    out.write(res)
                ok += 1
            else:
                w.writerow([vid, res])
                fallos += 1
            if n % 25 == 0:
                print("  %d/%d" % (n, len(pendientes)))
            time.sleep(a.pausa)
    print("Listo: %d descargadas, %d fallidas (ver miniaturas_fallos.csv)" % (ok, fallos))


if __name__ == "__main__":
    main()
