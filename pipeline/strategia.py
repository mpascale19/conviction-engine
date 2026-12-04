"""Il portafoglio degli insider: se avessi comprato ogni volta che un insider compra.

La curva dopo un acquisto (eventstudy.py) risponde a "in media, che cosa
succede dopo?". Questa pagina risponde alla domanda che fa chi investe: se
avessi seguito la regola giorno per giorno, con i soldi veri, quanto avrei
oggi rispetto a chi ha comprato l'S&P 500 e l'ha tenuto?

La regola, scritta prima di guardare il risultato e uguale per tutte e tre le
varianti:

1. **Il segnale.** Un acquisto sul mercato (codice P del Form 4) diventa noto al
   più tardi due giorni lavorativi dopo, entro le 22 di New York. Per non usare
   niente che allora non si sapeva, si compra alla chiusura della **terza**
   seduta dopo il giorno dell'acquisto (ENTRY): a quel punto anche il modulo
   depositato all'ultimo minuto è pubblico da una seduta intera.
2. **Che cosa si guarda quel giorno.** Le varianti usano solo le operazioni già
   pubbliche: "più persone" vuol dire almeno tre persone diverse che hanno
   comprato negli ultimi 30 giorni, contando solo i moduli già depositati. Il
   backtest della pagina Backtest conta anche chi compra dopo, e va bene per
   misurare un effetto, non per una regola da seguire.
3. **Quanto si tiene.** 60 sedute (HOLD), circa tre mesi, poi si vende alla
   chiusura. Se un titolo è già in portafoglio un nuovo segnale non raddoppia
   la posizione e non la allunga.
4. **Quanto si mette.** Pesi uguali fra i titoli in portafoglio, ogni giorno.
   Senza titoli i soldi restano fermi e non rendono niente (nessun tasso).
5. **Costi.** 10 punti base (COST) a ogni acquisto e a ogni vendita, sulla
   quota di quel titolo. Il ribilanciamento quotidiano verso pesi uguali non
   si paga: è la semplificazione più generosa della regola, ed è dichiarata.

Accanto c'è la versione **coperta**: ogni titolo comprato insieme a una
vendita della stessa somma sull'ETF del suo settore. Toglie il mercato e il
settore e lascia solo la scelta dei titoli, cioè proprio quello che gli
insider dovrebbero saper fare.

Il limite più grande non è nella regola ma nell'elenco: le 400 aziende sono
quelle di oggi. Chi è fallito o è stato comprato nel frattempo non c'è, e
questo gonfia i risultati del passato (survivorship bias). La pagina lo dice
prima dei numeri, non dopo.
"""
from bisect import bisect_left
from datetime import date, timedelta

from . import rules

ENTRY = 3          # sedute fra il giorno dell'acquisto e la chiusura a cui si compra
HOLD = 60          # sedute in portafoglio
COST = 0.001       # 10 punti base per lato
LOOKBACK = 30      # giorni di calendario per contare le persone (come cluster_days)
NW_LAG = 10        # sedute di ritardo nell'errore standard di Newey-West
YEAR = 252         # sedute in un anno
MIN_TRADES = 20    # sotto questo numero di operazioni una variante non si mostra
DAY_LO, DAY_HI = -0.5, 1.0   # il rendimento di un giorno di un titolo, al massimo: vedi _day
OPEN_MAX = 40      # le posizioni aperte che l'indice si porta dietro, per variante

VARIANTS = ("all", "cluster", "senior")


# ----------------------------------------------------------------- i segnali
def _px(rows):
    """[{d, c}] o [[d, c]] -> (date, chiusure), solo le chiusure valide, in ordine."""
    out = []
    for r in rows or []:
        d, c = (r["d"], r["c"]) if isinstance(r, dict) else (r[0], r[1])
        if c:
            out.append((d, float(c)))
    out.sort()
    return [d for d, _ in out], [c for _, c in out]


