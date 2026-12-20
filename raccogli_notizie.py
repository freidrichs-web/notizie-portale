"""Novità per categoria: ogni giorno legge le fonti di fonti.json (feed RSS/Atom o pagine delle notizie) e salva
le novità con data, fonte, titolo, link e categorie (macro-categorie e specializzazioni di categorie.json).

Regole:
- delle fonti ufficiali salva titolo, data, link e il breve sommario del feed, quando c'è;
- di riviste e associazioni salva il sommario che la fonte mette nel proprio feed, mai il testo dell'articolo;
- delle riviste (tipo "rivista") salva titolo, data, fonte e link (più il sommario del feed, se c'è): mai il testo;
- senza feed basta la pagina o l'archivio delle notizie, perché le novità servono solo come spunto;
- non scarica gli articoli: il testo si legge sulla fonte;
- tiene solo le novità degli ultimi MAX_GIORNI giorni (quelle senza data restano);
- le fonti con "solo_con_categoria" tengono solo le novità che le parole chiave assegnano a una categoria;
- a ogni giro ricalcola le categorie di tutte le righe e completa le date mancanti, se la fonte ora le mostra.

Uso: python raccogli_notizie.py [chiave ...]   (vuoto = tutte le fonti attive)"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from lxml import etree

BASE = Path(__file__).resolve().parent
DATI = BASE / "dati"
NOTIZIE = DATI / "notizie.csv"
VISTI = DATI / "visti.json"
STATO = DATI / "stato_fonti.json"
UA = "notizie-portale/1.0 (+https://github.com/freidrichs-web/notizie-portale)"
S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Language": "it-IT,it;q=0.9"})
ORA = datetime.now(timezone.utc)
PUBBLICATE = DATI / "pubblicate.csv"
MAX_GIORNI = 120
ULTIMO_ERRORE = ""
# Proxy di base, come nelle altre repo (proxy pubblici italiani da proxifly e proxyscrape): ogni pagina https si legge
# prima tramite proxy; la lettura diretta si usa solo se nessun proxy risponde. Un rifiuto esplicito del sito
# (403, 202, 429...) non si aggira cambiando proxy né leggendo direttamente: un sito che rifiuta le letture
# automatiche resta escluso. Solo indirizzi https, con verifica del certificato: il proxy fa da tunnel cifrato e
# non può leggere né cambiare le pagine.
PROXY_ELENCHI = [
    "https://cdn.jsdelivr.net/gh/proxifly/free-proxy-list@main/proxies/countries/IT/data.txt",
    "https://api.proxyscrape.com/v4/free-proxy-list/get?request=display_proxies&proxy_format=protocolipport"
    "&format=text&country=it&timeout=10000",
]
# Altri elenchi di proxy italiani. Righe ip:porta (proxy http): solproxy e ProxyGenerator (Stable/Italy);
# JSON con il protocollo: xyzs996.
PROXY_IT_RIGHE = [
    "https://raw.githubusercontent.com/solproxy/sol-free-proxy-list/main/countries/IT.txt",
    "https://raw.githubusercontent.com/proxygenerator1/ProxyGenerator/main/Stable/country/Italy/ALL.txt",
]
PROXY_IT_XYZS = "https://cdn.jsdelivr.net/gh/xyzs996/free-proxy-health-list@main/proxies/countries/it/data.json"
MAX_PROXY_PER_PAGINA = 15   # proxy nuovi da provare per ogni pagina, prima di passare alla lettura diretta
MAX_PROXY_PER_GIRO = 150    # tetto complessivo di tentativi in un giro
_proxy: dict = {"elenco": None, "buono": None, "provati": 0, "guasti": set()}
CAMPI = ["id", "data", "trovata", "fonte", "tipo_fonte", "ambito", "titolo", "sommario", "link", "macro",
         "specializzazioni", "duplicato_di", "gia_pubblicata"]
PAROLE_VUOTE = set("""il lo la i gli le un uno una di a da in con su per tra fra e o ed che del dello della dei degli delle
al allo alla ai agli alle dal dallo dalla dai dagli dalle nel nello nella nei negli nelle sul sullo sulla sui sugli sulle
è non come più anche ecco cosa quali quale quando dove nuovo nuova nuovi nuove the of and to for on with new""".split())


def elenco_proxy() -> list[str]:
    if _proxy["elenco"] is None:
        elenco = []
        for fonte in PROXY_ELENCHI:
            try:
                elenco += [r.strip() for r in requests.get(fonte, timeout=30).text.split() if "://" in r]
            except requests.RequestException as e:
                print(f"  elenco proxy non disponibile: {str(e)[:80]}")
        for fonte in PROXY_IT_RIGHE:
            try:
                elenco += [f"http://{r.strip()}" for r in requests.get(fonte, timeout=30).text.split()
                           if re.fullmatch(r"[\d.]+:\d+", r.strip())]
            except requests.RequestException as e:
                print(f"  elenco proxy non disponibile: {str(e)[:80]}")
        try:
            schema = {"http": "http", "https": "http", "socks4": "socks4", "socks5": "socks5h"}
            elenco += [f"{schema[p['protocol']]}://{p['host']}:{p['port']}"
                       for p in requests.get(PROXY_IT_XYZS, timeout=30).json()
                       if str(p.get("country", "")).upper() == "IT" and p.get("protocol") in schema]
        except (requests.RequestException, ValueError, KeyError, TypeError) as e:
            print(f"  elenco proxy non disponibile: {str(e)[:80]}")
        visti = set()
        _proxy["elenco"] = [u.replace("socks5://", "socks5h://") for u in elenco if not (u in visti or visti.add(u))]
        print(f"  {len(_proxy['elenco'])} proxy italiani nell'elenco")
    return _proxy["elenco"]


def get_proxy(url: str) -> tuple[requests.Response | None, bool]:
    """Richiesta tramite proxy: prima quello che ha già funzionato in questo giro, poi i successivi.
    Restituisce (pagina o None, il sito ha risposto)."""
    global ULTIMO_ERRORE
    if not url.startswith("https://"):
        return None, False
    candidati = ([_proxy["buono"]] if _proxy["buono"] else []) + [
        p for p in elenco_proxy() if p != _proxy["buono"] and p not in _proxy["guasti"]]
    nuovi = 0
    for p in candidati:
        if p != _proxy["buono"]:
            if nuovi >= MAX_PROXY_PER_PAGINA or _proxy["provati"] >= MAX_PROXY_PER_GIRO:
                break
            nuovi += 1
            _proxy["provati"] += 1
        try:
            r = S.get(url, timeout=(8, 30), proxies={"http": p, "https": p})
        except requests.exceptions.SSLError as e:
            if "CERTIFICATE_VERIFY_FAILED" in str(e) or "certificate verify failed" in str(e):
                # il certificato non valido è del sito, non del proxy: inutile provarne altri
                ULTIMO_ERRORE = f"certificato https non valido per {url}"
                print(f"  {ULTIMO_ERRORE}")
                return None, True
            _proxy["guasti"].add(p)
            if p == _proxy["buono"]:
                _proxy["buono"] = None
            continue
        except requests.RequestException:
            _proxy["guasti"].add(p)  # proxy spento o lento: non si riprova in questo giro
            if p == _proxy["buono"]:
                _proxy["buono"] = None
            continue
        if r.status_code >= 500 and r.status_code != 522:
            # errore del sito: si tiene il proxy e si passa alla lettura diretta
            _proxy["buono"] = p
            ULTIMO_ERRORE = f"risposta {r.status_code} da {url} (tramite proxy)"
            print(f"  {ULTIMO_ERRORE}")
            return None, False
        if r.status_code == 522:
            continue  # il proxy non arriva al sito: si prova il successivo
        _proxy["buono"] = p
        if r.status_code == 200:
            print(f"  letta tramite proxy {p}")
            ULTIMO_ERRORE = ""
            return r, True
        ULTIMO_ERRORE = f"risposta {r.status_code} da {url} (tramite proxy)"
        print(f"  {ULTIMO_ERRORE}")
        return None, True  # il sito ha risposto: un rifiuto non si aggira cambiando proxy
    return None, False


def get(url: str) -> requests.Response | None:
    """Pagina con risposta 200, altrimenti None; il motivo resta in ULTIMO_ERRORE.
    Le pagine https passano prima dal proxy di base; se nessun proxy risponde si legge direttamente.
    403, 404, 410, 429 e 202 (di solito un controllo anti-bot) non si ritentano; un timeout si ritenta una volta."""
    global ULTIMO_ERRORE
    r, risposto = get_proxy(url)
    if r is not None or risposto:
        return r
    if url.startswith("https://"):
        print("  nessun proxy ha risposto: lettura diretta")
    timeout = 0
    for n in range(3):
        try:
            r = S.get(url, timeout=45)
            if r.status_code == 200:
                ULTIMO_ERRORE = ""
                return r
            ULTIMO_ERRORE = f"risposta {r.status_code} da {url}"
            print(f"  {ULTIMO_ERRORE}")
            if r.status_code < 500:
                return None
        except requests.Timeout:
            ULTIMO_ERRORE = f"timeout da {url}"
            print(f"  {ULTIMO_ERRORE}")
            timeout += 1
            if timeout >= 2:
                break
        except requests.RequestException as e:
            ULTIMO_ERRORE = f"errore {str(e)[:150]}"
            print(f"  {ULTIMO_ERRORE}")
        time.sleep(5 * (n + 1))
    return None


def pulisci(t: str | None) -> str:
    t = re.sub(r"<[^>]+>", " ", t or "")
    return " ".join(t.split())


MESI = {}
for _i, _nomi in enumerate([("gennaio", "january", "gen", "jan"), ("febbraio", "february", "feb"),
                            ("marzo", "march", "mar"), ("aprile", "april", "apr"), ("maggio", "may", "mag"),
                            ("giugno", "june", "giu", "jun"), ("luglio", "july", "lug", "jul"),
                            ("agosto", "august", "ago", "aug"), ("settembre", "september", "set", "sep", "sept"),
                            ("ottobre", "october", "ott", "oct"), ("novembre", "november", "nov"),
                            ("dicembre", "december", "dic", "dec")], 1):
    for _n in _nomi:
        MESI[_n] = _i
_MESE = "|".join(sorted(MESI, key=len, reverse=True))
RE_GMA = re.compile(rf"(?<!\d)(\d{{1,2}})(?:°|º)?\s+({_MESE})\.?,?\s+(\d{{4}})(?!\d)", re.I)
RE_MGA = re.compile(rf"(?<![a-z])({_MESE})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})(?!\d)", re.I)


def _valida(a: int, m: int, g: int) -> str:
    try:
        d = datetime(a, m, g, tzinfo=timezone.utc)
    except ValueError:
        return ""
    if d.year < 2000 or (d - ORA).days > 1:
        return ""
    return d.date().isoformat()


def data_iso(t: str | None) -> str:
    """Prima data riconosciuta nel testo: RFC 822, ISO, gg/mm/aaaa, '15 dicembre 2026', 'December 15, 2026'."""
    if not t:
        return ""
    t = " ".join(t.split())
    try:
        d = parsedate_to_datetime(t)
        return _valida(d.year, d.month, d.day)
    except (TypeError, ValueError, IndexError):
        pass
    trovate = []
    for m in re.finditer(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)", t):
        trovate.append((m.start(), int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in re.finditer(r"(?<!\d)(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})(?!\d)", t):
        trovate.append((m.start(), int(m.group(3)), int(m.group(2)), int(m.group(1))))
    for m in RE_GMA.finditer(t):
        trovate.append((m.start(), int(m.group(3)), MESI[m.group(2).lower()], int(m.group(1))))
    for m in RE_MGA.finditer(t):
        trovate.append((m.start(), int(m.group(3)), MESI[m.group(1).lower()], int(m.group(2))))
    for _, a, me, g in sorted(trovate):
        d = _valida(a, me, g)
        if d:
            return d
    return ""


def data_da_link(url: str) -> str:
    m = re.search(r"/(20\d{2})[/-](\d{1,2})[/-](\d{1,2})(?:/|$|-)", url)
    return _valida(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else ""


def leggi_feed(xml: bytes, base: str) -> list[dict] | None:
    try:
        root = etree.fromstring(xml, etree.XMLParser(recover=True, huge_tree=True))
    except etree.XMLSyntaxError:
        return None
    if root is None:
        return None
    nome = etree.QName(root).localname.lower()
    if nome not in ("rss", "feed", "rdf"):
        return None
    out = []
    for it in root.iter("{*}item", "{*}entry", "item", "entry"):
        def campo(*nomi):
            for n in nomi:
                el = it.find(f"{{*}}{n}")
                if el is None:
                    el = it.find(n)
                if el is not None:
                    return el
            return None
        tit = campo("title")
        link = campo("link")
        href = ""
        if link is not None:
            href = (link.get("href") or link.text or "").strip()
        dt = campo("pubDate", "published", "updated", "date")
        som = campo("description", "summary")
        titolo = pulisci("".join(tit.itertext()) if tit is not None else "")
        if titolo and href:
            out.append({"titolo": titolo, "link": urljoin(base, href),
                        "data": data_iso(dt.text if dt is not None else ""),
                        "sommario": pulisci("".join(som.itertext()) if som is not None else "")[:600]})
    return out


def trova_feed(html: bytes, base: str) -> str | None:
    root = etree.fromstring(html, etree.HTMLParser(recover=True))
    if root is None:
        return None
    for el in root.iter("link"):
        if (el.get("rel") or "").lower() == "alternate" and "xml" in (el.get("type") or "").lower() and el.get("href"):
            return urljoin(base, el.get("href"))
    return None


def _testo_fuori(el, a) -> str:
    """Testo di el senza quello del link a (così una data nel titolo non conta come data della notizia)."""
    parti = []
    def giro(x):
        if x is a:
            if a.tail:
                parti.append(a.tail)
            return
        if isinstance(x.tag, str):
            if x.text:
                parti.append(x.text)
            for c in x:
                giro(c)
        if x is not el and x.tail:
            parti.append(x.tail)
    giro(el)
    return " ".join(parti)


def data_vicino(a, link: str, titolo_ok) -> str:
    """Data della notizia: si sale dal link finché il blocco contiene solo questa notizia, cercando
    prima <time datetime>, poi una data scritta; se non c'è, la data nel link."""
    p = a
    for _ in range(5):
        p = p.getparent()
        if p is None:
            break
        altri = {x.get("href") for x in p.iter("a") if x.get("href") and titolo_ok(x)}
        if len(altri) > 1:
            break
        for t in p.iter("time"):
            d = data_iso(t.get("datetime") or "") or data_iso("".join(t.itertext()))
            if d:
                return d
        d = data_iso(_testo_fuori(p, a))
        if d:
            return d
    return data_da_link(link)


