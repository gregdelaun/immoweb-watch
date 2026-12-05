#!/usr/bin/env python3
"""Chasse au meublé 2 ch « luxe sous le marché » à Ixelles.

Deux sources, un mail de synthèse par jour (seulement s'il y a du neuf) :
  1. Groupes Facebook expats/logement (via Apify) : expats qui partent,
     reprises de bail, sous-locations d'appartements entiers.
  2. Immoweb Ixelles meublé ≥ 2 ch ≤ 3 000 € : annonces négociables
     (baisse de prix, en ligne depuis longtemps, €/m² sous la médiane, standing).

État : leads.json (ids uniquement pour Facebook : le dépôt est public).
Secrets : SMTP_PASSWORD, ALERT_TO, APIFY_TOKEN (env, ou fichiers locaux).
"""
import json, os, re, sys, html, hashlib, datetime, statistics, urllib.request, urllib.parse

import watch  # réutilise send_mail / secrets / UA

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "leads_config.json")))
STATE_PATH = os.path.join(HERE, "leads.json")
NOW = datetime.datetime.now(datetime.timezone.utc)
log = watch.log


# ---------------------------------------------------------------- state
def load_state():
    if os.path.exists(STATE_PATH):
        return json.load(open(STATE_PATH))
    return {"fb_seen": {}, "immo": {}, "seeded": False}


def save_state(st):
    json.dump(st, open(STATE_PATH, "w"), ensure_ascii=False, indent=1, sort_keys=True)


# ---------------------------------------------------------------- Facebook
def apify_token():
    t = os.environ.get("APIFY_TOKEN")
    if not t:
        p = os.path.expanduser("~/Desktop/TEST/brussels-event-leads/secrets/apify.json")
        if os.path.exists(p):
            t = json.load(open(p))["token"]
    return t


def apify(path, data=None, timeout=60):
    url = f"https://api.apify.com/v2/{path}{'&' if '?' in path else '?'}token={apify_token()}"
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def fb_posts():
    if not apify_token():
        log("no APIFY_TOKEN, skipping Facebook")
        return []
    used = apify("users/me/limits")["data"]["current"]["monthlyUsageUsd"]
    if used >= CFG["apify_monthly_budget_usd"]:
        log(f"Apify budget reached ({used:.2f} $), skipping Facebook")
        return []
    inp = {"startUrls": [{"url": g} for g in CFG["fb_groups"]],
           "resultsLimit": CFG["fb_posts_per_group"], "viewOption": "CHRONOLOGICAL",
           "onlyPostsNewerThan": CFG["fb_newer_than"]}
    items = apify("acts/apify~facebook-groups-scraper/run-sync-get-dataset-items?timeout=280", inp, timeout=320)
    posts = [p for p in items if p.get("text")]
    log(f"facebook: {len(posts)} posts ({used:.2f} $ used this month)")
    return posts


RX = lambda *w: re.compile("|".join(w), re.I)
FB_WHOLE = RX(r"\b(2|two|deux|3|three|trois)[\s-]*(bed|bedroom|chambres?|ch\b|slaapkamer)",
              r"\b2br\b", r"\bapartment\b", r"\bflat\b", r"\bappartement\b", r"\bduplex\b", r"\bpenthouse\b",
              r"\bloft\b", r"\bhouse\b", r"\bmaison\b")
FB_ROOM = RX(r"\broom\b(?! ?(apartment|flat))", r"\bchambre (à|a) louer\b", r"\bcolocation\b", r"\bcoloc\b",
             r"\broommates?\b", r"\bflatmates?\b", r"\bhousemates?\b", r"\bkot\b", r"\bshared\b", r"\bcoliving\b",
             r"\bstudio\b")
FB_SEEKING = RX(r"\b(i am|i'm|we are|we're) (currently )?(looking|searching)\b", r"\bje cherche\b", r"\bnous cherchons\b",
                r"(sommes|suis) (actuellement )?(à|a) la recherche", r"\brecherche (un|une|d'un|nouveau|appartement)", r"looking for a (flat|apartment|place|room)",
                r"\bon cherche\b", r"\blooking for (a|an)\b", r"\bsearching for\b", r"\bISO\b")