def signals(tx, cfg, variant):
    """Le operazioni di un'azienda -> i giorni in cui la variante dà il segnale.

    Ogni acquisto diventa noto il giorno stesso + ENTRY sedute; qui si lavora in
    giorni di calendario solo per contare le persone (LOOKBACK), e la seduta
    d'ingresso si cerca dopo, sui prezzi. -> [(giorno dell'acquisto, persone, apicale)].
    """
    titles = cfg["rules"]["senior_titles"]
    need = cfg["rules"].get("cluster_min_people", 3)
    buys = sorted((t for t in tx or [] if t.get("kind") == "BUY"), key=lambda t: t["date"])
    out, j = [], 0
    for i, t in enumerate(buys):
        day = date.fromisoformat(t["date"][:10])
        lo = (day - timedelta(days=LOOKBACK)).isoformat()
        while buys[j]["date"][:10] < lo:
            j += 1
        # solo chi ha comprato fino a oggi: i moduli dei giorni dopo non sono ancora pubblici
        people = {x["who"] for x in buys[j:i + 1]}
        senior = rules.is_senior(t, titles)
        ok = (variant == "all" or (variant == "cluster" and len(people) >= need)
              or (variant == "senior" and senior))
        if ok:
            out.append((t["date"][:10], len(people), senior))
    return out


def trades(d, cfg, variant):
    """Un'azienda -> le sue operazioni della variante: [{t, i, x, entry, exit, ...}].

    `i` e `x` sono gli indici della seduta d'ingresso e d'uscita nei prezzi del
    titolo; un'operazione ancora aperta ha `x` sull'ultima seduta e open True.
    """
    dates, px = _px(d.get("_px_long"))
    if len(dates) < ENTRY + 2:
        return []
    out, busy_until = [], -1
    for day, people, senior in signals(d.get("tx"), cfg, variant):
        k = bisect_left(dates, day)
        if k >= len(dates):
            continue
        if (date.fromisoformat(dates[k]) - date.fromisoformat(day)).days > rules.START_GAP_DAYS:
            continue                          # un buco nei prezzi: niente prezzo per quel giorno
        i = k + ENTRY
        if i >= len(dates) or i <= busy_until:
            continue                          # già in portafoglio, o non ancora comprabile
        x = min(i + HOLD, len(dates) - 1)
        out.append({"t": d["company"]["ticker"], "i": i, "x": x, "entry": dates[i], "exit": dates[x],
                    "open": i + HOLD > len(dates) - 1, "people": people, "senior": senior,
                    "ret": px[x] / px[i] - 1})
        busy_until = x
    return out


# ----------------------------------------------------------------- il portafoglio
def _day(r):
    """Un giorno di un titolo, limitato fra -50% e +100%. Fra i prezzi ci sono chiusure
    sbagliate (SUPN -84% in un giorno, poi di nuovo su): con il 3% del portafoglio
    in quel titolo, un +500% del giorno dopo sposterebbe tutta la curva. I due
    limiti sono simmetrici in logaritmo (metà e doppio), così una chiusura sbagliata
    che va e torna si annulla. -> (rendimento, True se limitato)."""
    if r < DAY_LO:
        return DAY_LO, True
    if r > DAY_HI:
        return DAY_HI, True
    return r, False