def leggi_pagina(html: bytes, base: str, filtro: str | None, titolo_min: int = 35) -> list[dict]:
    """Elenco delle notizie da una pagina HTML: i link del contenuto principale con un titolo vero
    (almeno titolo_min caratteri; meno per gli archivi con titoli brevi, come "N. 412 del 14 dicembre 2026")."""
    root = etree.fromstring(html, etree.HTMLParser(recover=True))
    if root is None:
        return []
    for el in root.xpath("//nav|//header|//footer|//script|//style|//aside"):
        el.getparent().remove(el)
    host = urlparse(base).netloc

    def titolo_ok(a) -> bool:
        href = a.get("href") or ""
        n = len(pulisci("".join(a.itertext())))
        if not titolo_min <= n <= 300 or href.startswith(("#", "mailto:", "javascript:")):
            return False
        return not filtro or bool(re.search(filtro, urljoin(base, href)))

    out, visti = [], set()
    for a in root.iter("a"):
        href = a.get("href") or ""
        titolo = re.sub(r"^(leggi di più|leggi tutto|continua a leggere|read more)\s*", "", pulisci("".join(a.itertext())), flags=re.I)
        if not titolo_ok(a):
            continue
        url = urljoin(base, href)
        if urlparse(url).netloc != host or url.rstrip("/") == base.rstrip("/"):
            continue
        if url in visti:
            continue
        visti.add(url)
        data = data_vicino(a, url, titolo_ok)
        if not data:  # titoli con la data, come "(12/11/2026) DOC..." o "N. 412 del 14 dicembre 2026"
            data = data_iso(titolo)
        out.append({"titolo": titolo, "link": url, "data": data, "sommario": ""})
    return out[:60]