FB_AREA = RX(r"ixelles", r"elsene", r"\b1050\b", r"\b1180\b", r"\b1170\b", r"uccle", r"ukkel", r"boitsfort", r"bosvoorde",
             r"cambre", r"ter kamer", r"abbaye", r"[ée]tangs", r"flagey", r"ch[aâ]telain", r"avenue louise", r"galerie louise",
             r"quartier louise", r"bascule", r"vleurgat", r"brugmann", r"\bulb\b", r"saint[- ]job", r"sint[- ]job", r"churchill",
             r"observatoire", r"fort[- ]jaco", r"vert[- ]chasseur", r"prince d.orange", r"messidor", r"coghen", r"cavell",
             r"vanderkindere", r"altitude 100", r"coin du balai", r"place wiener", r"keym", r"tercoigne", r"floréal|floreal",
             r"le logis", r"drève|dreve", r"franklin roosevelt", r"diane", r"boondael", r"solbosch")
FB_DEAL = RX(r"leaving", r"moving out", r"relocat", r"take ?over", r"lease transfer", r"reprise", r"reprendre",
             r"sublet", r"sous[- ]?loc", r"\burgent", r"je quitte", r"nous quittons", r"d[ée]m[ée]nage",
             r"furniture included", r"fully furnished", r"meubl[ée]", r"furnished")
FB_HARD_ROOM = RX(r"chambres? (à|a|en) (louer|coloc)", r"colocation", r"\bcoloc\b", r"room (for rent|available)",
                  r"bedroom for rent", r"room in a", r"shared (house|flat|apartment)", r"flat ?share", r"kot\b",
                  r"(1|une?|one) (furnished )?(bed)?room (is )?(available|for rent|à louer)")
FB_NOISE = RX(r"(à|a) vendre", r"for sale", r"nettoyage", r"cleaning", r"d[ée]m[ée]nagement service", r"garage", r"parking (à|a) louer")
FURNISHED = RX(r"(?<!un)(?<!non )(?<!not )furnished", r"(?<!non )meubl[ée]", r"(?<!niet )gemeubeld", r"\bmeubel")
UNFURNISHED = RX(r"\bunfurnished\b", r"non[- ]meubl", r"not furnished", r"pas meubl", r"vide de meubles", r"niet gemeubeld")
PRICE = re.compile(r"(\d[\d\s.,]{2,6})\s?(€|eur|euros?)|(€|eur)\s?(\d[\d\s.,]{2,6})", re.I)


def fb_price(t):
    for m in PRICE.finditer(t):
        n = re.sub(r"[^\d]", "", m.group(1) or m.group(4) or "")
        if n and 600 <= int(n) <= 6000:
            return int(n)
    return None


def fb_classify(p):
    t = p["text"]
    if FB_SEEKING.search(t[:300]) or FB_HARD_ROOM.search(t) or FB_NOISE.search(t[:200]):
        return None
    if CFG.get("fb_require_furnished", True) and (not FURNISHED.search(t) or UNFURNISHED.search(t)):
        return None
    whole, room = FB_WHOLE.search(t), FB_ROOM.search(t)
    two_bed = re.search(r"\b(2|two|deux|3|three|trois)[\s-]*(bed|bedroom|chambres?|ch\b)|\b2br\b", t, re.I)
    if re.search(r"\b(1|one|une?)[\s-]*(bed|bedroom|chambre|ch\b)", t, re.I) and not two_bed:
        return None
    if not whole or (room and not two_bed):
        return None
    if not FB_AREA.search(t):
        return None
    price = fb_price(t)
    if price and price > CFG["fb_max_price"]:
        return None
    score = 2 * bool(two_bed) + 2 * bool(FB_AREA.search(t)) + len(set(m.group(0).lower() for m in FB_DEAL.finditer(t)))
    if score < CFG["fb_min_score"]:
        return None
    return {"score": score, "price": price, "two_bed": bool(two_bed), "area": bool(FB_AREA.search(t)),
            "deal": sorted(set(m.group(0).lower() for m in FB_DEAL.finditer(t)))}


