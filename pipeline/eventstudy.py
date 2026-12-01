"""Che cosa succede dopo un acquisto, seduta per seduta.

Il backtest guarda un numero solo per campagna: il rendimento oltre il settore
dopo 60 sedute. Qui si guarda tutto il percorso, dai 20 giorni di borsa prima
del primo acquisto ai 120 dopo. È lo "studio di evento" classico della finanza:
si allineano tutte le campagne sul loro giorno zero e si fa la media.

Come si calcola:

- **L'unità è la campagna**, come nel backtest (pipeline/bonus.py): gli
  acquisti di un'azienda entro 90 giorni dal primo sono una prova sola. Il
  giorno zero è la prima seduta dal giorno del primo acquisto (al più 7 giorni
  dopo, altrimenti la campagna non entra).
- **Rendimento oltre il settore, cumulato**: ogni seduta, il rendimento del
  titolo meno quello del suo ETF di settore; la curva è la loro somma a partire
  da 20 sedute prima, dove vale zero. Se il settore non ha il prezzo di quella
  seduta, la campagna si ferma lì.
- **Ogni campagna conta finché ha dati**: una campagna di due mesi fa entra
  nella curva fino a +40 e poi esce. Per questo la pagina dice, per ogni
  seduta, su quante campagne è fatta la media. I valori di una campagna sono
  limitati a ±50 punti, come nel backtest, perché un solo caso estremo non
  sposti tutta la curva.
- **L'incertezza tiene conto delle campagne vicine nel tempo.** Campagne di
  aziende diverse negli stessi mesi vivono la stessa borsa e non sono prove
  indipendenti. L'errore standard è quello "a grappoli" (cluster-robust),
  con i grappoli fatti di blocchi di 87 giorni di calendario come nella prova
  all'indietro (pipeline/predict.py). La banda è ±1,96 errori standard.

Il giorno zero è il giorno dell'operazione, non quello in cui la si viene a
sapere: il Form 4 arriva entro due giorni lavorativi. Chi legge i Form 4 può
comprare al più presto dal giorno +2, e la tabella dei tratti lo separa.

**Le vendite** (run_sell) si misurano allo stesso modo, con le stesse regole
per campagne, cluster e dirigenti. Le vendite discrezionali sono la prova; le
vendite programmate da un piano 10b5-1 sono il confronto, perché la data la
decide un piano firmato mesi prima e non dovrebbero dire niente. È anche la
prova della penalità di −10 punti per un dirigente apicale che vende, che fino
a qui era scritta a mano senza nessun dato dietro.

**Vendere dopo aver parlato bene** (dal 1° dicembre 2026, l'idea del
professore). Una vendita discrezionale fatta entro SAY_DAYS giorni da un
comunicato in cui i dirigenti parlano molto meglio del solito (le loro frasi,
z ≥ 1 rispetto alle trimestrali precedenti: pipeline/comunicati.py) potrebbe
essere il caso in cui chi vende sa qualcosa: dice una cosa e ne fa un'altra.
I gruppi `say_*` la isolano:

- `say_up`: vendite discrezionali dopo un comunicato ottimista;
- `say_usual`: vendite discrezionali con un comunicato nella stessa finestra ma
  nei toni soliti, cioè lo stesso momento del trimestre (dopo i conti si può
  vendere, prima no): è il confronto giusto, perché toglie l'effetto della
  finestra di trading e quello della deriva dopo i conti;
- `say_up_plan`: vendite programmate dopo un comunicato ottimista: se anche
  loro scendono, il calo viene dal comunicato e non da chi vende;
- `say_up_senior`: come `say_up`, ma vende un dirigente apicale.

sell_rule() trasforma il risultato nella regola della voce insider: i −10
punti valgono solo se le vendite dopo un comunicato ottimista sono seguite da
un calo che il caso non spiega (t ≤ −2 sul tratto fino a +60, almeno
MIN_EVENTS campagne). Altrimenti la vendita di un dirigente non toglie punti.
"""
from bisect import bisect_left, bisect_right
from datetime import date

