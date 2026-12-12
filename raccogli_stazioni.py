#!/usr/bin/env python3
"""Raccoglie le osservazioni meteo attuali e le salva in stazioni.json.

Fonti:
  - METAR degli aeroporti italiani (aviationweather.gov)
  - Stazioni ARPA Lombardia (open data, portale Dati Lombardia)

Usa solo la libreria standard di Python. Ogni fonte e' indipendente:
se una non risponde, le altre vengono salvate lo stesso e l'errore finisce nel log
e nel campo "note" del file.
"""
import json
import math
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

USCITA = "stazioni.json"
UA = {"User-Agent": "prendiquota-stazioni/1.0 (sito non commerciale)"}

# ICAO, nome, lat, lon, quota (m)
AEROPORTI = [
    ("LIMC", "Milano Malpensa", 45.630, 8.723, 234), ("LIML", "Milano Linate", 45.445, 9.277, 108),
    ("LIME", "Bergamo Orio al Serio", 45.674, 9.704, 238), ("LIPO", "Brescia Montichiari", 45.429, 10.331, 108),
    ("LIMF", "Torino Caselle", 45.202, 7.650, 301), ("LIMZ", "Cuneo Levaldigi", 44.547, 7.623, 386),
    ("LIMW", "Aosta", 45.738, 7.368, 545), ("LIMJ", "Genova Cristoforo Colombo", 44.413, 8.837, 4),
    ("LIMP", "Parma", 44.824, 10.296, 50), ("LIPX", "Verona Villafranca", 45.396, 10.888, 68),
    ("LIPB", "Bolzano", 46.460, 11.326, 241), ("LIDT", "Trento Mattarello", 46.021, 11.124, 195),
    ("LIPZ", "Venezia Tessera", 45.505, 12.352, 2), ("LIPH", "Treviso", 45.648, 12.194, 18),
    ("LIPQ", "Trieste Ronchi dei Legionari", 45.827, 13.472, 12), ("LIPA", "Aviano", 46.032, 12.596, 126),
    ("LIPE", "Bologna", 44.535, 11.289, 38), ("LIPK", "Forli", 44.195, 12.070, 30),
    ("LIPR", "Rimini", 44.020, 12.612, 12), ("LIRP", "Pisa", 43.684, 10.395, 2),
    ("LIRQ", "Firenze Peretola", 43.810, 11.205, 44), ("LIRZ", "Perugia", 43.096, 12.513, 211),
    ("LIPY", "Ancona Falconara", 43.617, 13.362, 12), ("LIRF", "Roma Fiumicino", 41.800, 12.239, 4),
    ("LIRA", "Roma Ciampino", 41.799, 12.594, 130), ("LIBP", "Pescara", 42.431, 14.181, 11),
    ("LIRN", "Napoli Capodichino", 40.886, 14.291, 90), ("LIRI", "Salerno Costa d'Amalfi", 40.620, 14.911, 3),
    ("LIBD", "Bari Palese", 41.139, 16.760, 54), ("LIBR", "Brindisi", 40.658, 17.947, 15),
    ("LIBC", "Crotone", 38.997, 17.080, 161), ("LICA", "Lamezia Terme", 38.905, 16.242, 12),
    ("LICR", "Reggio Calabria", 38.071, 15.652, 29), ("LICC", "Catania Fontanarossa", 37.467, 15.066, 12),
    ("LICJ", "Palermo Punta Raisi", 38.176, 13.091, 20), ("LICT", "Trapani Birgi", 37.911, 12.488, 7),
    ("LICG", "Pantelleria", 36.816, 11.969, 190), ("LICD", "Lampedusa", 35.498, 12.618, 21),
    ("LIEE", "Cagliari Elmas", 39.251, 9.054, 4), ("LIEO", "Olbia Costa Smeralda", 40.899, 9.518, 15),
    ("LIEA", "Alghero Fertilia", 40.632, 8.291, 27),
]
KT_MS = 1.943844