def leggi_modifiche_norme(testo_csv: str, link_base: str) -> list[dict]:
    """Righe di modifiche.csv della repo norme-portale: una novità per ogni norma cambiata."""
    out = []
    for r in csv.DictReader(testo_csv.splitlines(), delimiter=";"):
        art = (r.get("articoli_cambiati") or "").split()
        dove = f": articoli {', '.join(art[:8])}" + ("…" if len(art) > 8 else "") if art else ""
        out.append({"titolo": f"Modificata {r['titolo']}{dove}", "data": r["data"],
                    "link": f"{link_base}#{r['chiave']}-{r['data']}", "sommario": ""})
    return out


def categorie(testo: str, cat: dict) -> tuple[list[str], list[str]]:
    t = " " + testo.lower() + " "
    macro, spec = set(), []
    for m, specs in cat.items():
        if m.startswith("_"):
            continue
        for s, parole in specs.items():
            if any(re.search(r"(?<![a-zà-ù])" + re.escape(p.lower()), t) for p in parole):
                if not s.startswith("_"):
                    spec.append(s)
                macro.add(m)
    return sorted(macro), spec


def parole(titolo: str) -> set[str]:
    t = re.sub(r"[^0-9a-zà-ù ]", " ", titolo.lower())
    return {w[:7] for w in t.split() if len(w) > 2 and w not in PAROLE_VUOTE}