from . import alphavantage, bonus, comunicati, rules

PRE = 20                 # sedute prima del giorno zero
POST = 120               # sedute dopo
BLOCK_DAYS = 87          # grappoli dell'errore standard: come la prova all'indietro
CAP = bonus.CAP          # ±50 punti per campagna
MIN_EVENTS = 20          # sotto questo numero di campagne un punto della curva non si disegna
PUBLIC_DAY = 2           # il Form 4 è pubblico al più tardi due giorni lavorativi dopo
SAY_DAYS = 30            # una vendita "dopo un comunicato" se il comunicato è al più di 30 giorni prima
SAY_UP = 1.0             # z delle frasi dei dirigenti da cui il comunicato è "ottimista" (comunicati.mood)
RULE_T = -2.0            # la penalità vale se il tratto fino a +60 ha t sotto questa soglia

# I gruppi che la pagina confronta: lo stesso significato del backtest.
GROUPS = {
    "all": lambda c: True,
    "cluster": lambda c: c["cluster"],
    "solo": lambda c: not c["cluster"],
    "senior": lambda c: c["senior"],
    "other": lambda c: not c["senior"],
    "beat": lambda c: c.get("beat") is True,
    "nobeat": lambda c: c.get("beat") is False,
    "large": lambda c: (c.get("size") or "large") == "large",
    "mid": lambda c: c.get("size") == "mid",
    "small": lambda c: c.get("size") == "small",
}

# Per le vendite: tutto sulle discrezionali, più le programmate come confronto.
GROUPS_SELL = {
    "all": lambda c: not c["plan"],
    "plan": lambda c: c["plan"],
    "cluster": lambda c: not c["plan"] and c["cluster"],
    "solo": lambda c: not c["plan"] and not c["cluster"],
    "senior": lambda c: not c["plan"] and c["senior"],
    "other": lambda c: not c["plan"] and not c["senior"],
    "large": lambda c: not c["plan"] and (c.get("size") or "large") == "large",
    "mid": lambda c: not c["plan"] and c.get("size") == "mid",
    "small": lambda c: not c["plan"] and c.get("size") == "small",
    # l'idea del professore: vendere dopo aver parlato bene
    "say_up": lambda c: not c["plan"] and (c.get("say") is not None and c["say"] >= SAY_UP),
    "say_usual": lambda c: not c["plan"] and (c.get("say") is not None and c["say"] < SAY_UP),
    "say_up_plan": lambda c: c["plan"] and (c.get("say") is not None and c["say"] >= SAY_UP),
    "say_up_senior": lambda c: not c["plan"] and c["senior"] and (c.get("say") is not None and c["say"] >= SAY_UP),
}

# I tratti della tabella: (id, da, a). "da" è la seduta il cui valore si toglie.
SEGMENTS = (("before", -PRE, -1),          # i 20 giorni prima dell'acquisto
            ("first", -1, PUBLIC_DAY - 1),  # giorno zero e +1: il Form 4 non è ancora pubblico
            ("to60", PUBLIC_DAY - 1, 60),   # da quando il Form 4 è pubblico a +60
            ("to120", PUBLIC_DAY - 1, 120))


def campaigns(results, cfg, kind="BUY"):
    """Le campagne di un tipo di operazione (acquisti, o un tipo di vendita) di tutte le aziende,
    con le caratteristiche del backtest. Il cluster conta le persone che fanno la stessa cosa."""
    nd = cfg["rules"]["cluster_days"]
    titles = cfg["rules"]["senior_titles"]
    rows = []
    for d in results:
        tx = [t for t in (d.get("tx") or []) if t["kind"] == kind]
        earn = d.get("_earn_long") or []
        rel = d.get("_rel") or []
        rdays = [r["d"] for r in rel]
        for t in tx:
            day = date.fromisoformat(t["date"])
            near = {x["who"] for x in tx if abs((date.fromisoformat(x["date"]) - day).days) <= nd}
            ls = alphavantage.last_surprise(earn, t["date"]) if earn else None
            rows.append({"car": 0.0, "t": d["company"]["ticker"], "d": t["date"],
                         "people": len(near), "senior": rules.is_senior(t, titles),
                         "beat": (ls["sp"] > 0) if ls else None, "size": d.get("size") or "large",
                         "say": _say(rel, rdays, t["date"][:10])})
    return bonus.campaigns(rows, cfg["rules"]["cluster_min_people"])