# ---------------------------------------------------------------- Immoweb
LUX = RX(r"terrasse", r"jardin", r"standing", r"luxe", r"luxueu", r"prestige", r"penthouse", r"design", r"r[ée]nov",
         r"concierge", r"parking", r"garage", r"lumineu", r"haut de gamme", r"neuf", r"exceptionnel", r"superbe",
         r"sublime", r"magnifique", r"[ée]l[ée]gant", r"ch[aâ]telain", r"[ée]tangs", r"louise", r"cambre", r"abbaye")
COLOC = RX(r"coloc", r"colocation", r"co-living", r"coliving", r"chambre (à|a) louer", r"\bkot\b")
# anchor for estimating publication date from the (monotonic) Immoweb id,
# measured on this repo's own alert history (Oct–Dec 2026): ~2 440 ids/day
ID_ANCHOR, ID_ANCHOR_TS, IDS_PER_DAY = 22036741, datetime.datetime(2026, 12, 2, 17, 48, tzinfo=datetime.timezone.utc), 2440


def est_age_days(i):
    return max(0, (NOW - ID_ANCHOR_TS).days + (ID_ANCHOR - int(i)) / IDS_PER_DAY)


def immo_listings():
    out = []
    for page in range(1, 6):
        u = CFG["immoweb_url"] + f"&page={page}"
        req = urllib.request.Request(u, headers={"User-Agent": watch.UA, "Accept": "application/json",
                                                 "Accept-Language": "fr-BE,fr;q=0.9"})
        with urllib.request.urlopen(req, timeout=40) as r:
            d = json.loads(r.read().decode())
        res = d.get("results") or []
        out += res
        if len(res) < 30:
            break
    return out


def immo_deals(st):
    raw = immo_listings()
    rows = []
    for r in raw:
        p, pr = r.get("property") or {}, r.get("price") or {}
        rent = ((r.get("transaction") or {}).get("rental") or {})
        title = p.get("title") or ""
        beds, surf, price = p.get("bedroomCount") or 0, p.get("netHabitableSurface"), rent.get("monthlyRentalPrice")
        if not price or COLOC.search(title) or not (2 <= beds <= 3) or (price / max(beds, 1) < 600):
            continue
        loc = p.get("location") or {}
        pic = ((r.get("media") or {}).get("pictures") or [{}])[0]
        rows.append({"id": str(r["id"]), "title": title, "rent": price, "costs": rent.get("monthlyRentalCosts"),
                     "old": pr.get("oldValue"), "flag_drop": "new_price" in ((r.get("flags") or {}).get("secondary") or []),
                     "beds": beds, "surface": surf, "ppsqm": round(price / surf, 1) if surf else None,
                     "street": " ".join(x for x in [loc.get("street"), loc.get("number")] if x),
                     "agency": r.get("customerName"), "image": pic.get("largeUrl") or pic.get("mediumUrl"),
                     "url": f"https://www.immoweb.be/fr/annonce/{r['id']}", "floor": loc.get("floor")})
    ppsqm = [x["ppsqm"] for x in rows if x["ppsqm"]]
    median = statistics.median(ppsqm) if ppsqm else None
    log(f"immoweb: {len(raw)} results, {len(rows)} 2-3 ch apartments, median {median} €/m²")
    deals = []
    for x in rows:
        h = st["immo"].setdefault(x["id"], {"first_seen": NOW.isoformat(timespec="seconds"), "prices": [], "notified": []})
        if not h["prices"] or h["prices"][-1][1] != x["rent"]:
            h["prices"].append([NOW.date().isoformat(), x["rent"]])
        h["last_seen"] = NOW.isoformat(timespec="seconds")
        first_price = h["prices"][0][1]
        age = est_age_days(x["id"])
        sig = []
        drop_from = max(filter(None, [x["old"], first_price]))
        if drop_from > x["rent"]:
            sig.append(f"baisse de prix : {drop_from} → {x['rent']} €")
        elif x["flag_drop"]:
            sig.append("prix revu à la baisse (Immoweb)")
        if age >= CFG["stale_days"]:
            sig.append(f"en ligne depuis ~{int(age)} jours")
        if median and x["ppsqm"] and x["ppsqm"] <= median * CFG["underpriced_ratio"]:
            sig.append(f"{x['ppsqm']} €/m² vs médiane Ixelles {median:.1f} (−{100 - 100 * x['ppsqm'] / median:.0f} %)")
        lux = sorted(set(m.group(0).lower() for m in LUX.finditer(x["title"])))
        big = (x["surface"] or 0) >= CFG["min_surface_luxury"]
        if not sig or not (lux or big):
            continue
        disc = 0.85 if age >= 60 or len(sig) >= 2 else 0.90
        x.update(signals=sig, lux=lux, age=int(age), median=median,
                 offer=int(round(x["rent"] * disc / 50) * 50), key="|".join(s.split(":")[0] for s in sig))
        if x["key"] not in h["notified"]:
            x["new"] = True
            h["notified"].append(x["key"])
        deals.append(x)
    # forget listings gone for > 30 days
    for k in list(st["immo"]):
        if st["immo"][k].get("last_seen", "") < (NOW - datetime.timedelta(days=30)).isoformat():
            del st["immo"][k]
    return deals