def simili(a: set[str], b: set[str]) -> bool:
    """Stessa notizia se i titoli hanno almeno il 60% di parole importanti in comune (radici di 7 lettere)."""
    if len(a) < 3 or len(b) < 3:
        return False
    return len(a & b) / len(a | b) >= 0.6 or len(a & b) >= 5 and len(a & b) / min(len(a), len(b)) >= 0.8


def gia_pubblicate() -> list[tuple[set[str], str, str]]:
    """Articoli già pubblicati sul sito (dati/pubblicate.csv: titolo, link, data, fonte_ufficiale), se il file c'è."""
    if not PUBBLICATE.exists():
        return []
    out = []
    for r in csv.DictReader(PUBBLICATE.open(encoding="utf-8")):
        out.append((parole(r.get("titolo", "")), r.get("link", ""), r.get("fonte_ufficiale", "")))
    return out


def segna_duplicati(righe: list[dict]) -> None:
    """Per ogni novità: duplicato_di = id della prima novità uguale arrivata negli ultimi 21 giorni da un'altra fonte;
    gia_pubblicata = link del nostro articolo se ne abbiamo già pubblicato uno sullo stesso fatto."""
    pubbl = gia_pubblicate()
    viste: list[tuple[set[str], str, str, str]] = []  # parole, id, data trovata, fonte
    for r in righe:
        p = parole(r["titolo"])
        r["duplicato_di"] = ""
        for pv, idv, dv, fv in reversed(viste):
            if dv and r["trovata"] and (datetime.fromisoformat(r["trovata"]) - datetime.fromisoformat(dv)).days > 21:
                break
            if fv != r["fonte"] and simili(p, pv):
                r["duplicato_di"] = idv
                break
        r["gia_pubblicata"] = ""
        for pp, link, fonte_uff in pubbl:
            if (fonte_uff and fonte_uff == r["link"]) or simili(p, pp):
                r["gia_pubblicata"] = link or "si"
                break
        viste.append((p, r["id"], r["trovata"], r["fonte"]))


