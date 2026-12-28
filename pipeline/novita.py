"""Che cosa è cambiato, e perché: la sezione in cima alla home per chi torna sul sito.

Un punteggio da solo non dice se è lì da un mese o da stamattina, né che cosa lo ha
mosso. Servono due cose:

- **il registro delle voci** (`site/voci.csv`): accanto al registro delle previsioni,
  una riga per azienda e per seduta con il punteggio e i sei sotto-punteggi di quel
  giorno. Solo aggiunta, mai riscrittura, come `history.csv`: chiunque può scaricarlo
  e chiedersi quale voce ci azzecca. Le righe dal 20 novembre 2026 sono state ricavate
  dalle schede già pubblicate, commit per commit, e stanno in `input/voci-iniziali.csv`:
  se il registro non c'è, si riparte da lì. L'ultima colonna è il nome della
  formula: se cambiano i pesi o una regola cambia anche lui, e due righe con un nome
  diverso non si confrontano, perché si misurerebbe la formula e non l'azienda. Due casi
  si possono rimediare: se è stata accesa `rules.tono_relativo` o `rules.tono_riallineato`,
  il conto di un giorno passato si rifà dalle voci scritte quel giorno (`restate`). Il file
  non si tocca.
- **il riassunto** (`site/news.json`): per gli ultimi DAYS giorni, i momenti in cui il
  punteggio di un'azienda è cambiato, con le voci di quel momento, e chi ha comprato
  sul mercato. La pagina sceglie da quando guardare (dall'ultima visita, da una
  settimana, da un mese) e dice quale voce ha spostato di più il punteggio.

Ogni scheda si porta dietro anche il suo percorso (`path`), dal primo giorno che si
confronta con la formula di oggi: è la linea sotto il punteggio.
"""
import csv
import hashlib
import itertools
import json
import os
import shutil
from datetime import date, timedelta

from . import score

SUBS = ["insider", "guid", "market", "sector", "events", "price"]
COLS = ["date", "ticker", "score"] + SUBS + ["method"]
DAYS = 30
MIN_MOVE = 3            # punti di punteggio, fra il minimo e il massimo del periodo
MAX_BUYS = 80           # le righe degli acquisti: le più grandi
SEED = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "input", "voci-iniziali.csv")


def method(cfg, on=()):
    """Il nome della formula di oggi: score.METODO più un'impronta dei pesi e delle regole accese.

    `on` sono le regole che si accendono da sole quando una prova all'indietro dice di sì."""
    rules = {k: v for k, v in (cfg.get("rules") or {}).items() if v not in (False, None)}
    raw = json.dumps([cfg.get("weights"), rules] + [sorted(on)] * bool(on), sort_keys=True, ensure_ascii=False)
    return f"{score.METODO}-{hashlib.md5(raw.encode('utf-8')).hexdigest()[:4]}"


def load(path):
    """Il registro: [(data, ticker, punteggio, [voci], formula)]. Un file assente è un registro vuoto."""
    if not os.path.exists(path):
        return []
    out = []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                out.append((r["date"], r["ticker"], int(r["score"]),
                            [int(r[k]) if r[k] != "" else None for k in SUBS], r["method"]))
            except (KeyError, ValueError, TypeError):
                continue          # una riga rotta non deve far cadere il giro
    return out


TONE_RULES = ("tono_relativo", "tono_riallineato")      # le due regole che si possono rifare sui giorni passati


def tone_shift(calls, day):
    """Di quanti punti il riallineamento (extract.align) sposta la media del tono, con le call che c'erano quel giorno."""
    last = [c for c in calls or [] if isinstance(c.get("tone"), (int, float)) and (c.get("call_date") or "")[:10] <= day][-4:]
    if not last:
        return 0
    was = [c["tone"] if c.get("tone_read") is None else c["tone_read"] for c in last]
    return round(sum(c["tone"] for c in last) / len(last)) - round(sum(was) / len(was))


def restate(rows, cfg, on=(), calls=None):
    """Le righe che si confrontano con la formula di oggi, le vecchie rifatte quando si può.

    Una riga della formula di oggi resta com'è. Se la formula di allora era quella di oggi
    senza una delle due regole del tono, o senza tutte e due, si rifà il conto di quel
    giorno: al tono si aggiungono i punti del riallineamento (`calls`: {ticker: le sue
    call}, vedi tone_shift), poi la voce si misura contro la mediana di quel giorno
    (score.guid_peers) e si rifà la media pesata. Tutte le altre si saltano: lì la
    differenza sta dentro una voce, e dal registro non si può togliere."""
    name, g, calls = method(cfg, on), SUBS.index("guid"), calls or {}
    rules = cfg.get("rules") or {}
    lit = [k for k in TONE_RULES if rules.get(k)]
    # il nome di ogni formula rimediabile -> le regole del tono che allora mancavano
    old = {method({**cfg, "rules": {**rules, **dict.fromkeys(off, False)}}, on): off
           for n in range(1, len(lit) + 1) for off in itertools.combinations(lit, n)}

    def told(d, t, v, m):
        return None if v[g] is None else v[g] + (tone_shift(calls.get(t), d) if "tono_riallineato" in old[m] else 0)
    tones = {}
    for d, t, _, v, m in rows:
        if m in old and v[g] is not None:
            tones.setdefault((d, m), []).append(told(d, t, v, m))
    out = []
    for d, t, s, v, m in rows:
        if m in old:
            x, v = told(d, t, v, m), list(v)
            v[g] = score.guid_peers({"v": x, "why": []}, tones.get((d, m), []))["v"] if rules.get("tono_relativo") else x
            s = score.combine({k: {"v": x, "coverage": None} for k, x in zip(SUBS, v)}, cfg["weights"])[0]
            m = name
        if m == name and s is not None:
            out.append((d, t, s, v, m))
    return out