def _say(rel, rdays, day):
    """Il tono dell'ultimo comunicato dei SAY_DAYS giorni prima di `day` (comunicati.as_of), senza
    rileggere ogni volta tutti i comunicati dell'azienda: in 30 giorni ce ne stanno al più una ventina."""
    if not rel:
        return None
    i = bisect_right(rdays, day)
    return comunicati.as_of(rel[max(0, i - 40):i], day, "q", SAY_DAYS)


def path(px, bench, day, pre=PRE, post=POST, dates=None, bmap=None):
    """Il rendimento cumulato oltre il settore, in punti percentuali, dalla seduta -pre in poi.

    `px` e `bench`: [{d, c}] in ordine di data. -> lista di valori per le sedute
    -pre, -pre+1, ... finché ci sono dati (al massimo fino a +post), o None se la
    campagna non si può misurare (prezzi che non arrivano a -pre, giorno zero
    troppo lontano dal giorno dell'acquisto). `dates` e `bmap` (le date di `px`
    e il settore per data) si possono passare già pronti quando lo stesso titolo
    ha molte campagne, come succede con le vendite.
    """
    i0 = bisect_left(dates or [p["d"] for p in px], day) if px else None
    if i0 is None or i0 >= len(px) or i0 - pre < 0:
        return None
    if (date.fromisoformat(px[i0]["d"]) - date.fromisoformat(day[:10])).days > rules.START_GAP_DAYS:
        return None
    b = bmap if bmap is not None else {p["d"]: p["c"] for p in bench}
    out, cum = [0.0], 0.0
    for i in range(i0 - pre + 1, min(i0 + post, len(px) - 1) + 1):
        p0, p1 = px[i - 1], px[i]
        b0, b1 = b.get(p0["d"]), b.get(p1["d"])
        if not (p0["c"] and p1["c"] and b0 and b1):
            break                         # un buco nel settore: la campagna si ferma qui
        cum += (p1["c"] / p0["c"] - 1) - (b1 / b0 - 1)
        out.append(max(-CAP, min(CAP, cum * 100)))
    return out


def _block(day):
    return date.fromisoformat(day[:10]).toordinal() // BLOCK_DAYS


def mean_se(vals):
    """[(giorno della campagna, valore)] -> (media, errore standard a grappoli, n, grappoli)."""
    n = len(vals)
    if n < 2:
        return None
    m = sum(v for _, v in vals) / n
    by = {}
    for day, v in vals:
        g = _block(day)
        by[g] = by.get(g, 0.0) + (v - m)
    G = len(by)
    if G < 2:
        return None
    # varianza a grappoli della media, con la correzione per pochi grappoli G/(G-1)
    var = sum(s * s for s in by.values()) / (n * n) * G / (G - 1)
    return m, var ** 0.5, n, G


def _curve(evs):
    """Media e banda per ogni seduta da -PRE a +POST."""
    mean, lo, hi, cnt = [], [], [], []
    for k in range(PRE + POST + 1):
        vals = [(e["d"], e["path"][k]) for e in evs if len(e["path"]) > k]
        r = mean_se(vals) if len(vals) >= MIN_EVENTS else None
        if r is None:
            mean.append(None), lo.append(None), hi.append(None), cnt.append(len(vals))
            continue
        m, se, n, _ = r
        mean.append(round(m, 2)), lo.append(round(m - 1.96 * se, 2)), hi.append(round(m + 1.96 * se, 2))
        cnt.append(n)
    return {"mean": mean, "lo": lo, "hi": hi, "n": cnt}


