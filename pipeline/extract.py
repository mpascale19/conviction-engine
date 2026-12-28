"""Il passo dell'LLM: estrarre fatti dai testi, non decidere.

Legge i file di testo in input/transcripts/ (gli export delle earnings call
da Bloomberg) e chiede al modello di restituire campi strutturati: guidance,
tono, direttezza delle risposte. Nessun punteggio: quello lo calcola score.py.

Serve la variabile d'ambiente ANTHROPIC_API_KEY. Se manca, il passo viene
saltato e la pipeline va avanti con i soli dati pubblici.
"""
import csv
import glob
import hashlib
import json
import os
import re

import requests

API = "https://api.anthropic.com/v1/messages"
MODEL = os.environ.get("EXTRACT_MODEL", "claude-haiku-5-5")
CACHE = "cache"

PROMPT = """Sei un estrattore di dati. Leggi la trascrizione e restituisci SOLO un oggetto JSON,
senza testo intorno, con questa forma esatta:

{"quarter": "T3 '26",
 "tone": 0-100,
 "tone_why": "una frase",
 "guidance": [{"metric": "...", "value": "...", "direction": "alzata|ridotta|confermata|prima"}],
 "qa": [{"question": "...", "answer_summary": "...", "directness": 1-5}],
 "language_changes": [{"topic": "...", "from": "...", "to": "...", "note": "..."}]}

Regole: riporta solo quello che il testo dice davvero; se un campo non c'è, usa null o una
lista vuota; "tone" è una misura del linguaggio usato dal management, non un giudizio sul titolo;
"directness" dice se la risposta risponde alla domanda (5) o la aggira (1).

TRASCRIZIONE:
"""


def _cache_path(text):
    h = hashlib.sha256(text.encode()).hexdigest()[:16]
    return os.path.join(CACHE, f"extract_{h}.json")


def extract_text(text, api_key):
    """Una chiamata al modello. Il risultato viene messo in cache su disco:
    la stessa trascrizione non si paga due volte."""
    path = _cache_path(text)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    r = requests.post(API, timeout=120,
                      headers={"x-api-key": api_key,
                               "anthropic-version": "2023-06-01",
                               "content-type": "application/json"},
                      json={"model": MODEL, "max_tokens": 4000, "temperature": 0,
                            "messages": [{"role": "user",
                                          "content": PROMPT + text[:120000]}]})
    r.raise_for_status()
    raw = r.json()["content"][0]["text"].strip()
    raw = raw[raw.find("{"): raw.rfind("}") + 1]
    data = json.loads(raw)
    os.makedirs(CACHE, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    return data


def ticker_of(filename):
    """Il ticker sta all'inizio del nome: INTC_2026Q3.txt -> INTC."""
    base = os.path.splitext(os.path.basename(filename))[0]
    return re.split(r"[_\-. ]", base)[0].upper()


def load_ready(folder="input/extracted"):
    """Estrazioni già fatte, salvate come JSON.

    Servono a due cose: far girare la pipeline senza chiave API, e tenere il
    testo delle trascrizioni (sotto licenza) fuori dal repository pubblico.
    Nel repo restano solo i fatti estratti.
    """
    out = []
    for p in sorted(glob.glob(os.path.join(folder, "*.json"))):
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
        except Exception as e:
            print(f"  ! {os.path.basename(p)}: {e}")
            continue
        d.setdefault("file", os.path.basename(p))
        d.setdefault("ticker", ticker_of(p))
        out.append(d)
    if out:
        print(f"  {len(out)} estrazioni già pronte in {folder}")
    return out


METRO = "input/metro-tono.csv"


def align(rows, path=METRO):
    """Riporta il tono delle call lette prima del 21 dicembre 2026 sulla scala di oggi. -> quante.

    Con il tempo chi legge è diventato più generoso: allo stesso testo di novembre oggi
    darebbe circa 8 punti in più (README, «Il metro del tono»). La tabella ha, per ogni
    estrazione, il tono letto e quello riportato; il file dell'estrazione non si tocca, e il
    tono letto resta accanto a quello nuovo, in `tone_read`. Se il tono nel file non è quello
    della tabella, la call è stata riletta dopo: la sua riga non vale più.
    """
    table = {}
    try:
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                try:
                    table[r["file"]] = (int(r["tono_letto"]), int(r["tono"]))
                except (KeyError, TypeError, ValueError):
                    continue          # una riga rotta non deve far cadere il giro
    except OSError:
        return 0
    n = 0
    for d in rows:
        was, now = table.get(d.get("file"), (None, None))
        if was is not None and d.get("tone") == was and now != was and 0 <= now <= 100:
            d["tone_read"], d["tone"] = was, now
            n += 1
    return n


def extract_all(folder="input/transcripts"):
    ready = load_ready()
    done = {(d.get("ticker"), str(d.get("quarter"))) for d in ready}
    key = os.environ.get("ANTHROPIC_API_KEY")
    files = [f for f in sorted(glob.glob(os.path.join(folder, "*.txt")))
             if os.path.splitext(os.path.basename(f))[0] not in
             {os.path.splitext(d["file"])[0] for d in ready}]
    if not files:
        if not ready:
            print("  nessuna trascrizione in", folder)
        return ready
    if not key:
        print(f"  {len(files)} trascrizioni senza estrazione e ANTHROPIC_API_KEY "
              "non impostata: le salto")
        return ready
    out = list(ready)
    for p in files:
        with open(p, encoding="utf-8") as f:
            text = f.read()
        try:
            d = extract_text(text, key)
            d["file"] = os.path.basename(p)
            d["ticker"] = ticker_of(p)
            if (d["ticker"], str(d.get("quarter"))) in done:
                continue
            out.append(d)
            print("  estratto", os.path.basename(p))
        except Exception as e:
            print(f"  ! {os.path.basename(p)}: {e}")
    return out