def get(url, timeout=60):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def arrotonda(x, n=1):
    return None if x is None else round(x, n)


def rugiada(t, u):
    if t is None or u is None or u <= 0:
        return None
    g = math.log(u / 100.0) + 17.625 * t / (243.04 + t)
    return 243.04 * g / (17.625 - g)


def umidita(t, d):
    if t is None or d is None:
        return None
    return min(100.0, 100 * math.exp(17.625 * d / (243.04 + d)) / math.exp(17.625 * t / (243.04 + t)))


# ---------------------------------------------------------------- METAR
def num_m(s):
    return int(s.replace("M", "-"))


def parse_metar(riga, ora_ref):
    t = riga.strip()
    m = re.match(r"^(?:METAR|SPECI)?\s*(?:COR\s+)?([A-Z]{4})\s+(\d{2})(\d{2})(\d{2})Z\b", t)
    if not m:
        return None
    icao, g, hh, mm = m.group(1), int(m.group(2)), int(m.group(3)), int(m.group(4))
    obs = None
    for dm in (0, -1):
        y, mo = ora_ref.year, ora_ref.month + dm
        if mo < 1:
            y, mo = y - 1, 12
        try:
            c = datetime(y, mo, g, hh, mm, tzinfo=timezone.utc)
        except ValueError:
            continue
        if c <= ora_ref + timedelta(hours=1):
            obs = c
            break
    if obs is None:
        return None
    out = {"id": icao, "o": obs.strftime("%Y-%m-%dT%H:%MZ"), "raw": t}
    w = re.search(r"\b(VRB|\d{3})(\d{2,3})(?:G(\d{2,3}))?(KT|MPS)\b", t)
    if w:
        k = 1.0 if w.group(4) == "KT" else KT_MS
        out["wd"] = None if w.group(1) == "VRB" else int(w.group(1))
        out["ws"] = round(int(w.group(2)) * k)
        out["wg"] = round(int(w.group(3)) * k) if w.group(3) else None
    tp = re.search(r"\b(M?\d{2})/(M?\d{2})?\b", t)
    if tp:
        out["t"] = num_m(tp.group(1))
        out["td"] = num_m(tp.group(2)) if tp.group(2) else None
        out["u"] = arrotonda(umidita(out["t"], out["td"]), 0)
    q = re.search(r"\bQ(\d{4})\b", t)
    a = re.search(r"\bA(\d{4})\b", t)
    if q:
        out["p"] = int(q.group(1))
    elif a:
        out["p"] = round(int(a.group(1)) / 100 * 33.8639)
    cav = bool(re.search(r"\bCAVOK\b", t))
    nubi = re.findall(r"\b(?:FEW|SCT|BKN|OVC|VV)\d{3}\b", t)
    out["c"] = "CAVOK" if cav else " ".join(nubi)
    if not cav:
        v = re.search(r"\s(\d{4})\s", t)
        if v:
            out["v"] = int(v.group(1))
    return out


def raccogli_metar(note):
    ids = ",".join(a[0] for a in AEROPORTI)
    url = "https://aviationweather.gov/api/data/metar?ids=%s&format=raw&hours=3" % ids
    testo = get(url)
    adesso = datetime.now(timezone.utc)
    migliori = {}
    for riga in testo.splitlines():
        p = parse_metar(riga, adesso)
        if p and (p["id"] not in migliori or p["o"] > migliori[p["id"]]["o"]):
            migliori[p["id"]] = p
    risultato = []
    for icao, nome, la, lo, q in AEROPORTI:
        p = migliori.get(icao)
        if not p:
            continue
        p.update({"n": nome, "f": "metar", "la": la, "lo": lo, "q": q})
        risultato.append(p)
    print("METAR: %d aeroporti su %d" % (len(risultato), len(AEROPORTI)))
    if not risultato:
        note.append("METAR: nessun dato ricevuto")
    return risultato


# ---------------------------------------------------------------- ARPA Lombardia
DOM = "www.dati.lombardia.it"
ID_NOTI = ["647i-nhxk", "nf78-nj6b", "i95f-5avh"]


