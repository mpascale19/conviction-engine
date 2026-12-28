"""Il tono delle call alla prova: dopo una call ottimista il titolo va meglio?

Le estrazioni delle call (input/extracted/) danno per ogni call un tono da 0 a
100, letto dall'LLM, e la direzione di ogni voce di guidance. Fino al 15
dicembre 2026 il sito li mostrava e basta. Qui si guarda se dicono qualcosa sui
rendimenti dopo, e se lo dicono meglio di un dizionario.

Come si misura:

- **Il rendimento dopo la call** è quello oltre l'ETF di settore, cumulato
  dalla chiusura della seduta PRIMA del giorno della call: così il calcolo
  prende la reazione sia quando la call è prima dell'apertura sia quando è dopo
  la chiusura. Orizzonti: 1, 20 e 60 sedute dopo la seduta della call (la
  stessa funzione della curva dopo un acquisto, eventstudy.path, con il limite
  di ±50 punti per call).
- **Terzili del tono**: le call ordinate per tono e divise in tre gruppi
  uguali. Si confronta il terzo alto con il terzo basso; l'errore standard è
  quello di Welch (gruppi con varianze diverse).
- **Correlazione di rango** (Spearman) fra tono e rendimento, con il suo t.
- **Guidance**: una call "alza" se ha più voci alzate che ridotte, "taglia" se
  ha più voci ridotte, altrimenti è neutra.
- **LLM contro dizionario**: lo stesso tono misurato contando le parole
  positive e negative del dizionario finanziario di Loughran e McDonald
  (comunicati.tone_counts, le stesse liste dei comunicati), per 100 parole,
  sulle parole della call tolto l'operatore. Le due misure si mettono insieme
  in una regressione (rendimento = a + b·LLM + c·dizionario): se l'LLM dice
  qualcosa che il dizionario non dice, b resta diverso da zero.
- **Oltre i numeri**: la stessa regressione con la sorpresa sugli utili
  (risultato contro attese, Alpha Vantage) al posto del dizionario. Il tono
  conta se dice qualcosa che la sorpresa non dice già.

Nelle regressioni le variabili entrano come ranghi riportati a media 0 e
deviazione 1: un coefficiente è "punti di rendimento per una deviazione
standard", e un caso estremo non decide da solo. Errori standard robusti
(HC1).

**I limiti**, che la pagina dice: le call sono poche e quasi tutte dello
stesso trimestre, quindi vivono la stessa borsa e non sono prove indipendenti;
il t va letto con prudenza. A 60 sedute i dati arrivano solo col tempo.

Il conteggio delle parole si fa dove c'è il testo: in pipeline/trascrizioni.py
quando una trascrizione arriva (finisce in cache-alphavantage/dizionario.json),
oppure nel campo "dictionary" dell'estrazione, oppure in input/parole-call.csv.
Il testo non entra mai nel repository: solo i quattro numeri. Si contano solo
testi dello stesso tipo: le prime 24 call venivano da PDF con intestazioni e
avvertenze legali, piene di parole negative che nessuno ha detto nella call.
"""
import csv
import json
import math
import os
import re
from datetime import date

from . import comunicati, eventstudy

HORIZONS = (1, 20, 60)
MIN_CALLS = 30          # sotto, per un orizzonte non si calcola niente
MIN_GROUP = 8           # sotto, un gruppo (terzile, guidance) non ha media
SURPRISE_DAYS = 3       # la trimestrale con la sorpresa è quella entro 3 giorni dalla call
DICT_FILE = os.path.join("cache-alphavantage", "dizionario.json")
WORDS_FILE = os.path.join("input", "parole-call.csv")      # i conteggi delle call lette fino al 28 dicembre 2026
SCATTER_H = 20          # l'orizzonte del grafico a punti


# ------------------------------------------------------------------ il dizionario
def counts_of_rows(rows):
    """[{"speaker", "title", "content"}] di una trascrizione -> i conteggi di
    comunicati.tone_counts ({"w", "p", "n", "u"}), tolto l'operatore."""
    text = " ".join(r.get("content") or "" for r in rows or []
                    if not _is_operator(r.get("speaker"), r.get("title")))
    return comunicati.tone_counts(text)


def _is_operator(speaker, title):
    return (speaker or "").strip().lower() == "operator" or (title or "").strip().lower() == "operator"


_SPEAKER = re.compile(r"^(.{1,80}?) \(([^()]{1,80})\)$")