def _segments(evs):
    """I tratti della tabella, con la loro incertezza."""
    out = {}
    for sid, a, b in SEGMENTS:
        ia, ib = a + PRE, b + PRE
        vals = [(e["d"], e["path"][ib] - e["path"][ia]) for e in evs if len(e["path"]) > ib]
        r = mean_se(vals)
        if r is None:
            out[sid] = {"n": len(vals)}
            continue
        m, se, n, G = r
        out[sid] = {"mean": round(m, 2), "se": round(se, 2), "t": round(m / se, 2) if se else None,
                    "n": n, "blocks": G, "pos": round(sum(1 for _, v in vals if v > 0) / n * 100)}
    return out


def _measure(results, camps):
    """Campagne -> campagne con la loro curva, solo quelle che si possono misurare."""
    by_t = {d["company"]["ticker"]: d for d in results}
    prices = {}
    evs = []
    for c in camps:
        d = by_t.get(c["t"])
        if c["t"] not in prices:
            px = [{"d": x[0], "c": x[1]} for x in (d.get("_px_long") or []) if x[1]]
            bench = d.get("_bench_long") or []
            prices[c["t"]] = (px, bench, [p["d"] for p in px], {p["d"]: p["c"] for p in bench})
        px, bench, dates, bmap = prices[c["t"]]
        p = path(px, bench, c["d"], dates=dates, bmap=bmap) if px and bench else None
        if p is not None:
            evs.append(dict(c, path=p))
    return evs


def run(results, cfg):
    """-> il blocco "event" dell'indice, o None se le campagne misurabili sono troppo poche."""
    return _block_of(_measure(results, campaigns(results, cfg)), GROUPS)


def run_sell(results, cfg):
    """-> il blocco "event_sell": la stessa curva dopo una vendita discrezionale, con le
    vendite programmate come confronto. None se le discrezionali misurabili sono troppo poche."""
    disc = [dict(c, plan=False) for c in campaigns(results, cfg, "SELL_D")]
    plan = [dict(c, plan=True) for c in campaigns(results, cfg, "SELL_P")]
    evs = _measure(results, disc + plan)
    if sum(1 for e in evs if not e["plan"]) < MIN_EVENTS:
        return None
    out = _block_of(evs, GROUPS_SELL, count=lambda e: not e["plan"])
    out["side"] = "sell"
    out["say_days"] = SAY_DAYS
    out["rule"] = sell_rule(out)
    return out


def sell_rule(ev):
    """Il blocco delle vendite -> la regola della penalità per la vendita di un dirigente.

    {"apply": True/False, "group", "mean", "t", "n", "usual_mean", "usual_t"}: la
    penalità vale solo se le vendite discrezionali dopo un comunicato ottimista
    sono seguite da un calo che il caso non spiega. Senza dati: apply False.
    """
    g = ((ev or {}).get("groups") or {})
    seg = ((g.get("say_up") or {}).get("seg") or {}).get("to60") or {}
    us = ((g.get("say_usual") or {}).get("seg") or {}).get("to60") or {}
    n, m, t = seg.get("n") or 0, seg.get("mean"), seg.get("t")
    ok = n >= MIN_EVENTS and m is not None and t is not None and m < 0 and t <= RULE_T
    return {"apply": bool(ok), "group": "say_up", "n": n, "mean": m, "t": t,
            "usual_mean": us.get("mean"), "usual_t": us.get("t"), "say_days": SAY_DAYS}


def _block_of(evs, groups_def, count=lambda e: True):
    main = [e for e in evs if count(e)]
    if len(main) < MIN_EVENTS:
        return None
    groups = {}
    for gid, f in groups_def.items():
        sub = [e for e in evs if f(e)]
        groups[gid] = {"camp": len(sub), "curve": _curve(sub), "seg": _segments(sub)}
    return {"pre": PRE, "post": POST, "public_day": PUBLIC_DAY, "min": MIN_EVENTS,
            "block_days": BLOCK_DAYS, "camp": len(main),
            "from": min(e["d"] for e in main), "to": max(e["d"] for e in main),
            "groups": groups}