def soda(idd, params):
    url = "https://%s/resource/%s.json?%s" % (DOM, idd, urllib.parse.urlencode(params))
    return json.loads(get(url, 90))


def candidati():
    visti, out = set(), []
    for q in ("sensori meteo", "stazioni meteorologiche", "dati sensori meteo", "arpa meteo"):
        try:
            url = "https://api.us.socrata.com/api/catalog/v1?" + urllib.parse.urlencode(
                {"domains": DOM, "search_context": DOM, "q": q, "only": "datasets", "limit": 15})
            for r in json.loads(get(url))["results"]:
                i = r["resource"]["id"]
                if i not in visti:
                    visti.add(i)
                    out.append((i, r["resource"].get("name", "")))
        except Exception as e:  # noqa
            print("  catalogo Socrata non disponibile (%s): %s" % (q, e))
    for i in ID_NOTI:
        if i not in visti:
            out.append((i, "(id noto)"))
    return out


def riconosci():
    """Trova da sola i dataset giusti guardando i nomi delle colonne.
    Se ci sono più dataset di misure (per esempio uno aggiornato in tempo reale e archivi più vecchi)
    sceglie quello con il dato più recente."""
    misure = sensori = None
    trovati = []
    for idd, nome in candidati():
        try:
            righe = soda(idd, {"$limit": 2})
        except Exception as e:  # noqa
            continue
        if not righe:
            continue
        k = set(righe[0].keys())
        if {"idsensore", "valore", "data"} <= k:
            try:
                ultimo = soda(idd, {"$order": "data DESC", "$limit": 1})
                ultima_data = (ultimo[0].get("data") or "")[:19] if ultimo else ""
            except Exception as e:  # noqa
                ultima_data = ""
            print("  candidato misure: %s (%s) dato più recente: %s" % (idd, nome, ultima_data or "?"))
            trovati.append((ultima_data, idd, nome, sorted(k)))
        elif "idsensore" in k and "tipologia" in k and (("lat" in k) or ("lng" in k)) and not sensori:
            sensori = idd
            print("  sensori: %s (%s) colonne %s" % (idd, nome, sorted(k)))
    if trovati:
        trovati.sort(reverse=True)
        ultima_data, misure, nome, k = trovati[0]
        print("  misure scelte: %s (%s), dato più recente %s, colonne %s" % (misure, nome, ultima_data, k))
    return misure, sensori


def tipo(t):
    t = (t or "").lower()
    if "temperatura" in t and not re.search(r"acqua|suolo|terreno|punto", t):
        return "t"
    if "umid" in t:
        return "u"
    if "precipit" in t:
        return "r"
    if "vento" in t and "direz" in t:
        return "wd"
    if "vento" in t and "raffica" in t:
        return "wg"
    if "vento" in t and "veloc" in t:
        return "ws"
    return None


