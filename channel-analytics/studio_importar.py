# -*- coding: utf-8 -*-
"""
studio_importar.py - convierte uno o varios ZIP exportados de YouTube Studio
(Analytics > Avanzado > rango "Todo" > dimension Video > metricas Impresiones y CTR)
en los CSV del historico de impresiones/CTR de un canal.

Uso:
  python studio_importar.py --canal acards ZIP_COMPLETO.zip [ZIP2.zip ZIP3.zip ...]

El PRIMER zip manda: debe ser el export SIN filtrar por formato (incluye Shorts y todo
el historico). Studio solo clasifica el formato desde ~marzo 2022, asi que al filtrar
"sin Shorts" se pierden todas las impresiones anteriores a esa fecha (tambien de videos largos).
Los zips siguientes solo rellenan lo que falta: videos que no entraron en el top 500 del
primero (la tabla de Studio se corta en 500) y videos extra del grafico (Studio dibuja
hasta 12 por export; cambia cuales marcas y vuelve a exportar para tener mas detalle diario).

Genera en Impresiones\\ (junto a este script):
  imp_hist_<canal>.csv          una fila por video: impresiones y CTR de TODA su vida hasta la
                                fecha de corte (origen = numero del zip de donde salio)
  imp_total_diario_<canal>.csv  impresiones del canal por dia (del primer zip; incluye Shorts)
  imp_top_diario_<canal>.csv    impresiones por dia de los videos que Studio dibujo en el grafico
Despues del corte manda yt_reporte.py. Studio redondea el CTR a 2 decimales (clics aproximados).
"""
import argparse, csv, io, os, sys, zipfile

AQUI = os.path.dirname(os.path.abspath(__file__))


def leer(zf, nombre):
    with zf.open(nombre) as f:
        return list(csv.reader(io.TextIOWrapper(f, encoding="utf-8-sig")))


def num(s):
    try:
        return float(s)
    except Exception:
        return 0.0


def cargar(ruta):
    tabla = graf = tot = None
    with zipfile.ZipFile(ruta) as zf:
        for n in zf.namelist():
            if not n.lower().endswith(".csv"):
                continue
            filas = leer(zf, n)
            if not filas:
                continue
            h = filas[0]
            if len(h) == 6 and len(filas) > 1 and filas[1][0].lower() in ("total", "totales"):
                tabla = filas
            elif len(h) == 6:
                graf = filas
            elif len(h) == 2:
                tot = filas
    if not (tabla and tot):
        sys.exit("No encuentro la tabla y los totales en %s. Exporta con dimension Video." % ruta)
    return tabla, graf, tot


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("zips", nargs="+")
    ap.add_argument("--canal", required=True)
    a = ap.parse_args()
    os.makedirs(os.path.join(AQUI, "Impresiones"), exist_ok=True)
    out = lambda n: os.path.join(AQUI, "Impresiones", n % a.canal)

    hist, top, corte = {}, {}, None
    primer = None
    for i, ruta in enumerate(a.zips, 1):
        tabla, graf, tot = cargar(ruta)
        dias = [r for r in tot[1:] if len(r) >= 2 and r[0]]
        c = max(r[0] for r in dias)
        if i == 1:
            corte = c
            primer = next((r[0] for r in dias if num(r[1]) > 0), dias[0][0])
            with open(out("imp_total_diario_%s.csv"), "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f); w.writerow(["fecha", "impresiones"])
                for r in dias:
                    if r[0] >= primer:
                        w.writerow([r[0], int(num(r[1]))])
        elif c != corte:
            print("aviso: %s termina el %s y el primero el %s; revisa que exportaste el mismo dia" % (ruta, c, corte))
        nuevos = 0
        for r in tabla[2:]:
            if len(r) < 6 or not r[0] or r[0] in hist:
                continue
            imp, ctr = num(r[4]), num(r[5])
            hist[r[0]] = (int(imp), ctr, round(imp * ctr / 100, 2), i)
            nuevos += 1
        k = 0
        if graf:
            vistos = {v for v, _ in top}
            for r in graf[1:]:
                if len(r) < 6 or not r[1]:
                    continue
                if r[1] in {v for v, o in top if o != i}:
                    continue  # ya vino de un zip anterior
                top.setdefault((r[1], i), {})[r[0]] = int(num(r[5]))
                k += 1
        print("zip %d: %s videos nuevos en el historico (total tabla %s)" % (i, nuevos, tabla[1][4]))

    with open(out("imp_hist_%s.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["video_id", "impresiones", "ctr_pct", "clics", "corte", "origen"])
        for v, (imp, ctr, cl, o) in hist.items():
            w.writerow([v, imp, ctr, cl, corte, o])
    filas = 0
    with open(out("imp_top_diario_%s.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["fecha", "video_id", "impresiones"])
        for (v, o), d in top.items():
            for dia in sorted(d):
                if d[dia] > 0:
                    w.writerow([dia, v, d[dia]]); filas += 1
    print("Canal %s: %d videos, historico %s a %s (corte). Videos con detalle diario: %d (%d filas)." % (
        a.canal, len(hist), primer, corte, len({v for v, _ in top}), filas))


if __name__ == "__main__":
    main()
