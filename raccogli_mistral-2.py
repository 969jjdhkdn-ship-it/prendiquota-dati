#!/usr/bin/env python3
"""Legge le stazioni meteo di tutta Italia (eccetto Valle d'Aosta, non presente)
dalla piattaforma ufficiale Mistral/MeteoHub (Agenzia ItaliaMeteo / Cineca),
che raccoglie le reti di Protezione Civile delle Regioni (dataset "dpcn-<regione>")
piu' alcune reti regionali equivalenti (Emilia Romagna, Toscana, Friuli, Trentino).
Licenza dei dataset usati: CC-BY 4.0 (verificata per ciascun dataset su
https://meteohub.agenziaitaliameteo.it/app/license).

MeteoNetwork (dataset "mnw") e' ESCLUSO di proposito: lo prendiamo gia' con la
sua API diretta molto piu' veloce (raccogli_meteonetwork.py, ogni 2 minuti);
prenderlo anche da qui lo farebbe arrivare piu' lento (ogni ~20 minuti) e in
conflitto con la fonte veloce che abbiamo gia'.

Servono le variabili d'ambiente METEOHUB_USER e METEOHUB_PASS (da GitHub Secrets).

Uso: python raccogli_mistral.py CARTELLA_USCITA   ->   CARTELLA_USCITA/mistral.json
"""
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = "https://meteohub.agenziaitaliameteo.it"
UA = "PrendiQuota/1.0 (+https://prendiquota.com; dati ufficiali Mistral/MeteoHub)"

# Dataset di osservazioni (categoria OBS) usati. Ognuno ha licenza CC-BY 4.0.
DATASET_NAMES = [
    "dpcn-basilicata", "dpcn-bolzanoboze", "dpcn-calabria", "dpcn-campania",
    "dpcn-lazio", "dpcn-liguria", "dpcn-lombardia", "dpcn-marche",
    "dpcn-molise", "dpcn-piemonte", "dpcn-puglia", "dpcn-sardegna",
    "dpcn-sicilia", "dpcn-umbria", "dpcn-veneto",
    "agrmet", "boa", "claster", "locali", "marefe", "simnbo", "simnpr",
    "spdsra", "urbane",  # Emilia Romagna
    "open-trentino", "arpafvg", "sir-toscana",
]

FINESTRA_MINUTI = 35  # margine abbondante sopra il ritardo reale (~20 min)
ATTESA_MAX_SEC = 240
ATTESA_PASSO_SEC = 8

# Lazio e Piemonte pubblicano a raffica, non di continuo: con una finestra di soli
# 35 minuti spesso non c'e' nulla da prendere. Se la variabile d'ambiente MST_EXTRA
# e' impostata (lo fa mistral.yml solo su alcuni dei giri, per restare sotto il
# limite di 10 richieste/ora di MeteoHub), si fa un secondo giro con una finestra
# piu' ampia solo per questi due dataset.
DATASET_EXTRA = ["dpcn-lazio", "dpcn-piemonte"]
FINESTRA_MINUTI_EXTRA = 90