def sommario_per(f: dict, v: dict) -> str:
    return v["sommario"]


def segna_errore(st: dict, motivo: str = "") -> None:
    st["ultimo_errore"] = ORA.date().isoformat()
    st["errore"] = (motivo or ULTIMO_ERRORE or "errore sconosciuto")[:200]


def sistema_vecchie(vecchie: list[dict], fonti: dict, cat: dict, date_lette: dict,
                    sommari_letti: dict) -> list[dict]:
    """Righe già salvate: completa le date che ora si leggono, aggiunge le categorie che categorie.json ora trova
    (quelle già assegnate restano: per le riviste il sommario del feed non è salvato),
    toglie le novità più vecchie di MAX_GIORNI e quelle fuori tema delle fonti con solo_con_categoria."""
    per_nome = {f["nome"]: f for f in fonti.values()}
    limite = (ORA - timedelta(days=MAX_GIORNI)).date().isoformat()
    out = []
    for r in vecchie:
        if not r.get("data") and date_lette.get(r["link"]):
            r["data"] = date_lette[r["link"]]
        if not r.get("sommario") and sommari_letti.get(r["link"]):
            r["sommario"] = sommari_letti[r["link"]]
        if r.get("data") and r["data"] < limite:
            continue
        f = per_nome.get(r["fonte"], {})
        predef = f.get("macro_predefinite", [])
        macro, spec = categorie(r["titolo"] + " " + (r.get("sommario") or ""), cat)
        macro = set(macro) | {m for m in (r.get("macro") or "").split("|") if m and m not in predef}
        spec = list(dict.fromkeys([x for x in (r.get("specializzazioni") or "").split("|") if x] + spec))
        if f.get("solo_con_categoria") and not macro:
            continue
        macro |= set(predef)
        r["macro"], r["specializzazioni"] = "|".join(sorted(macro)), "|".join(spec)
        out.append(r)
    print(f"Righe già salvate: {len(vecchie)}, tenute {len(out)}")
    return out