def portfolio(results, cfg, variant, market):
    """-> (giorni, rendimenti del portafoglio, coperti, del mercato, posizioni per giorno, operazioni)."""
    mdates, mpx = _px(market)
    if len(mdates) < 2:
        return None
    flows = {}            # giorno -> [rendimento, coperto] di ogni posizione aperta quel giorno
    entries, exits = {}, {}
    all_trades, capped = [], []
    for d in results:
        tr = trades(d, cfg, variant)
        if not tr:
            continue
        dates, px = _px(d.get("_px_long"))
        bdates, bpx = _px(d.get("_bench_long"))
        bmap = dict(zip(bdates, bpx))
        for t in tr:
            hedge = 0.0
            for j in range(t["i"] + 1, t["x"] + 1):
                r, cut = _day(px[j] / px[j - 1] - 1)
                if cut:
                    capped.append({"t": t["t"], "d": dates[j], "r": round((px[j] / px[j - 1] - 1) * 100, 1)})
                b0, b1 = bmap.get(dates[j - 1]), bmap.get(dates[j])
                rb = (b1 / b0 - 1) if (b0 and b1) else 0.0
                flows.setdefault(dates[j], []).append((r, r - rb))
                hedge += r - rb
            t["hedge"] = hedge
            entries[t["entry"]] = entries.get(t["entry"], 0) + 1
            if not t["open"]:
                exits[t["exit"]] = exits.get(t["exit"], 0) + 1
            all_trades.append(t)
    if not all_trades:
        return None
    first = min(t["entry"] for t in all_trades)
    k0 = bisect_left(mdates, first)
    days, rs, hs, ms, ns = [], [], [], [], []
    held = 0
    for k in range(max(k0, 1), len(mdates)):
        day = mdates[k]
        f = flows.get(day) or []
        n = len(f)
        r = sum(x[0] for x in f) / n if n else 0.0
        h = sum(x[1] for x in f) / n if n else 0.0
        # i costi: chi esce paga sulla sua quota di oggi, chi entra sulla quota che avrà
        out_n, in_n = exits.get(day, 0), entries.get(day, 0)
        c = (COST * out_n / n if n else 0.0) + (COST * in_n / max(n - out_n + in_n, 1) if in_n else 0.0)
        days.append(day), rs.append(r - c), hs.append(h - c), ns.append(n)
        ms.append(mpx[k] / mpx[k - 1] - 1)
        held = n
    return {"days": days, "r": rs, "h": hs, "m": ms, "n": ns, "trades": all_trades, "held": held, "capped": capped}


# ----------------------------------------------------------------- le misure
def _curve(rs):
    v, out = 1.0, []
    for r in rs:
        v *= 1 + r
        out.append(v)
    return out


def max_drawdown(curve):
    """-> (perdita massima dal picco, in frazione negativa, giorno del picco, giorno del minimo) come indici."""
    peak, pk, worst, w = curve[0] if curve else 1.0, 0, 0.0, (0, 0)
    for i, v in enumerate(curve):
        if v > peak:
            peak, pk = v, i
        dd = v / peak - 1
        if dd < worst:
            worst, w = dd, (pk, i)
    return worst, w[0], w[1]


def _mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def _sd(xs):
    if len(xs) < 2:
        return 0.0
    m = _mean(xs)
    return (sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) ** 0.5


def nw_se(xs, lag=NW_LAG):
    """L'errore standard della media con la correzione di Newey-West: le posizioni
    durano 60 sedute e si sovrappongono, quindi i giorni vicini non sono indipendenti."""
    n = len(xs)
    if n < 2:
        return None
    m = _mean(xs)
    e = [x - m for x in xs]
    s = sum(v * v for v in e) / n
    for L in range(1, min(lag, n - 1) + 1):
        g = sum(e[i] * e[i - L] for i in range(L, n)) / n
        s += 2 * (1 - L / (lag + 1)) * g
    return (max(s, 0.0) / n) ** 0.5


def stats(rs, ms, days):
    """Le misure di una serie di rendimenti giornalieri, con lo SPY come confronto."""
    n = len(rs)
    if n < 2:
        return None
    cv = _curve(rs)
    years = n / YEAR
    sd = _sd(rs)
    dd, pk, lo = max_drawdown(cv)
    mm = _mean(ms)
    vm = sum((m - mm) ** 2 for m in ms)
    beta = (sum((r - _mean(rs)) * (m - mm) for r, m in zip(rs, ms)) / vm) if vm else 0.0
    resid = [r - beta * m for r, m in zip(rs, ms)]
    se = nw_se(resid)
    a = _mean(resid)
    return {"total": round((cv[-1] - 1) * 100, 1),
            "cagr": round((cv[-1] ** (1 / years) - 1) * 100, 1) if years > 0 and cv[-1] > 0 else None,
            "vol": round(sd * YEAR ** 0.5 * 100, 1),
            "sharpe": round(_mean(rs) / sd * YEAR ** 0.5, 2) if sd else None,
            "mdd": round(dd * 100, 1), "mdd_from": days[pk], "mdd_to": days[lo],
            "beta": round(beta, 2),
            "alpha": round(a * YEAR * 100, 1),          # all'anno, in punti percentuali
            "alpha_t": round(a / se, 2) if se else None}