def rows_of_text(text):
    """Il testo di una trascrizione in Word (una riga "Nome (Ruolo)", poi l'intervento)
    -> [{"speaker", "title", "content"}]. Le prime due righe (titolo, fonte) si saltano."""
    lines = [x.strip() for x in (text or "").splitlines() if x.strip()][2:]
    out, cur = [], None
    for x in lines:
        m = _SPEAKER.match(x)
        if m and len(x) < 120:
            cur = {"speaker": m.group(1), "title": m.group(2), "content": ""}
            out.append(cur)
        elif cur is not None:
            cur["content"] = (cur["content"] + " " + x).strip()
    return out


def load_dict(path=DICT_FILE, words=WORDS_FILE):
    """{"T|data": conteggi}: quelli del giro delle trascrizioni più quelli già nel repository."""
    out = {}
    try:
        with open(words, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("call"):
                    out[dict_key(r["file"].rsplit("_", 1)[0], r["call"][:10])] = {
                        k: int(r[c]) for k, c in (("w", "parole"), ("p", "positive"), ("n", "negative"), ("u", "incertezza"))}
    except (OSError, KeyError, TypeError, ValueError):
        pass
    try:
        with open(path, encoding="utf-8") as f:
            out.update(json.load(f))
    except (OSError, ValueError):
        pass
    return out


def save_dict(store, path=DICT_FILE):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(store, f, separators=(",", ":"), sort_keys=True)


def dict_key(ticker, call_day):
    return f"{ticker}|{call_day}"


# ------------------------------------------------------------------ statistica
def _mean_se(v):
    n = len(v)
    if n < 2:
        return None
    m = sum(v) / n
    var = sum((x - m) ** 2 for x in v) / (n - 1)
    return m, math.sqrt(var / n), n


def _group(v):
    r = _mean_se(v) if len(v) >= MIN_GROUP else None
    if r is None:
        return {"n": len(v)}
    m, se, n = r
    return {"n": n, "mean": round(m, 2), "se": round(se, 2),
            "pos": round(sum(1 for x in v if x > 0) / n * 100)}


def _diff(a, b):
    """Media di a meno media di b, con l'errore standard di Welch."""
    ra, rb = _mean_se(a), _mean_se(b)
    if not ra or not rb or len(a) < MIN_GROUP or len(b) < MIN_GROUP:
        return None
    d, se = ra[0] - rb[0], math.sqrt(ra[1] ** 2 + rb[1] ** 2)
    return {"mean": round(d, 2), "se": round(se, 2), "t": round(d / se, 2) if se else None}


def ranks(v):
    """Ranghi da 1 a n, con la media per i pari merito."""
    order = sorted(range(len(v)), key=lambda i: v[i])
    out = [0.0] * len(v)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return out


def _pearson(x, y):
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    if not sxx or not syy:
        return None
    return sxy / math.sqrt(sxx * syy)


def spearman(x, y):
    """{"r", "t", "n"}: la correlazione di rango e il suo t, o None."""
    n = len(x)
    if n < MIN_GROUP:
        return None
    r = _pearson(ranks(x), ranks(y))
    if r is None:
        return None
    t = r * math.sqrt((n - 2) / max(1e-12, 1 - r * r))
    return {"r": round(r, 3), "t": round(t, 2), "n": n}


def zrank(v):
    """Ranghi riportati a media 0 e deviazione 1."""
    r = ranks(v)
    m = sum(r) / len(r)
    sd = math.sqrt(sum((x - m) ** 2 for x in r) / len(r)) or 1.0
    return [(x - m) / sd for x in r]


def _inv(a):
    """Inversa di una matrice piccola (Gauss-Jordan), o None se è singolare."""
    n = len(a)
    m = [row[:] + [1.0 if i == j else 0.0 for j in range(n)] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        if abs(m[p][c]) < 1e-12:
            return None
        m[c], m[p] = m[p], m[c]
        piv = m[c][c]
        m[c] = [x / piv for x in m[c]]
        for r in range(n):
            if r != c and m[r][c]:
                f = m[r][c]
                m[r] = [x - f * y for x, y in zip(m[r], m[c])]
    return [row[n:] for row in m]


def ols(y, cols):
    """y = a + Σ b_k·x_k. cols: {nome: [valori]}. -> {nome: {"b", "se", "t"}} con errori HC1, o None."""
    names = list(cols)
    n, k = len(y), len(names) + 1
    if n < MIN_CALLS or n <= k + 2:
        return None
    X = [[1.0] + [cols[c][i] for c in names] for i in range(n)]
    xtx = [[sum(X[i][a] * X[i][b] for i in range(n)) for b in range(k)] for a in range(k)]
    inv = _inv(xtx)
    if inv is None:
        return None
    xty = [sum(X[i][a] * y[i] for i in range(n)) for a in range(k)]
    beta = [sum(inv[a][b] * xty[b] for b in range(k)) for a in range(k)]
    e = [y[i] - sum(beta[a] * X[i][a] for a in range(k)) for i in range(n)]
    meat = [[sum(e[i] ** 2 * X[i][a] * X[i][b] for i in range(n)) for b in range(k)] for a in range(k)]
    tmp = [[sum(inv[a][c] * meat[c][b] for c in range(k)) for b in range(k)] for a in range(k)]
    cov = [[sum(tmp[a][c] * inv[c][b] for c in range(k)) * n / (n - k) for b in range(k)] for a in range(k)]
    out = {}
    for j, name in enumerate(names, 1):
        se = math.sqrt(max(0.0, cov[j][j]))
        out[name] = {"b": round(beta[j], 2), "se": round(se, 2), "t": round(beta[j] / se, 2) if se else None}
    return out


def terciles(xs, ys):
    """Le coppie ordinate per x e divise in tre gruppi uguali -> (gruppi, alto meno basso)."""
    pairs = sorted(zip(xs, ys), key=lambda p: p[0])
    n = len(pairs)
    cut = [0, round(n / 3), round(2 * n / 3), n]
    groups = []
    for a, b in zip(cut, cut[1:]):
        part = pairs[a:b]
        g = _group([p[1] for p in part])
        if part:
            g["from"], g["to"] = round(part[0][0], 2), round(part[-1][0], 2)
        groups.append(g)
    hl = _diff([p[1] for p in pairs[cut[2]:]], [p[1] for p in pairs[:cut[1]]])
    return groups, hl


# ------------------------------------------------------------------ le call
def surprise_at(earn, call_day, days=SURPRISE_DAYS):
    """La sorpresa (sp, in %) della trimestrale annunciata entro `days` giorni dalla call, o None."""
    d0 = date.fromisoformat(call_day[:10])
    best = None
    for r in earn or []:
        try:
            gap = abs((date.fromisoformat((r.get("date") or r.get("d"))[:10]) - d0).days)
        except (KeyError, ValueError, TypeError):
            continue
        if gap <= days and r.get("sp") is not None and (best is None or gap < best[0]):
            best = (gap, r["sp"])
    return best[1] if best else None


def directness(qa):
    """Quanto i dirigenti rispondono dritto: la media dei voti 1-5 delle domande, o None."""
    v = [q.get("directness") for q in qa or [] if isinstance(q.get("directness"), (int, float))]
    return round(sum(v) / len(v), 2) if v else None


def guidance_net(guid):
    dirs = [g.get("direction") for g in guid or []]
    return dirs.count("alzata") - dirs.count("ridotta")


def events(results):
    """Una riga per call misurabile: ticker, data, tono, guidance, dizionario, sorpresa, rendimenti."""
    out, seen = [], set()
    for d in results:
        t = d["company"]["ticker"]
        px = [{"d": x[0], "c": x[1]} for x in (d.get("_px_long") or []) if x[1]]
        bench = d.get("_bench_long") or []
        if not px or not bench:
            continue
        dates = [p["d"] for p in px]
        bmap = {p["d"]: p["c"] for p in bench}
        for c in d.get("calls") or []:
            day, tone = (c.get("call_date") or "")[:10], c.get("tone")
            if not day or not isinstance(tone, (int, float)) or (t, day) in seen:
                continue
            p = eventstudy.path(px, bench, day, pre=1, post=max(HORIZONS), dates=dates, bmap=bmap)
            if p is None or len(p) < 2:
                continue
            seen.add((t, day))
            out.append({"t": t, "d": day, "tone": float(tone),
                        "guid": guidance_net(c.get("guidance")),
                        "dir": directness(c.get("qa")),
                        "dict": comunicati.net(c.get("dictionary")),
                        "sp": surprise_at(d.get("_earn_long"), day),
                        "car": {h: p[h + 1] for h in HORIZONS if len(p) > h + 1}})
    return out


def horizon(evs, h):
    """Tutte le prove per un orizzonte, o None se le call misurate sono troppo poche."""
    ev = [e for e in evs if h in e["car"]]
    if len(ev) < MIN_CALLS:
        return {"n": len(ev)}
    y = [e["car"][h] for e in ev]
    tone = [e["tone"] for e in ev]
    terc, hl = terciles(tone, y)
    out = {"n": len(ev), "all": _group(y), "terc": terc, "hl": hl, "rho": spearman(tone, y)}

    up = [e["car"][h] for e in ev if e["guid"] > 0]
    dn = [e["car"][h] for e in ev if e["guid"] < 0]
    nn = [e["car"][h] for e in ev if e["guid"] == 0]
    out["guid"] = {"up": _group(up), "down": _group(dn), "none": _group(nn), "diff": _diff(up, dn)}

    wr = [e for e in ev if e.get("dir") is not None]               # chi schiva le domande
    if len(wr) >= MIN_CALLS:
        yr, dr = [e["car"][h] for e in wr], [e["dir"] for e in wr]
        tr, hr = terciles(dr, yr)
        out["dir"] = {"n": len(wr), "terc": tr, "hl": hr, "rho": spearman(dr, yr),
                      "race": ols(yr, {"llm": zrank([e["tone"] for e in wr]), "dir": zrank(dr)})}

    wd = [e for e in ev if e["dict"] is not None]
    dd = {"n": len(wd)}
    if len(wd) >= MIN_CALLS:
        yd = [e["car"][h] for e in wd]
        dv = [e["dict"] for e in wd]
        dd["terc"], dd["hl"] = terciles(dv, yd)
        dd["rho"] = spearman(dv, yd)
        dd["rho_llm"] = spearman([e["tone"] for e in wd], yd)       # l'LLM sulle stesse call
        dd["race"] = ols(yd, {"llm": zrank([e["tone"] for e in wd]), "dict": zrank(dv)})
    out["dict"] = dd

    ws = [e for e in ev if e["sp"] is not None]
    sp = {"n": len(ws)}
    if len(ws) >= MIN_CALLS:
        ys = [e["car"][h] for e in ws]
        sp["rho"] = spearman([e["sp"] for e in ws], ys)
        sp["race"] = ols(ys, {"llm": zrank([e["tone"] for e in ws]), "sp": zrank([e["sp"] for e in ws])})
    out["surp"] = sp
    return out


def season(results, recent=12):
    """La stagione delle call per la pagina Call: l'ultima call di ogni azienda, in una riga
    [ticker, data, trimestre, tono, rispondere dritto, alzate, ridotte, confermate, prime],
    più il perché del tono (italiano e inglese) per le `recent` call più nuove."""
    rows, why = [], {}
    for d in results:
        cs = [c for c in d.get("calls") or [] if isinstance(c.get("tone"), (int, float)) and c.get("call_date")]
        if not cs:
            continue
        c = max(cs, key=lambda c: c["call_date"])
        dirs = [g.get("direction") for g in c.get("guidance") or []]
        rows.append([d["company"]["ticker"], c["call_date"][:10], c.get("quarter"), round(c["tone"]),
                     directness(c.get("qa")), dirs.count("alzata"), dirs.count("ridotta"),
                     dirs.count("confermata"), dirs.count("prima")])
    rows.sort(key=lambda r: r[1], reverse=True)
    for r in rows[:recent]:
        d = next(x for x in results if x["company"]["ticker"] == r[0])
        c = max((c for c in d["calls"] if c.get("call_date")), key=lambda c: c["call_date"])
        w = c.get("tone_why") or {}
        why[r[0]] = {"it": w.get("it"), "en": w.get("en")} if isinstance(w, dict) else {"it": w, "en": w}
    return {"rows": rows, "why": why} if rows else None


def run(results):
    """-> il blocco "calltest" dell'indice, o None se non c'è nessuna call misurabile."""
    evs = events(results)
    if not evs:
        return None
    wd = [e for e in evs if e["dict"] is not None]
    agree = spearman([e["tone"] for e in wd], [e["dict"] for e in wd]) if len(wd) >= MIN_GROUP else None
    return {"calls": len(evs), "with_dict": len(wd), "with_sp": sum(1 for e in evs if e["sp"] is not None),
            "from": min(e["d"] for e in evs), "to": max(e["d"] for e in evs),
            "min": MIN_CALLS, "min_group": MIN_GROUP, "horizons": list(HORIZONS),
            "agree": agree,
            "h": {str(h): horizon(evs, h) for h in HORIZONS},
            "season": season(results),
            "scatter_h": SCATTER_H,
            "pts": [[e["t"], round(e["tone"]), round(e["car"][SCATTER_H], 2),
                     None if e["dict"] is None else round(e["dict"], 2)]
                    for e in sorted(evs, key=lambda e: e["d"]) if SCATTER_H in e["car"]]}