def main() -> int:
    fonti = json.loads((BASE / "fonti.json").read_text(encoding="utf-8"))["fonti"]
    cat = json.loads((BASE / "categorie.json").read_text(encoding="utf-8"))
    DATI.mkdir(exist_ok=True)
    visti = set(json.loads(VISTI.read_text(encoding="utf-8"))) if VISTI.exists() else set()
    stato = json.loads(STATO.read_text(encoding="utf-8")) if STATO.exists() else {}
    scelte = sys.argv[1:] or [k for k, f in fonti.items() if f.get("attiva", True)]
    nuove, date_lette, sommari_letti = [], {}, {}
    for k in scelte:
        f = fonti[k]
        print(f"== {f['nome']}", flush=True)
        st = stato.setdefault(k, {})
        st["controllata"] = ORA.isoformat(timespec="seconds")
        voci, modo, r = None, "feed", None
        feed = f.get("feed") or st.get("feed")
        if feed and f.get("tipo") != "norme":  # feed già trovato: si legge quello, senza passare dalla home
            rf = get(feed)
            voci = leggi_feed(rf.content, feed) if rf is not None else None
        if voci is None:
            r = get(f["url"])
            if r is None and f.get("tipo") == "norme" and ULTIMO_ERRORE.startswith("risposta 404"):
                # norme-portale crea modifiche.csv solo alla prima legge cambiata: finché non c'è, nessuna novità
                print("  modifiche.csv non c'è ancora: nessuna legge modificata")
                st.update(modo="norme", ultime_nuove=0)
                st.pop("ultimo_errore", None)
                st.pop("errore", None)
                continue
            if r is None:
                segna_errore(st)
                continue
            if f.get("tipo") == "norme":
                voci, modo = leggi_modifiche_norme(r.text, f.get("link", f["url"])), "norme"
            else:
                voci = leggi_feed(r.content, f["url"])
        if voci is None and modo == "feed":
            feed = trova_feed(r.content, f["url"])
            if feed:
                rf = get(feed)
                voci = leggi_feed(rf.content, feed) if rf is not None else None
                if voci is not None:
                    st["feed"] = feed
        if voci is None:
            # senza feed basta la pagina o l'archivio delle notizie: le novità servono solo come spunto
            voci = leggi_pagina(r.content, f["url"], f.get("filtro_link"), f.get("titolo_min", 35))
            modo = "pagina"
            if f.get("tipo") == "rivista":  # delle riviste lette dalla pagina solo titolo, data e link
                for v in voci:
                    v["sommario"] = ""
        st["modo"] = modo
        st.pop("ultimo_errore", None)
        st.pop("errore", None)
        n = scartate = 0
        limite = (ORA - timedelta(days=MAX_GIORNI)).date().isoformat()
        for v in voci:
            if v["data"]:
                date_lette[v["link"]] = v["data"]
            if sommario_per(f, v):
                sommari_letti[v["link"]] = sommario_per(f, v)
            chiave = hashlib.sha1(v["link"].encode()).hexdigest()[:16]
            if chiave in visti:
                continue
            visti.add(chiave)
            if v["data"] and v["data"] < limite:
                scartate += 1
                continue
            macro, spec = categorie(v["titolo"] + " " + v["sommario"], cat)
            if f.get("solo_con_categoria") and not macro:
                scartate += 1
                continue
            for m in f.get("macro_predefinite", []):
                if m not in macro:
                    macro.append(m)
            nuove.append({"id": chiave, "ambito": f.get("ambito", "IT"), "data": v["data"], "trovata": ORA.date().isoformat(), "fonte": f["nome"],
                          "tipo_fonte": f.get("tipo", "ufficiale"), "titolo": v["titolo"],
                          "sommario": sommario_per(f, v),
                          "link": v["link"], "macro": "|".join(sorted(macro)), "specializzazioni": "|".join(spec)})
            n += 1
        st["ultime_nuove"] = n
        print(f"  {len(voci)} voci ({modo}), {n} nuove" + (f", {scartate} scartate (vecchie o fuori tema)" if scartate else ""))
        time.sleep(2)
    vecchie = list(csv.DictReader(NOTIZIE.open(encoding="utf-8"))) if NOTIZIE.exists() else []
    for r in vecchie:  # righe salvate prima delle colonne nuove
        r.setdefault("id", hashlib.sha1(r["link"].encode()).hexdigest()[:16])
        if not r.get("ambito"):
            r["ambito"] = next((x.get("ambito", "IT") for x in fonti.values() if x["nome"] == r["fonte"]), "IT")
    tutte = sistema_vecchie(vecchie, fonti, cat, date_lette, sommari_letti) + nuove
    tutte.sort(key=lambda r: (r["trovata"], r["data"] or r["trovata"]))
    segna_duplicati(tutte)
    with NOTIZIE.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CAMPI, extrasaction="ignore")
        w.writeheader()
        w.writerows(tutte)
    print(f"Duplicati segnati: {sum(1 for r in tutte if r['duplicato_di'])}, già pubblicate: "
          f"{sum(1 for r in tutte if r['gia_pubblicata'])}")
    VISTI.write_text(json.dumps(sorted(visti)), encoding="utf-8")
    STATO.write_text(json.dumps(stato, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    print(f"Totale nuove: {len(nuove)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