def trail(rows, now):
    """[[data, punteggio], ...]: il percorso di un'azienda, un punto ogni volta che cambia più il primo e l'ultimo giorno."""
    ps = sorted(rows, key=lambda r: r[0]) + [now]
    steps = [p for i, p in enumerate(ps) if i == 0 or p[2] != ps[i - 1][2]]
    out = [[p[0], p[2]] for p in steps]
    if ps[-1][0] > out[-1][0]:
        out.append([ps[-1][0], ps[-1][2]])
    return out if out[0][0] < out[-1][0] else None


def snapshot(results, name):
    """Le righe di oggi, datate al giorno dell'ultima chiusura come nel registro delle previsioni."""
    out = []
    for d in results:
        s, last = d.get("score") or {}, (d.get("price") or {}).get("last")
        if not last or s.get("value") is None:
            continue
        v = {x["id"]: x.get("v") for x in s.get("subs") or []}
        out.append((last["d"], d["company"]["ticker"], int(s["value"]),
                    [None if v.get(k) is None else int(v[k]) for k in SUBS], name))
    return out


def add(path, rows, known=None):
    """Aggiunge le righe per cui non c'è già quella (data, ticker). Restituisce quante."""
    seen = {(r[0], r[1]) for r in (load(path) if known is None else known)}
    new = [r for r in rows if (r[0], r[1]) not in seen]
    if not new:
        return 0
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fresh = not os.path.exists(path) or os.path.getsize(path) == 0
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if fresh:
            w.writerow(COLS)
        for d, t, s, v, m in new:
            w.writerow([d, t, s] + ["" if x is None else x for x in v] + [m])
    return len(new)


def moves(rows, since, now):
    """{ticker: [[data, punteggio, [voci]], ...]}: com'era all'inizio e poi ogni volta che il punteggio cambia.

    La prima voce è l'ultima riga prima di `since`, o la prima disponibile: è il punto da
    cui si misura. `now` sono le righe di questo giro: il registro tiene solo il primo giro
    di ogni seduta, quindi l'ultimo passo viene da qui. Si confrontano solo righe della
    stessa formula."""
    by, cur = {}, {r[1]: r for r in now}
    for r in sorted(rows, key=lambda r: r[0]):
        by.setdefault(r[1], []).append(r)
    out = {}
    for t, ps in by.items():
        ps = [p for p in ps if t in cur and p[4] == cur[t][4]]
        if not ps:
            continue                                    # non è più nell'elenco, o la formula è nuova
        before = [p for p in ps if p[0] < since]
        ps = before[-1:] + [p for p in ps if p[0] >= since] + [cur[t]]
        steps = [p for i, p in enumerate(ps) if i == 0 or p[2] != ps[i - 1][2]]
        vs = [p[2] for p in steps]
        if len(steps) > 1 and max(vs) - min(vs) >= MIN_MOVE:
            out[t] = [[p[0], p[2], p[3]] for p in steps]
    return out


def buys(results, since):
    """[[ultimo giorno, ticker, chi, ruolo, valore], ...], dal più recente: gli acquisti sul mercato."""
    by = {}
    for d in results:
        t = d["company"]["ticker"]
        for x in d.get("tx") or []:
            if x.get("kind") != "BUY" or x["date"][:10] < since:
                continue
            m = by.setdefault((t, x.get("who")), ["", x.get("role") or "", 0.0])
            m[0], m[2] = max(m[0], x["date"][:10]), m[2] + (x.get("value") or 0)
    rows = sorted(([m[0], t, w, m[1], round(m[2])] for (t, w), m in by.items()), key=lambda r: -r[4])[:MAX_BUYS]
    return sorted(rows, key=lambda r: (r[0], r[4]), reverse=True)


def write(results, outdir, cfg, on=(), today=None, seed=SEED):
    """Aggiorna il registro delle voci e riscrive news.json. Restituisce (righe aggiunte, aziende mosse)."""
    name = method(cfg, on)
    path, now = os.path.join(outdir, "voci.csv"), snapshot(results, name)
    if not os.path.exists(path) and seed and os.path.exists(seed):
        os.makedirs(outdir, exist_ok=True)
        shutil.copyfile(seed, path)
    before = load(path)
    n = add(path, now, known=before)
    since = ((today or date.today()) - timedelta(days=DAYS)).isoformat()
    same = restate(before, cfg, on, {d["company"]["ticker"]: d.get("calls") for d in results})
    mv = moves(same + now, since, now)
    start = min((r[0] for r in same + now), default=None)                       # da quando i punteggi si confrontano
    by, cur = {}, {r[1]: r for r in now}
    for r in same:
        by.setdefault(r[1], []).append(r)
    for d in results:
        t = d["company"]["ticker"]
        d["path"] = trail(by[t], cur[t]) if t in by and t in cur else None
    with open(os.path.join(outdir, "news.json"), "w", encoding="utf-8") as f:
        json.dump({"days": DAYS, "from": since, "start": start, "subs": SUBS, "moves": mv, "buys": buys(results, since)}, f,
                  ensure_ascii=False, separators=(",", ":"))
    return n, len(mv)