# ---------------------------------------------------------------- messages
def immo_message(x):
    return (f"Bonjour,\n\nNous sommes très intéressés par votre appartement {x['street'] or ''} ({x['beds']} ch, "
            f"{x['surface'] or '?'} m²). Nous sommes un couple de trentenaires, sans enfant ni animal, revenus stables, "
            f"non-fumeurs, et cherchons un bail de longue durée (3 ans ou plus) avec une entrée rapide.\n\n"
            f"Nous pourrions signer rapidement à {x['offer']} € charges hors, avec garantie locative complète. "
            f"Seriez-vous ouverts à en discuter et à organiser une visite cette semaine ?\n\nBien à vous,\n"
            f"{CFG['signature']}")


def fb_message(p):
    return (f"Hi! We saw your post and are very interested in the apartment. We're a calm couple in our thirties "
            f"(no kids, no pets, non-smokers, stable income) looking for a long-term place in Ixelles, and could "
            f"take over the lease and furniture quickly, which would save you the notice period. "
            f"Could we visit this week?\n\n{CFG['signature']}")


# ---------------------------------------------------------------- mail
E = html.escape
BTN = "background:#111;color:#fff;text-decoration:none;padding:7px 12px;border-radius:6px;display:inline-block;font-size:13px"


def msg_box(t):
    return (f'<details style="margin-top:8px"><summary style="cursor:pointer;color:#06c;font-size:13px">Message prêt à copier</summary>'
            f'<pre style="white-space:pre-wrap;font-family:inherit;font-size:13px;background:#f6f6f6;padding:10px;border-radius:6px">{E(t)}</pre></details>')


def fb_card(p, c):
    tags = " · ".join(filter(None, ["2-3 ch" if c["two_bed"] else None, "Ixelles et environs" if c["area"] else None,
                                     f"{c['price']} €" if c["price"] else None] + c["deal"][:4]))
    return (f'<div style="border:1px solid #e5e5e5;border-radius:10px;padding:12px;margin:0 0 14px">'
            f'<div style="font-size:12px;color:#777">{E(p.get("groupTitle") or "")} · {E((p.get("time") or "")[:10])}</div>'
            f'<div style="font-weight:600;margin:4px 0">{E(tags)}</div>'
            f'<div style="color:#333;font-size:14px;white-space:pre-wrap">{E(p["text"][:600])}{"…" if len(p["text"]) > 600 else ""}</div>'
            f'<div style="margin-top:10px"><a style="{BTN}" href="{E(p["url"])}">Voir le post</a></div>{msg_box(fb_message(p))}</div>')


def immo_card(x):
    img = f'<img src="{E(x["image"])}" width="200" style="border-radius:8px;display:block">' if x["image"] else ""
    sig = "".join(f"<li>{E(s)}</li>" for s in x["signals"])
    meta = " · ".join(E(str(b)) for b in [f"{x['beds']} ch", f"{x['surface']} m²" if x["surface"] else None,
                                          f"étage {x['floor']}" if x["floor"] else None, x["agency"]] if b)
    new = '<span style="background:#e8f5e9;color:#1b5e20;font-size:11px;padding:2px 6px;border-radius:4px">NOUVEAU</span> ' if x.get("new") else ""
    return (f'<table cellpadding="0" cellspacing="0" style="margin:0 0 16px;border:1px solid #e5e5e5;border-radius:10px;width:100%"><tr>'
            f'<td style="padding:12px;vertical-align:top;width:200px"><a href="{E(x["url"])}">{img}</a></td>'
            f'<td style="padding:12px;vertical-align:top;font-size:14px">{new}<b style="font-size:17px">{x["rent"]} €</b>'
            f' → offre suggérée <b style="color:#1b5e20">{x["offer"]} €</b>'
            f'<div style="font-weight:600;margin-top:4px">{E(x["street"])} · {E(x["title"])}</div>'
            f'<div style="color:#777;font-size:12px">{meta}</div><ul style="margin:6px 0;padding-left:18px">{sig}</ul>'
            f'<a style="{BTN}" href="{E(x["url"])}">Voir l\'annonce</a>{msg_box(immo_message(x))}</td></tr></table>')