def chiamata(method, path, token=None, body=None, timeout=60):
    url = BASE + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                  headers={"User-Agent": UA, "Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def login():
    user = os.environ.get("METEOHUB_USER")
    pw = os.environ.get("METEOHUB_PASS")
    if not user or not pw:
        print("mancano le variabili d'ambiente METEOHUB_USER / METEOHUB_PASS")
        sys.exit(2)
    status, body = chiamata("POST", "/auth/login", body={"username": user, "password": pw}, timeout=30)
    token = json.loads(body.decode("utf-8"))
    if not isinstance(token, str) or not token:
        raise RuntimeError("login fallito: risposta inattesa")
    return token


def richiedi_estrazione(token, dataset_names=None, finestra_minuti=None):
    now = datetime.datetime.now(datetime.timezone.utc)
    frm = now - datetime.timedelta(minutes=finestra_minuti or FINESTRA_MINUTI)
    body = {
        "request_name": "prendiquota_" + now.strftime("%Y%m%dT%H%M%S"),
        "reftime": {"from": frm.strftime("%Y-%m-%dT%H:%M:%S"), "to": now.strftime("%Y-%m-%dT%H:%M:%S")},
        "dataset_names": dataset_names or DATASET_NAMES,
        "output_format": "json",
    }
    status, resp = chiamata("POST", "/api/data", token=token, body=body, timeout=60)
    d = json.loads(resp.decode("utf-8"))
    return d["request_id"]


def attendi_ed_scarica(token, request_id):
    atteso = 0
    while atteso < ATTESA_MAX_SEC:
        status, resp = chiamata("GET", "/api/requests?request_id=%d" % request_id, token=token, timeout=30)
        items = json.loads(resp.decode("utf-8"))
        riga = next((x for x in items if x.get("id") == request_id), None)
        if riga and riga.get("status") == "SUCCESS":
            return riga["fileoutput"]
        if riga and riga.get("status") == "FAILURE":
            raise RuntimeError("estrazione Mistral fallita: %r" % riga)
        time.sleep(ATTESA_PASSO_SEC)
        atteso += ATTESA_PASSO_SEC
    raise RuntimeError("timeout attesa estrazione Mistral")


def num(x, nd=2):
    if x is None:
        return None
    try:
        return round(float(x), nd)
    except (TypeError, ValueError):
        return None


def decodifica(token, fileoutput):
    status, body = chiamata("GET", "/api/data/" + fileoutput, token=token, timeout=120)
    testo = body.decode("utf-8", "replace")

    # stazioni: chiave (network, nome o coordinate) -> dati piu' recenti raccolti
    stazioni = {}
    for riga in testo.splitlines():
        riga = riga.strip()
        if not riga:
            continue
        try:
            o = json.loads(riga)
        except ValueError:
            continue
        rete = o.get("network")
        data_oss = o.get("date")
        if not rete or not data_oss:
            continue

        nome = None
        lat = lon = quota = None
        t = um = wk = wdir = wg = pr = None
        for blocco in o.get("data", []):
            v = blocco.get("vars", {})
            if "B01019" in v:
                nome = v["B01019"]["v"]
            if "B05001" in v:
                lat = v["B05001"]["v"]
            if "B06001" in v:
                lon = v["B06001"]["v"]
            if "B07030" in v:
                quota = v["B07030"]["v"]
            if "B12101" in v:  # temperatura aria, Kelvin
                val = v["B12101"]["v"]
                if val is not None:
                    t = round(float(val) - 273.15, 1)
            if "B13003" in v:  # umidita' relativa, %
                um = v["B13003"]["v"]
            if "B11001" in v:  # direzione vento, gradi
                wdir = v["B11001"]["v"]
            if "B11002" in v:  # velocita' vento, m/s
                val = v["B11002"]["v"]
                if val is not None:
                    wk = round(float(val) * 3.6, 1)
            if "B11041" in v:  # raffica, m/s
                val = v["B11041"]["v"]
                if val is not None:
                    wg = round(float(val) * 3.6, 1)
            if "B13011" in v:  # precipitazione accumulata nel periodo, mm
                val = v["B13011"]["v"]
                if val is not None:
                    pr = round(float(val), 1)

        if lat is None or lon is None:
            continue

        chiave = (rete, nome or ("%.4f,%.4f" % (lat, lon)))
        voce = stazioni.get(chiave)
        if voce is None:
            voce = {"rete": rete, "nome": nome, "lat": lat, "lon": lon, "quota": quota,
                     "t": None, "t_ora": None, "wk": None, "wk_ora": None, "pr": None, "pr_ora": None}
            stazioni[chiave] = voce
        if t is not None and (voce["t_ora"] is None or data_oss > voce["t_ora"]):
            voce["t"] = t
            voce["t_ora"] = data_oss
        if wk is not None and (voce["wk_ora"] is None or data_oss > voce["wk_ora"]):
            voce["wk"] = wk
            voce["wk_ora"] = data_oss
        if pr is not None and (voce["pr_ora"] is None or data_oss > voce["pr_ora"]):
            voce["pr"] = pr
            voce["pr_ora"] = data_oss
        # tiene comunque l'ora osservazione piu' recente in assoluto per la stazione
        if voce.get("ora") is None or data_oss > voce["ora"]:
            voce["ora"] = data_oss

    out = []
    for (rete, nome_chiave), v in stazioni.items():
        if v["t"] is None:
            continue  # senza temperatura non e' utile per la mappa
        ident = "mst-%s-%s" % (rete, nome_chiave)
        out.append({
            "id": ident,
            "n": (v["nome"] or nome_chiave)[:60],
            "f": "mst",
            "r": rete,
            "la": num(v["lat"], 4),
            "lo": num(v["lon"], 4),
            "q": v["quota"],
            "t": v["t"],
            "wk": v["wk"],
            "pr": v["pr"],
            "o": v["ora"][:16].replace(" ", "T") + "Z" if v["ora"] and "T" in v["ora"] else v["ora"],
        })
    return out


def main(uscita):
    token = login()
    request_id = richiedi_estrazione(token)
    fileoutput = attendi_ed_scarica(token, request_id)
    out = decodifica(token, fileoutput)

    if os.environ.get("MST_EXTRA") == "1":
        try:
            request_id2 = richiedi_estrazione(token, DATASET_EXTRA, FINESTRA_MINUTI_EXTRA)
            fileoutput2 = attendi_ed_scarica(token, request_id2)
            extra = decodifica(token, fileoutput2)
            gia_presenti = {s["id"] for s in out}
            aggiunte = [s for s in extra if s["id"] not in gia_presenti]
            out.extend(aggiunte)
            print("giro extra Lazio/Piemonte: %d stazioni aggiunte" % len(aggiunte))
        except Exception as e:
            print("giro extra Lazio/Piemonte fallito (si ignora, resta il giro principale): %r" % e)

    os.makedirs(uscita, exist_ok=True)
    doc = {
        "aggiornato": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "fonte": "Mistral / MeteoHub (Agenzia ItaliaMeteo, Cineca) - licenza CC-BY 4.0",
        "stazioni": out,
    }
    with open(os.path.join(uscita, "mistral.json"), "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, separators=(",", ":"))
    print("totale stazioni con temperatura: %d" % len(out))
    return 0 if out else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "uscita-mistral"))