def fnum(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if v <= -999 else v


def piogge_storiche(misure, sens, note):
    """Somme di pioggia su 1, 6, 12 e 24 ore per ogni stazione ARPA (richiesta dedicata ai soli pluviometri)."""
    ids = [i for i, (a, tp, u) in sens.items() if tp == "r"]
    if not ids:
        return {}
    fuso = timezone(timedelta(hours=1))
    lim = (datetime.now(fuso) - timedelta(hours=26)).strftime("%Y-%m-%dT%H:%M:%S")
    righe, fallite = [], 0
    for k in range(0, len(ids), 80):
        blocco = ids[k:k + 80]
        ok = False
        for q in ("'", ""):
            lista = ",".join(q + i + q for i in blocco)
            try:
                r = soda(misure, {"$where": "idsensore in(%s) AND data > '%s'" % (lista, lim),
                                  "$order": "data DESC", "$limit": 50000})
            except Exception as e:  # noqa
                print("  pioggia storica, tentativo fallito:", e)
                continue
            if r:
                righe += r
                ok = True
                break
        if not ok:
            fallite += 1
    if fallite:
        note.append("ARPA Lombardia: pioggia 6/12/24 h incompleta (%d gruppi di sensori senza dati)" % fallite)
    per = {}
    for r in righe:
        ids_ = str(r.get("idsensore"))
        if ids_ not in sens:
            continue
        v = fnum(r.get("valore"))
        if v is None or v < 0:
            continue
        if (r.get("stato") or "VA").upper() not in ("VA", "VAL", "V"):
            continue
        try:
            d = datetime.strptime(r["data"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=fuso)
        except (KeyError, ValueError):
            continue
        per.setdefault(ids_, []).append((d, v))
    ora = datetime.now(timezone.utc)
    ris = {}
    for ids_, lst in per.items():
        lst.sort(key=lambda x: x[0], reverse=True)
        d0 = lst[0][0]
        if (ora - d0.astimezone(timezone.utc)) > timedelta(hours=3):
            continue
        dmin = lst[-1][0]
        out = {}
        for nome, ore in (("r", 1), ("r6", 6), ("r12", 12), ("r24", 24)):
            # finestra coperta dai dati per almeno il 90%
            if nome != "r" and (d0 - dmin) < timedelta(hours=ore * 0.9):
                continue
            tot = sum(v for d, v in lst if (d0 - d) < timedelta(hours=ore))
            out[nome] = round(tot, 1)
        ris[sens[ids_][0]] = out
    print("  pioggia 6/12/24 h: %d stazioni" % len(ris))
    return ris


def raccogli_arpa(note):
    misure, sensori = riconosci()
    if not misure or not sensori:
        note.append("ARPA Lombardia: dataset non riconosciuti (misure=%s, sensori=%s)" % (misure, sensori))
        print("ARPA Lombardia: dataset non riconosciuti", misure, sensori)
        return []
    anag = soda(sensori, {"$limit": 20000})
    st = {}
    sens = {}
    tipologie = set()
    for r in anag:
        if r.get("datastop"):
            continue
        tp = tipo(r.get("tipologia"))
        tipologie.add(r.get("tipologia"))
        la, lo = fnum(r.get("lat")), fnum(r.get("lng"))
        if tp is None or la is None or lo is None:
            continue
        idst = r.get("idstazione") or r.get("nomestazione")
        s = st.setdefault(idst, {"n": (r.get("nomestazione") or str(idst)).title(), "la": la, "lo": lo, "q": fnum(r.get("quota"))})
        sens[str(r["idsensore"])] = (idst, tp, r.get("unit_dimisura"))
    print("  tipologie viste:", sorted(x for x in tipologie if x))
    print("  stazioni con sensori utili: %d, sensori: %d" % (len(st), len(sens)))
    righe = soda(misure, {"$order": "data DESC", "$limit": 40000})
    print("  misure scaricate:", len(righe))
    ultime = {}
    for r in righe:
        ids = str(r.get("idsensore"))
        if ids not in sens:
            continue
        v = fnum(r.get("valore"))
        if v is None:
            continue
        stato = (r.get("stato") or "VA").upper()
        if stato not in ("VA", "VAL", "V"):
            continue
        ultime.setdefault(ids, []).append((r["data"], v))
    ora = datetime.now(timezone.utc)
    ris = {}
    for ids, lst in ultime.items():
        idst, tp, um = sens[ids]
        s = ris.setdefault(idst, dict(st[idst], id="arpal-%s" % idst, f="arpal"))
        data0 = lst[0][0]
        try:
            d0 = datetime.strptime(data0[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone(timedelta(hours=1)))
        except ValueError:
            continue
        o = d0.astimezone(timezone.utc)
        if tp == "r":
            tot = 0.0
            for d, v in lst:
                try:
                    dd = datetime.strptime(d[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone(timedelta(hours=1)))
                except ValueError:
                    continue
                if (d0 - dd) < timedelta(minutes=60) and v >= 0:
                    tot += v
            s["r"] = round(tot, 1)
        else:
            v = lst[0][1]
            if tp in ("ws", "wg"):
                v = v * KT_MS if (um or "").lower().startswith("m/s") else v / 1.852
                v = round(v)
            s[tp] = v
        if not s.get("o") or o.strftime("%Y-%m-%dT%H:%MZ") > s["o"]:
            s["o"] = o.strftime("%Y-%m-%dT%H:%MZ")
    try:
        stor = piogge_storiche(misure, sens, note)
    except Exception as e:  # noqa
        stor = {}
        note.append("ARPA Lombardia: pioggia 6/12/24 h non disponibile (%s)" % e)
    for idst, vals in stor.items():
        if idst in ris:
            ris[idst].update(vals)
    out = []
    for s in ris.values():
        if s.get("t") is not None and s.get("u") is not None:
            s["td"] = arrotonda(rugiada(s["t"], s["u"]))
        for k in ("t", "u"):
            if s.get(k) is not None:
                s[k] = arrotonda(s[k], 1 if k == "t" else 0)
        out.append(s)
    out = [s for s in out if s.get("o")]
    print("ARPA Lombardia: %d stazioni con dati" % len(out))
    if not out:
        note.append("ARPA Lombardia: nessuna stazione con dati recenti")
    return out


ID_ARIA_NOTI = ["nicp-bhqi", "ib47-atvt"]
INQ = [("pm25", r"pm\s?2[\.,]?5"), ("pm10", r"pm\s?10"), ("no2", r"biossido di azoto|\bno2\b"), ("nox", r"ossidi di azoto|\bnox\b"),
       ("o3", r"ozono"), ("nh3", r"ammoniaca")]


def tipo_aria(t):
    t = (t or "").lower()
    for k, rx in INQ:
        if re.search(rx, t):
            return k
    return None


def riconosci_aria():
    """Trova i dataset ARPA della qualita' dell'aria (misure e anagrafica sensori) dai nomi delle colonne."""
    misure = anag = None
    visti, cand = set(), []
    for q in ("sensori aria", "qualita aria", "stazioni qualita dell'aria", "dati sensori aria"):
        try:
            url = "https://api.us.socrata.com/api/catalog/v1?" + urllib.parse.urlencode(
                {"domains": DOM, "search_context": DOM, "q": q, "only": "datasets", "limit": 15})
            for r in json.loads(get(url))["results"]:
                i = r["resource"]["id"]
                if i not in visti:
                    visti.add(i)
                    cand.append((i, r["resource"].get("name", "")))
        except Exception as e:  # noqa
            print("  catalogo Socrata non disponibile (%s): %s" % (q, e))
    for i in ID_ARIA_NOTI:
        if i not in visti:
            cand.append((i, "(id noto)"))
    for idd, nome in cand:
        if misure and anag:
            break
        if "meteo" in nome.lower() and "aria" not in nome.lower():
            continue
        try:
            righe = soda(idd, {"$limit": 2})
        except Exception:  # noqa
            continue
        if not righe:
            continue
        k = set(righe[0].keys())
        if {"idsensore", "valore", "data"} <= k and not misure and ("aria" in nome.lower() or idd in ID_ARIA_NOTI) and "2010" not in nome:
            misure = idd
            print("  aria misure: %s (%s) colonne %s" % (idd, nome, sorted(k)))
        elif "idsensore" in k and ("nometiposensore" in k or "tipologia" in k) and (("lat" in k) or ("lng" in k)) and not anag \
                and ("aria" in nome.lower() or "qualit" in nome.lower() or idd in ID_ARIA_NOTI):
            anag = idd
            print("  aria anagrafica: %s (%s) colonne %s" % (idd, nome, sorted(k)))
    return misure, anag


def raccogli_aria(note):
    misure, anag = riconosci_aria()
    if not misure or not anag:
        note.append("ARPA Lombardia aria: dataset non riconosciuti (misure=%s, anagrafica=%s)" % (misure, anag))
        print("ARPA aria: dataset non riconosciuti", misure, anag)
        return []
    righe_a = soda(anag, {"$limit": 20000})
    st, sens = {}, {}
    for r in righe_a:
        if r.get("datastop"):
            continue
        campo = "nometiposensore" if "nometiposensore" in r else "tipologia"
        tp = tipo_aria(r.get(campo))
        la, lo = fnum(r.get("lat")), fnum(r.get("lng"))
        if tp is None or la is None or lo is None:
            continue
        idst = r.get("idstazione") or r.get("nomestazione")
        st.setdefault(idst, {"n": (r.get("nomestazione") or str(idst)).title(), "la": la, "lo": lo, "q": fnum(r.get("quota"))})
        sens[str(r["idsensore"])] = (idst, tp)
    print("  aria: stazioni %d, sensori %d" % (len(st), len(sens)))
    if not sens:
        note.append("ARPA Lombardia aria: nessun sensore riconosciuto")
        return []
    fuso = timezone(timedelta(hours=1))
    lim = (datetime.now(fuso) - timedelta(hours=40)).strftime("%Y-%m-%dT%H:%M:%S")
    ids = list(sens)
    righe, fallite = [], 0
    for k in range(0, len(ids), 80):
        blocco = ids[k:k + 80]
        ok = False
        for q in ("'", ""):
            lista = ",".join(q + i + q for i in blocco)
            try:
                r = soda(misure, {"$where": "idsensore in(%s) AND data > '%s'" % (lista, lim), "$order": "data DESC", "$limit": 50000})
            except Exception as e:  # noqa
                print("  aria misure, tentativo fallito:", e)
                continue
            if r:
                righe += r
                ok = True
                break
        if not ok:
            fallite += 1
    if fallite:
        note.append("ARPA Lombardia aria: %d gruppi di sensori senza dati" % fallite)
    ultimo = {}
    for r in righe:
        ids_ = str(r.get("idsensore"))
        if ids_ not in sens:
            continue
        v = fnum(r.get("valore"))
        if v is None or v < 0:
            continue
        if (r.get("stato") or "VA").upper() not in ("VA", "VAL", "V"):
            continue
        try:
            d = datetime.strptime(r["data"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=fuso)
        except (KeyError, ValueError):
            continue
        if ids_ not in ultimo or d > ultimo[ids_][0]:
            ultimo[ids_] = (d, v)
    ris = {}
    for ids_, (d, v) in ultimo.items():
        idst, tp = sens[ids_]
        s = ris.setdefault(idst, dict(st[idst], id="aria-%s" % idst, f="aria"))
        s[tp] = round(v, 1)
        o = d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
        if not s.get("o") or o > s["o"]:
            s["o"] = o
    out = list(ris.values())
    print("ARPA Lombardia aria: %d stazioni con dati" % len(out))
    return out


def main():
    note, tutte = [], []
    for nome, fun in (("METAR", raccogli_metar), ("ARPA Lombardia", raccogli_arpa), ("ARPA Lombardia aria", raccogli_aria)):
        try:
            tutte += fun(note)
        except Exception as e:  # noqa
            print("%s: ERRORE %s: %s" % (nome, type(e).__name__, e))
            note.append("%s: errore %s" % (nome, type(e).__name__))
    for s in tutte:
        for k in [k for k, v in s.items() if v is None]:
            del s[k]
    doc = {"aggiornato": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
           "fonti": {"metar": sum(1 for s in tutte if s["f"] == "metar"), "arpal": sum(1 for s in tutte if s["f"] == "arpal"), "aria": sum(1 for s in tutte if s["f"] == "aria")},
           "note": note, "stazioni": tutte}
    with open(USCITA, "w", encoding="utf-8") as f:
        json.dump(doc, f, separators=(",", ":"), ensure_ascii=False)
    print("scritto %s: %d stazioni" % (USCITA, len(tutte)))
    if not tutte:
        sys.exit(1)


if __name__ == "__main__":
    main()