def main():
    dry = "--dry-run" in sys.argv
    st = load_state()
    errors = []

    fb_new = []
    try:
        for p in fb_posts():
            pid = hashlib.sha1((p.get("url") or p["text"][:200]).encode()).hexdigest()[:16]
            if pid in st["fb_seen"]:
                continue
            st["fb_seen"][pid] = NOW.date().isoformat()
            c = fb_classify(p)
            if c:
                fb_new.append((p, c))
        cutoff = (NOW - datetime.timedelta(days=45)).date().isoformat()
        st["fb_seen"] = {k: v for k, v in st["fb_seen"].items() if v >= cutoff}
    except Exception as ex:
        errors.append(f"Facebook : {ex!r}")
        log(f"facebook failed: {ex!r}")

    deals = []
    try:
        if CFG.get("immoweb_enabled", True):
            deals = immo_deals(st)
    except Exception as ex:
        errors.append(f"Immoweb : {ex!r}")
        log(f"immoweb failed: {ex!r}")

    fb_new.sort(key=lambda pc: -pc[1]["score"])
    deals.sort(key=lambda x: (not x.get("new"), -len(x["signals"]), x["rent"]))
    new_deals = [x for x in deals if x.get("new")]
    log(f"facebook matches: {len(fb_new)}, immoweb deals: {len(deals)} ({len(new_deals)} new)")

    first = not st.get("seeded")
    st["seeded"] = True
    st["last_run"] = NOW.isoformat(timespec="seconds")
    if dry:
        for p, c in fb_new:
            print("FB", c, p["text"][:160].replace("\n", " "))
        for x in deals:
            print("IMMO", x["rent"], x["offer"], x["signals"], x["lux"], x["url"])
        return
    if fb_new or new_deals:
        parts = ['<div style="font-family:-apple-system,Helvetica,Arial,sans-serif;max-width:680px;color:#222">']
        if first:
            parts.append("<p>✅ Chasse au meublé Ixelles activée. Un mail par jour, uniquement quand il y a du neuf : "
                         "appartements entiers 2-3 ch postés hors agences dans les groupes Facebook de Bruxelles "
                         "(expats qui partent, reprises de bail, bouche à oreille).</p>")
        if fb_new:
            parts.append(f"<h2 style='font-size:18px'>👋 Groupes Facebook expats ({len(fb_new)})</h2>")
            parts += [fb_card(p, c) for p, c in fb_new]
        show = (deals if first else new_deals)[:CFG.get("max_immo_per_mail", 12)]
        if show:
            parts.append(f"<h2 style='font-size:18px'>📉 Immoweb négociables ({len(show)})</h2>")
            parts += [immo_card(x) for x in show]
        if errors:
            parts.append(f"<p style='color:#b00;font-size:12px'>{E(' / '.join(errors))}</p>")
        parts.append("<p style='color:#999;font-size:11px'>gregdelaun/immoweb-watch · leads.py</p></div>")
        n = len(fb_new) + len(show)
        subject = f"🔎 Ixelles meublé : {n} piste{'s' if n > 1 else ''}" + (f" dont {len(fb_new)} expat{'s' if len(fb_new) > 1 else ''}" if fb_new else "")
        text = "\n\n".join([p["url"] for p, _ in fb_new] + [x["url"] for x in show])
        watch.send_mail(subject, "".join(parts), text or "Activé")
    save_state(st)
    if errors and not (fb_new or deals):
        sys.exit(1)


if __name__ == "__main__":
    main()