def yearly(days, series):
    """{nome: rendimenti giornalieri} -> [{y, nome: rendimento dell'anno in %}]."""
    out, cur = [], None
    for k, day in enumerate(days):
        y = day[:4]
        if cur is None or cur["y"] != y:
            cur = {"y": y, "_": {s: 1.0 for s in series}, "days": 0}
            out.append(cur)
        for s, rs in series.items():
            cur["_"][s] *= 1 + rs[k]
        cur["days"] += 1
    for row in out:
        for s, v in row.pop("_").items():
            row[s] = round((v - 1) * 100, 1)
    return out


def weekly(days, curves):
    """Un punto per settimana (l'ultima seduta), e sempre l'ultimo giorno: la curva per il sito."""
    keep = []
    for k, day in enumerate(days):
        nxt = days[k + 1] if k + 1 < len(days) else None
        if nxt is None or date.fromisoformat(nxt).isocalendar()[:2] != date.fromisoformat(day).isocalendar()[:2]:
            keep.append(k)
    return {"d": [days[k] for k in keep],
            **{name: [round(cv[k] * 100, 2) for k in keep] for name, cv in curves.items()}}


def run_variant(results, cfg, variant, market):
    p = portfolio(results, cfg, variant, market)
    if not p:
        return None
    tr = p["trades"]
    closed = [t for t in tr if not t["open"]]
    if len(closed) < MIN_TRADES:
        return None
    days, rs, hs, ms, ns = p["days"], p["r"], p["h"], p["m"], p["n"]
    net = [t["ret"] - 2 * COST for t in closed]
    inv = [n for n in ns if n]
    opened = sorted((t for t in tr if t["open"]), key=lambda t: t["entry"], reverse=True)
    return {
        "from": days[0], "to": days[-1],
        "curve": weekly(days, {"s": _curve(rs), "h": _curve(hs), "m": _curve(ms)}),
        "strat": stats(rs, ms, days), "hedged": stats(hs, ms, days), "market": stats(ms, ms, days),
        "years": yearly(days, {"s": rs, "h": hs, "m": ms}),
        "trades": {"n": len(tr), "closed": len(closed),
                   "hit": round(sum(1 for x in net if x > 0) / len(net) * 100),
                   "avg": round(_mean(net) * 100, 2),
                   "hedge_avg": round(_mean([t["hedge"] for t in closed]) * 100, 2),
                   "best": {"t": max(closed, key=lambda t: t["ret"])["t"],
                            "ret": round(max(t["ret"] for t in closed) * 100, 1)},
                   "avg_pos": round(_mean(inv), 1) if inv else 0,
                   "max_pos": max(ns) if ns else 0,
                   "exposure": round(len(inv) / len(ns) * 100)},
        # i giorni limitati da _day, da guardare a mano: di solito una chiusura sbagliata
        "capped": p["capped"][:20], "capped_n": len(p["capped"]),
        "now": {"n": p["held"],
                "open": [{"t": t["t"], "entry": t["entry"], "ret": round(t["ret"] * 100, 1),
                          "hedge": round(t["hedge"] * 100, 1), "people": t["people"], "senior": t["senior"],
                          "left": t["i"] + HOLD - t["x"]} for t in opened[:OPEN_MAX]]},
    }


def run(results, cfg, market):
    """-> il blocco "strategy" dell'indice, o None senza prezzi del mercato o senza operazioni."""
    out = {v: run_variant(results, cfg, v, market) for v in VARIANTS}
    if not any(out.values()):
        return None
    return {"rules": {"entry": ENTRY, "hold": HOLD, "cost_bp": round(COST * 10000),
                      "lookback": LOOKBACK, "min_people": cfg["rules"].get("cluster_min_people", 3),
                      "nw_lag": NW_LAG, "day_lo": round(DAY_LO * 100), "day_hi": round(DAY_HI * 100), "market": "SPY", "companies": len(results)},
            "variants": out}
