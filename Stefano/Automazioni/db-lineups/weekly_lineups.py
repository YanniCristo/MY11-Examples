"""Formazioni della settimana per DB LINEUPS MY11 (automatico, GitHub Actions).

Regole: REGOLE_FORMAZIONI_SETTIMANA.md (stessa cartella).

Ogni esecuzione:
1. guarda le partite di ieri e di oggi (ora italiana) dei campionati e delle coppe
   scelti e prende quelle "di cartello" secondo il giorno (ven 5, sab 10, dom 10,
   mar 5 e mer 5 di coppa 1, gio 3 di coppa 2 + 2 di coppa 3);
2. per ogni partita finita crea le due formazioni (casa e trasferta) con modulo,
   posizioni, sostituti nella riserva del titolare uscito, gol, assist, autogol,
   gol subiti, gialli, rossi, doppio giallo (senza voti);
3. legge il DB online (Firestore catalog/db_lineups_v3), sostituisce la sezione
   "weekend", toglie le formazioni con più di 7 giorni e, se è cambiato
   qualcosa, pubblica una versione nuova (i telefoni la scaricano all'apertura).

Uso:
  python3 weekly_lineups.py                 # pubblica (serve FIREBASE_SA_KEY)
  python3 weekly_lineups.py --prova         # non pubblica, scrive anteprima.json
  python3 weekly_lineups.py --prova --giorno 2026-11-29
"""
import argparse
import datetime as dt
import difflib
import html
import json
import os
import re
import sys
import unicodedata
import urllib.request
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
ROME = ZoneInfo('Europe/Rome')
# Progetto Firebase dove sta il DB (segreto/variabile FIREBASE_PROJECT su GitHub).
PROJECT = os.environ.get('FIREBASE_PROJECT') or 'my11-dev'
BASE = f'https://firestore.googleapis.com/v1/projects/{PROJECT}/databases/(default)/documents'
DOC = 'catalog/db_lineups_v3'
META = 'catalog/db_lineups_v3_meta'
# Dalla build 65 l'app legge db_lineups_v4 (DB con la Lega turca, immagini
# presenti solo da quella build). Il robot scrive la stessa sezione in tutti e
# due: v3 per le versioni vecchie, v4 per le nuove. Base iniziale di ognuno.
TARGETS = [(DOC, META, 'db_base.json'),
           ('catalog/db_lineups_v4', 'catalog/db_lineups_v4_meta', 'db_base_v4.json'),
           # build 66+: nuove leghe (Grecia, Danimarca, Austria, Svizzera,
           # Scozia) e seconde divisioni.
           ('catalog/db_lineups_v5', 'catalog/db_lineups_v5_meta', 'db_base_v5.json')]


# Immagini di maglie/loghi presenti nelle build vecchie (fino alla 64).
def _assets(name):
    return set(open(os.path.join(HERE, name)).read().split('\n')) - {''}


# Immagini presenti nelle build vecchie: v3 = fino alla 64, v4 = la 65.
LEGACY_ASSETS = _assets('legacy_assets_v3.txt')
ASSETS_BY_DOC = {DOC: LEGACY_ASSETS,
                 'catalog/db_lineups_v4': _assets('legacy_assets_v4.txt')}


def legacy_v3(section, assets=None):
    """Versioni vecchie (db_lineups_v3): non hanno le cartelle nuove (Lega
    turca, olandese, belga, club aggiunti). Un club che prima stava in Other
    Europe (Galatasaray, Ajax, Anderlecht…) torna lì; le squadre senza
    immagine nelle build vecchie si tolgono."""
    assets = LEGACY_ASSETS if assets is None else assets
    sec = json.loads(json.dumps(section))

    def fix(p):
        if not isinstance(p, str) or not p.startswith(('Maglie/', 'Loghi/')) \
                or p.startswith(('Maglie/Standard/', 'Maglie/Nazionali/', 'Maglie/Basket/')):
            return p, True
        if p in assets:
            return p, True
        kind, file = p.split('/', 1)[0], p.rsplit('/', 1)[1]
        if f'{kind}/Europe/Other Europe/{file}' in assets:
            return f'{kind}/Europe/Other Europe/{file}', True
        return p, False

    for f in sec.get('folders', []):
        keep = []
        for t in f.get('teams', []):
            ok = True
            for k in ('logo', 'logoRight', 'jersey'):
                t[k], good = fix(t.get(k))
                if not good:
                    if k == 'logoRight':
                        t[k] = '-'
                    else:
                        ok = False
            for p in t.get('players', []):
                for k in ('jersey', 'reserveJersey'):
                    if k in p:
                        p[k], good = fix(p[k])
                        ok = ok and good
            if ok:
                keep.append(t)
        f['teams'] = keep
    sec['folders'] = [f for f in sec.get('folders', []) if f.get('teams')]
    return sec


def publish_section(s, section, now, prova=False):
    """Mette `section` (weekend o totw) in ogni catalogo di TARGETS e pubblica
    quelli cambiati. Ritorna le versioni pubblicate."""
    done = []
    for doc, meta_doc, base in TARGETS:
        sec = (legacy_v3(section, ASSETS_BY_DOC[doc]) if doc in ASSETS_BY_DOC
               else section)
        cat = read(s, doc) if s else None
        basecat = json.load(open(os.path.join(HERE, base)))
        if not cat:
            cat = basecat
        elif int(basecat.get('version', 0)) > int(cat.get('version', 0)):
            # Base nuova (cartelle/squadre aggiunte nell'app): le sezioni fisse
            # si prendono dalla base, weekend e Team of the Week restano quelli online.
            live = {x.get('id'): x for x in cat.get('sections', []) if x.get('id') in ('weekend', 'totw')}
            cat['sections'] = [live.get(x.get('id'), x) for x in basecat['sections']]
            cat['version'] = max(int(cat.get('version', 0)), int(basecat['version']))
            cat['_base_changed'] = True
        sections = cat.get('sections', [])
        old = next((x for x in sections if x.get('id') == sec['id']), None)
        changed = cat.pop('_base_changed', False)
        if json.dumps(sec, sort_keys=True) == json.dumps(old, sort_keys=True) and not changed:
            continue
        if old is None:
            cat['sections'] = [sec] + sections
        else:
            cat['sections'] = [sec if x.get('id') == sec['id'] else x for x in sections]
        if prova:
            done.append((doc, 'prova'))
            continue
        meta = read(s, meta_doc) or {}
        version = max(int(meta.get('version', 0)), int(cat.get('version', 0)),
                      int(basecat.get('version', 0))) + 1
        stamp = now.isoformat(timespec='seconds')
        cat['version'] = version
        cat['updatedAt'] = stamp
        size = len(json.dumps(cat, ensure_ascii=False).encode())
        if size > 900_000:
            sys.exit(f'catalogo troppo grande: {size} byte ({doc})')
        write(s, doc, cat)
        write(s, meta_doc, {'version': version, 'updatedAt': stamp})
        print('pubblicato', doc, 'versione', version)
        done.append((doc, version))
    return done
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                    '(KHTML, like Gecko) Chrome/131.0 Safari/537.36'}
ESPN = 'https://site.api.espn.com/apis/site/v2/sports/soccer'
LIFE_DAYS = 7

# Campionati (lega ESPN -> etichetta e cartella maglie/loghi MY11). Mai nomi
# ufficiali delle leghe: si usa il paese.
LEAGUES = {
    'eng.1': ('England', 'Europe/England', 5.0),
    'esp.1': ('Spain', 'Europe/Spain', 5.0),
    'ita.1': ('Italy', 'Europe/Italy', 5.0),
    'ger.1': ('Germany', 'Europe/Germany', 4.5),
    'fra.1': ('France', 'Europe/France', 4.0),
    'bra.1': ('Brazil', 'America/Brazil', 3.5),
    'por.1': ('Portugal', 'Europe/Portugal', 3.0),
    'tur.1': ('Turkey', 'Europe/Turkey', 3.0),
    'ned.1': ('Netherlands', 'Europe/Netherlands', 3.0),
    'bel.1': ('Belgium', 'Europe/Belgium', 2.5),
    'gre.1': ('Greece', 'Europe/Greece', 2.0),
    'den.1': ('Denmark', 'Europe/Denmark', 1.8),
    'aut.1': ('Austria', 'Europe/Austria', 1.8),
    'sui.1': ('Switzerland', 'Europe/Switzerland', 1.6),
    'sco.1': ('Scotland', 'Europe/Scotland', 2.2),
    'eng.2': ('England 2', 'Second/England 2', 2.0),
    'ita.2': ('Italy 2', 'Second/Italy 2', 1.8),
    'esp.2': ('Spain 2', 'Second/Spain 2', 1.6),
    'ger.2': ('Germany 2', 'Second/Germany 2', 1.6),
    'fra.2': ('France 2', 'Second/France 2', 1.4),
    'bra.2': ('Brazil 2', 'Second/Brazil 2', 1.4),
}
CUPS = {
    'uefa.champions': ('Europe · Cup 1', None, 7.0),
    'uefa.europa': ('Europe · Cup 2', None, 4.0),
    'uefa.europa.conf': ('Europe · Cup 3', None, 3.0),
}
# Ordine dentro il giorno: coppe europee, poi campionati per ranking UEFA.
COMP_ORDER = ['Europe · Cup 1', 'Europe · Cup 2', 'Europe · Cup 3',
              'England', 'Italy', 'Spain', 'Germany', 'France', 'Netherlands',
              'Portugal', 'Belgium', 'Turkey', 'Greece', 'Denmark', 'Austria',
              'Switzerland', 'Scotland', 'Brazil',
              'England 2', 'Italy 2', 'Spain 2', 'Germany 2', 'France 2',
              'Brazil 2']


def comp_rank(t):
    """Posizione della competizione di una formazione (99 = sconosciuta)."""
    if isinstance(t.get('compRank'), int):
        return t['compRank']
    sub = (t.get('subtitle') or {}).get('en', '')
    for i, label in enumerate(COMP_ORDER):
        if sub.endswith(' · ' + league_names(label)['en']):
            return i
    for n in (1, 2, 3):  # vecchi nomi delle coppe ("Europe · Cup 1")
        if sub.endswith(f' · Europe · Cup {n}'):
            return n - 1
    return 99


# Quante partite per giorno (lunedì=0 … domenica=6).
PLAN = {
    0: [('league', 5)],                                   # lunedì
    4: [('league', 8), ('eng.2', 1), ('ita.2', 1), ('ger.2', 1)],  # venerdì
    5: [('league', 14), ('tur.1', 1),
        ('sco.1', 1), ('gre.1', 1), ('eng.2', 2), ('ita.2', 2), ('esp.2', 1), ('ger.2', 1), ('fra.2', 1)],  # sabato: +1 turca, nuove leghe e serie B
    6: [('league', 14), ('tur.1', 1),
        ('sco.1', 1), ('gre.1', 1), ('eng.2', 2), ('ita.2', 2), ('esp.2', 1), ('ger.2', 1), ('fra.2', 1)],  # domenica: +1 turca, nuove leghe e serie B
    1: [('uefa.champions', 18)],                          # martedì: tutte
    2: [('uefa.champions', 18)],                          # mercoledì: tutte
    3: [('uefa.europa', 6), ('uefa.europa.conf', 4)],     # giovedì
}

# Club più seguiti: punteggio di "cartello" (gli altri valgono il peso della lega).
BIG = {
    'Real Madrid': 10, 'Barcelona': 10, 'Man City': 9.5, 'Liverpool': 9.5,
    'Arsenal': 9, 'Man United': 9, 'Chelsea': 8.5, 'Bayern': 9.5, 'PSG': 9,
    'Inter': 9, 'Milan': 9, 'Juventus': 9, 'Napoli': 8, 'Atletico Madrid': 8.5,
    'Dortmund': 8, 'Tottenham': 8, 'Roma': 7.5, 'Lazio': 6.5, 'Atalanta': 7,
    'Benfica': 7, 'Porto': 7, 'Sporting': 6.5, 'Newcastle': 7, 'Aston Villa': 7,
    'Leverkusen': 7, 'Leipzig': 6, 'Marseille': 6.5, 'Lyon': 6, 'Monaco': 5.5,
    'Flamengo': 7, 'Palmeiras': 6.5, 'Corinthians': 6.5, 'Sao Paulo': 6,
    'Santos': 6, 'Fiorentina': 6, 'Bologna': 5.5, 'Como': 5.5, 'Sevilla': 6,
    'Villarreal': 5.5, 'Athletic Bilbao': 6, 'Real Sociedad': 5.5, 'Betis': 5.5,
    'Ajax': 6.5, 'PSV': 6, 'Feyenoord': 6, 'Celtic': 6, 'Rangers': 5.5,
    'Club Brugge': 5.5, 'Anderlecht': 5, 'Galatasaray': 6, 'Fenerbahce': 6, 'Besiktas': 5.5, 'Trabzonspor': 5, 'Basaksehir': 4.5, 'Brighton': 5.5, 'West Ham': 5.5,
    'Stuttgart': 5.5, 'Frankfurt': 5.5, 'Lille': 5.5, 'Botafogo': 5.5,
    'Fluminense': 5.5, 'Gremio': 5.5, 'Internacional': 5.5, 'Atletico Mineiro': 5.5,
    'Cruzeiro': 5.5, 'Braga': 5,
}
# Nomi ESPN diversi dai nostri (teams.json).
ALIASES = {
    'fc vaduz': 'Vaduz', 'grasshopper': 'Grasshoppers', 'fc zürich': 'Zurich',
    'heart of midlothian': 'Hearts',
    'ofi crete': 'OFI',
    'volos nfc': 'Volos',
    'ac horsens': 'Horsens',
    'brøndby if': 'Brondby',
    'f.c. københavn': 'Copenhagen',
    'fc midtjylland': 'Midtjylland',
    'fc nordsjælland': 'Nordsjaelland',
    'lyngby boldklub': 'Lyngby',
    'odense boldklub': 'OB',
    'randers fc': 'Randers',
    'silkeborg if': 'Silkeborg',
    'sønderjyske fodbold': 'Sonderjyske',
    'viborg ff': 'Viborg',
    'austria vienna': 'Austria Wien',
    'lask linz': 'LASK',
    'rb salzburg': 'Salzburg',
    'rapid vienna': 'Rapid Wien',
    'sc rheindorf altach': 'Altach',
    'sk sturm graz': 'Sturm Graz',
    'sv josko ried': 'Ried',
    'tsv hartberg': 'Hartberg',
    'wsg swarovski tirol': 'WSG Tirol',
    'wolfsberger': 'WAC',
    'fc basel': 'Basel',
    'fc lugano': 'Lugano',
    'fc luzern': 'Luzern',
    'fc sion': 'Sion',
    'fc thun': 'Thun',
    'fc zürich': 'Zurich',
    'lausanne sports': 'Lausanne',
    'birmingham city': 'Birmingham',
    'blackburn rovers': 'Blackburn',
    'bolton wanderers': 'Bolton',
    'cardiff city': 'Cardiff',
    'charlton athletic': 'Charlton',
    'derby county': 'Derby',
    'lincoln city': 'Lincoln',
    'norwich city': 'Norwich',
    'preston north end': 'Preston',
    'queens park rangers': 'QPR',
    'stoke city': 'Stoke',
    'swansea city': 'Swansea',
    'west bromwich albion': 'West Brom',
    'west ham united': 'West Ham',
    'wolverhampton wanderers': 'Wolves',
    'hellas verona': 'Verona',
    'us avellino': 'Avellino',
    'virtus entella': 'Entella',
    'almería': 'Almeria',
    'cd sabadell': 'Sabadell',
    'castellón': 'Castellon',
    'cádiz': 'Cadiz',
    'córdoba': 'Cordoba',
    'fc andorra': 'Andorra',
    'leganés': 'Leganes',
    'rc celta fortuna': 'Celta Fortuna',
    'real oviedo': 'Oviedo',
    'real sociedad ii': 'Real Sociedad B',
    'real valladolid': 'Valladolid',
    'sporting gijón': 'Sporting Gijon',
    '1. fc heidenheim 1846': 'Heidenheim',
    '1. fc magdeburg': 'Magdeburg',
    '1. fc nürnberg': 'Nurnberg',
    'arminia bielefeld': 'Bielefeld',
    'dynamo dresden': 'Dresden',
    'energie cottbus': 'Cottbus',
    'hannover 96': 'Hannover',
    'hertha berlin': 'Hertha',
    'karlsruher sc': 'Karlsruhe',
    'sv darmstadt 98': 'Darmstadt',
    'spvgg greuther fürth': 'Furth',
    'tsv eintracht braunschweig': 'Braunschweig',
    'vfl bochum': 'Bochum',
    'vfl osnabruck': 'Osnabruck',
    'vfl wolfsburg': 'Wolfsburg',
    'as nancy lorraine': 'Nancy',
    'clermont foot': 'Clermont',
    'dijon fco': 'Dijon',
    'red star fc 93': 'Red Star',
    'rodez aveyron': 'Rodez',
    'saint-étienne': 'Saint-Etienne',
    'stade laval': 'Laval',
    'stade de reims': 'Reims',
    'américa mineiro': 'America-MG',
    'athletic': 'Athletic-MG',
    'atlético goianiense': 'Atletico-GO',
    'avaí': 'Avai',
    'ceará': 'Ceara',
    'criciúma': 'Criciuma',
    'cuiabá': 'Cuiaba',
    'fortaleza': 'Fortaleza EC',
    'goiás': 'Goias',
    'náutico': 'Nautico',
    'operário pr': 'Operario-PR',
    'sport': 'Sport Recife',
    'são bernardo': 'Sao Bernardo',
    'az alkmaar': 'AZ', 'nec nijmegen': 'NEC', 'kaa gent': 'Gent', 'racing genk': 'Genk',
    'royal charleroi sc': 'Charleroi', 'standard liege': 'Standard',
    'union st.-gilloise': 'Union SG', 'waasland-beveren': 'Beveren',
    'bsc young boys': 'Young Boys', 'legia warsaw': 'Legia', 'ludogorets razgrad': 'Ludogorets',
    'apoel nicosia': 'APOEL', 'bodo/glimt': 'Bodo Glimt', 'fk bodo/glimt': 'Bodo Glimt',
    'slavia prague': 'Slavia Praha', 'sparta prague': 'Sparta Praha', 'aek athens': 'AEK Athens',
    'manchester city': 'Man City', 'manchester united': 'Man United',
    'bayern munich': 'Bayern', 'paris saint-germain': 'PSG',
    'internazionale': 'Inter', 'ac milan': 'Milan', 'as roma': 'Roma',
    'caykur rizespor': 'Rizespor', 'erzurum bb': 'Erzurumspor', 'gaziantep fk': 'Gaziantep',
    'istanbul basaksehir': 'Basaksehir', 'amed sfk': 'Amedspor', 'corum fk': 'Corum',
    'river plate': 'River', 'boca juniors': 'Boca', 'guadalajara': 'Chivas',
    'independiente medellin': 'Medellin', 'atletico nacional': 'Nacional',
    'athletico paranaense': 'Athletico-PR',
    'atletico madrid': 'Atletico Madrid', 'atletico de madrid': 'Atletico Madrid',
    'borussia dortmund': 'Dortmund', 'bayer leverkusen': 'Leverkusen',
    'rb leipzig': 'Leipzig', 'borussia monchengladbach': 'Gladbach',
    'eintracht frankfurt': 'Frankfurt', 'tottenham hotspur': 'Tottenham',
    'newcastle united': 'Newcastle', 'west ham united': 'West Ham',
    'wolverhampton wanderers': 'Wolves', 'brighton & hove albion': 'Brighton',
    'sporting cp': 'Sporting', 'fc porto': 'Porto', 'sl benfica': 'Benfica',
    'olympique de marseille': 'Marseille', 'olympique lyonnais': 'Lyon',
    'as monaco': 'Monaco', 'real betis': 'Betis', 'athletic club': 'Athletic Bilbao',
    'celta vigo': 'Celta Vigo', 'red star belgrade': 'Red Star',
    'red bull salzburg': 'Salzburg', 'fc copenhagen': 'Copenhagen',
    'shakhtar donetsk': 'Shakhtar', 'atletico-mg': 'Atletico Mineiro',
    'athletico-pr': 'Athletico-PR', 'red bull bragantino': 'Bragantino',
    'sao paulo': 'Sao Paulo', 'vasco da gama': 'Vasco',
    'coventry city': 'Coventry', 'hull city': 'Hull', 'ipswich town': 'Ipswich',
    'leeds united': 'Leeds', 'deportivo': 'Deportivo La Coruna',
    'deportivo la coruna': 'Deportivo La Coruna', 'sc paderborn 07': 'Paderborn',
    'stade rennais': 'Rennes',
    'feyenoord rotterdam': 'Feyenoord', 'psv eindhoven': 'PSV',
    'ajax amsterdam': 'Ajax', 'f.c. kobenhavn': 'Copenhagen',
    'f.c. kbenhavn': 'Copenhagen',
}
# Sigle a 3 lettere (REGOLE_MY11.md); per le altre squadre la sigla ESPN.
CODES = {
    'Milan': 'MIL', 'Inter': 'INT', 'Juventus': 'JUV', 'Napoli': 'NAP',
    'Roma': 'ROM', 'Lazio': 'LAZ', 'Atalanta': 'ATA', 'Fiorentina': 'FIO',
    'Bologna': 'BOL', 'Torino': 'TOR', 'Genoa': 'GEN', 'Cagliari': 'CAG',
    'Como': 'COM', 'Lecce': 'LEC', 'Udinese': 'UDI', 'Parma': 'PAR',
    'Sassuolo': 'SAS', 'Monza': 'MON', 'Venezia': 'VEN', 'Frosinone': 'FRO',
    # Sigle ESPN poco chiare o doppie.
    'Bayern': 'BAY', 'Dortmund': 'BVB', 'Leverkusen': 'LEV', 'Sporting': 'SCP',
    'Benfica': 'BEN', 'Porto': 'POR', 'Man City': 'MCI', 'Man United': 'MUN',
    'Atletico Madrid': 'ATM', 'Real Madrid': 'RMA', 'Barcelona': 'BAR',
}
# Per nome ESPN, se la squadra non è in teams.json.
ESPN_CODES = {'SC Paderborn 07': 'PAD'}


def code(espn_team, folder):
    t = our_team(espn_team['displayName'], folder)
    if t and t['name'] in CODES:
        return CODES[t['name']]
    if espn_team['displayName'] in ESPN_CODES:
        return ESPN_CODES[espn_team['displayName']]
    ab = plain(espn_team.get('abbreviation') or espn_team['displayName']).upper()
    return ab[:4]


# Ruoli ESPN -> profondità (porta -> attacco) e lato (sinistra -> destra).
DEPTH = {
    'G': 0, 'GK': 0, 'SW': 0.8,
    'CD': 1, 'CD-L': 1, 'CD-R': 1, 'CB': 1, 'LB': 1, 'RB': 1,
    'LWB': 1.6, 'RWB': 1.6, 'WB': 1.6,
    'DM': 2, 'DM-L': 2, 'DM-R': 2, 'CDM': 2,
    'CM': 2.5, 'CM-L': 2.5, 'CM-R': 2.5, 'LM': 2.6, 'RM': 2.6, 'M': 2.5,
    'AM': 3, 'AM-L': 3, 'AM-R': 3, 'CAM': 3,
    'LW': 3.4, 'RW': 3.4, 'LF': 3.6, 'RF': 3.6,
    'F': 4, 'CF': 4, 'CF-L': 4, 'CF-R': 4, 'ST': 4, 'FW': 4,
}


def side_of(ab):
    ab = ab.upper()
    if ab in ('LB', 'LWB', 'LM', 'LW', 'LF'):
        return -2
    if ab in ('RB', 'RWB', 'RM', 'RW', 'RF'):
        return 2
    if ab.endswith('-L'):
        return -1
    if ab.endswith('-R'):
        return 1
    return 0


def get_json(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read().decode('utf-8'))


def get_text(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read().decode('utf-8', 'replace')


def plain(s):
    s = html.unescape(s or '')
    s = unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode()
    return re.sub(r'\s+', ' ', s).strip()


def key(s):
    return re.sub(r'[^a-z0-9]', '', plain(s).lower())


MODS = json.load(open(os.path.join(HERE, 'modules.json')))
TEAMS = json.load(open(os.path.join(HERE, 'teams.json')))


def our_team(espn_name, folder=None):
    """Squadra MY11 (per logo e maglia) dal nome ESPN, o None."""
    n = ALIASES.get(plain(espn_name).lower(), espn_name)
    pool = [t for t in TEAMS if folder is None or t['folder'] == folder] or TEAMS
    for t in pool:
        if key(t['name']) == key(n):
            return t
    names = {key(t['name']): t for t in pool}
    m = difflib.get_close_matches(key(n), list(names), n=1, cutoff=0.82)
    if m:
        return names[m[0]]
    if folder is not None:
        return our_team(espn_name, None)
    return None


# Una squadra è "di cartello" da questo punteggio BIG in su.
IMPORTANT = 7.0


def folder_of(game):
    return (LEAGUES.get(game['league']) or CUPS.get(game['league']))[1]


def sides_to_publish(game, folder, home_goals, away_goals):
    """Solo la formazione della squadra di cartello; entrambe solo se sono
    tutte e due importanti. Se nessuna è nella lista BIG: chi ha vinto
    (pareggio: in casa)."""
    def big(name):
        t = our_team(name, folder)
        return BIG.get(t['name'], 0) if t else 0
    hb, ab = big(game['home']), big(game['away'])
    if hb >= IMPORTANT and ab >= IMPORTANT:
        return {'home', 'away'}
    if hb != ab:
        return {'home'} if hb > ab else {'away'}
    return {'away'} if away_goals > home_goals else {'home'}


def prestige(espn_name, folder, weight):
    t = our_team(espn_name, folder)
    if t and t['name'] in BIG:
        return BIG[t['name']]
    return weight


# ------------------------------------------------------------ scelta partite
def scoreboard(league, day):
    d = get_json(f'{ESPN}/{league}/scoreboard?dates={day:%Y%m%d}')
    out = []
    for ev in d.get('events', []):
        comp = ev['competitions'][0]
        when = dt.datetime.fromisoformat(comp['date'].replace('Z', '+00:00'))
        if when.astimezone(ROME).date() != day:
            continue
        teams = {c['homeAway']: c for c in comp['competitors']}
        out.append({
            'league': league,
            'id': ev['id'],
            'kickoff': when,
            'home': teams['home']['team']['displayName'],
            'away': teams['away']['team']['displayName'],
            'final': comp['status']['type'].get('completed', False),
        })
    return out


def pick(day):
    """Partite di cartello del giorno [day] secondo PLAN."""
    chosen = []
    for what, n in PLAN.get(day.weekday(), []):
        leagues = list(LEAGUES) if what == 'league' else [what]
        cands = []
        for lg in leagues:
            label, folder, weight = (LEAGUES.get(lg) or CUPS.get(lg))
            try:
                games = scoreboard(lg, day)
            except Exception as e:  # una lega che non risponde non blocca le altre
                print('scoreboard', lg, e)
                continue
            for g in games:
                a = prestige(g['home'], folder, weight)
                b = prestige(g['away'], folder, weight)
                g['score'] = a + b + min(a, b)
                cands.append(g)
        cands.sort(key=lambda g: -g['score'])
        chosen += cands[:n]
    return chosen


# ------------------------------------------------------------ voti
def _role(abbr):
    d = DEPTH.get((abbr or '').upper(), 2.5)
    return 'gk' if d < 0.5 else 'def' if d < 1.8 else 'mid' if d < 3.3 else 'fw'


def _stats(p):
    return {x['name']: int(x.get('value') or 0) for x in p.get('stats', [])}


# Contesto della partita in corso (impostato da lineups()): statistiche
# FotMob (solo numeri, mai il loro voto), attese dalle quote ESPN, squadra.
VCTX = {'fm': {}, 'summary': {}, 'team_id': None}


def voto_my11(p, team_goals, opp_goals, pens_saved=0):
    """Voto MY11 v2: vedi voto_my11.py (risultato rispetto alle attese +
    contributo individuale dalle statistiche). Uguale per tutte le leghe."""
    import voto_my11 as VM
    st = _stats(p)
    rl = _role((p.get('position') or {}).get('abbreviation'))
    fm = VM.find(VCTX['fm'], p['athlete'].get('displayName', '')) if VCTX['fm'] else None
    if fm and fm.get('_gk'):
        rl = 'gk'
    mins = (VCTX.get('mins') or {}).get(p['athlete']['id'])
    exp = VM.expected_diff(VCTX['summary'], VCTX['team_id']) if VCTX['summary'] else 0.0
    return VM.voto(st, rl, team_goals, opp_goals, exp, fm, mins, pens_saved)


def _pens_saved(summary):
    out = {}
    for ev in summary.get('keyEvents', []):
        text = (ev.get('type', {}).get('text') or '').lower()
        if 'penalty' in text and 'saved' in text:
            t = (ev.get('team') or {}).get('id')
            if t:
                out[t] = out.get(t, 0) + 1
    return out


# ------------------------------------------------------------ formazioni
def surname(athlete):
    """Cognome in maiuscolo (chi ha un nome solo, es. Pedri: quello)."""
    return plain(athlete.get('lastName') or athlete.get('displayName', '')).upper()


def label(athlete, dup):
    last = surname(athlete)
    if dup:
        first = plain(athlete.get('firstName') or athlete.get('displayName', ''))[:1].upper()
        if first and not last.startswith(first + '.'):
            return f'{first}.{last}'
    return last


def events_of(stats, gk):
    s = {x['name']: int(x.get('value') or 0) for x in stats}
    ev = {}
    if s.get('totalGoals'):
        ev['goal'] = s['totalGoals']
    if s.get('goalAssists'):
        ev['assist'] = s['goalAssists']
    if s.get('ownGoals'):
        ev['ownGoal'] = s['ownGoals']
    if gk and s.get('goalsConceded'):
        ev['concededGoal'] = s['goalsConceded']
    if s.get('redCards') and s.get('yellowCards'):
        ev['doubleYellow'] = 1
    elif s.get('redCards'):
        ev['redCard'] = 1
    elif s.get('yellowCards'):
        ev['yellowCard'] = 1
    return ev


def fit_module(rows):
    name = '-'.join(str(len(r)) for r in rows[1:])
    if name in MODS:
        return name, rows
    best = None
    for i in range(1, len(rows) - 1):
        a, b = rows[i], rows[i + 1]
        small, big = (b, a) if len(b) <= len(a) else (a, b)
        merged = list(big)
        for p in small:
            merged.insert((len(merged) + 1) // 2, p)
        cand = rows[:i] + [merged] + rows[i + 2:]
        cname = '-'.join(str(len(r)) for r in cand[1:])
        if cname in MODS and (best is None or min(len(a), len(b)) < best[0]):
            best = (min(len(a), len(b)), cname, cand)
    if best:
        return best[1], best[2]
    return None, rows


def lineups(game):
    s = get_json(f"{ESPN}/{game['league']}/summary?event={game['id']}")
    comp = s['header']['competitions'][0]
    teams = {c['homeAway']: c for c in comp['competitors']}
    hs, as_ = teams['home'].get('score', '0'), teams['away'].get('score', '0')
    league_folder = (LEAGUES.get(game['league']) or CUPS.get(game['league']))[1]
    hc = code(teams['home']['team'], league_folder)
    ac = code(teams['away']['team'], league_folder)
    subs = {}
    for e in s.get('keyEvents', []):
        if e.get('type', {}).get('type') == 'substitution':
            p = e.get('participants') or []
            if len(p) >= 2:
                # primo cambio sullo slot (la riserva è una sola)
                subs.setdefault(p[1]['athlete']['id'], p[0]['athlete']['id'])
    league_label, folder, _ = (LEAGUES.get(game['league']) or CUPS.get(game['league']))
    saved = _pens_saved(s)
    import voto_my11 as VM
    VCTX['summary'] = s
    VCTX['mins'] = VM.minutes_from_espn(s)
    VCTX['fm'] = VM.fotmob_players(get_text, game['league'], game['home'], game['away'], game['kickoff'].astimezone(dt.timezone.utc).strftime('%Y-%m-%d'))
    out = []
    wanted = sides_to_publish(game, folder_of(game), int(hs or 0), int(as_ or 0))
    for roster in s.get('rosters', []):
        side = roster['homeAway']
        if side not in wanted:
            continue
        team_name = roster['team']['displayName']
        mine = int((hs if side == 'home' else as_) or 0)
        theirs = int((as_ if side == 'home' else hs) or 0)
        opp_id = teams['away' if side == 'home' else 'home']['team']['id']
        pens = saved.get(opp_id, 0)
        VCTX['team_id'] = roster['team']['id']
        players = roster.get('roster') or []
        starters = [p for p in players if p.get('starter')]
        if len(starters) != 11:
            continue
        by_id = {p['athlete']['id']: p for p in players}
        lasts = [surname(p['athlete']) for p in players]
        digits = [int(c) for c in re.findall(r'\d', roster.get('formation') or '')]
        ordered = sorted(
            starters,
            key=lambda p: (DEPTH.get(p.get('position', {}).get('abbreviation', ''), 2.5),
                           side_of(p.get('position', {}).get('abbreviation', ''))))
        gk = [ordered[0]]
        rest = ordered[1:]
        if sum(digits) != 10:
            digits = [4, 3, 3]
        rows, k = [gk], 0
        for d in digits:
            row = rest[k:k + d]
            row.sort(key=lambda p: side_of(p.get('position', {}).get('abbreviation', '')))
            rows.append(row)
            k += d
        module, rows = fit_module(rows)
        if module is None:
            continue
        team = our_team(team_name, folder)
        if team is None and game['league'] in LEAGUES:
            # Tutte le squadre dei campionati scelti hanno maglia e logo:
            # se succede, manca un alias in ALIASES.
            print(f'ATTENZIONE: squadra non riconosciuta "{team_name}" ({game["league"]})')
        entry_players = []
        for ids, row in zip(MODS[module], rows):
            for sid, p in zip(ids, row):
                a = p['athlete']
                is_gk = sid == 'gk'
                item = {
                    'id': sid,
                    'starter': label(a, lasts.count(surname(a)) > 1),
                    'reserve': None,
                }
                item['rating'] = voto_my11(p, mine, theirs, pens if is_gk else 0)
                ev = events_of(p.get('stats', []), is_gk)
                if ev:
                    item['events'] = ev
                sub_id = subs.get(a['id'])
                if sub_id and sub_id in by_id:
                    sp = by_id[sub_id]
                    sa = sp['athlete']
                    item['reserve'] = label(sa, lasts.count(surname(sa)) > 1)
                    item['reserveRating'] = voto_my11(sp, mine, theirs, pens if is_gk else 0)
                    sev = events_of(sp.get('stats', []), is_gk)
                    if sev:
                        item['reserveEvents'] = sev
                entry_players.append(item)
        home_t = our_team(game['home'], folder)
        away_t = our_team(game['away'], folder)

        def logo(t):
            return f"Loghi/{t['folder']}/{t['file']}.webp" if t else ''

        expires = game['kickoff'] + dt.timedelta(days=LIFE_DAYS)
        out.append({
            'id': f"wk_{game['id']}_{side}",
            'name': f"{team['name'] if team else team_name} ({hc} {hs}-{as_} {ac})",
            'title': f'{hc} {hs} - {as_} {ac}',
            'subtitle': {lang: f"{team['name'] if team else team_name} · {name}"
                         for lang, name in league_names(league_label).items()},
            'titleMode': 'score',
            'module': module,
            'logo': logo(home_t),
            # '-' = nessun logo a destra (non ripetere quello di casa).
            'logoRight': logo(away_t) or '-',
            # Squadra non nostra: maglia Standard del suo colore.
            'jersey': (f"Maglie/{team['folder']}/{team['file']}.webp" if team
                       else standard_kit(roster['team'].get('color'))),
            'isNew': True,
            'subsOnly': True,
            'expiresAt': expires.astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            'kickoff': game['kickoff'].isoformat(),
            'compRank': (COMP_ORDER.index(league_label)
                         if league_label in COMP_ORDER else 99),
            'players': entry_players,
        })
    return out


# ------------------------------------------------------------ DB online
def a_valore(v):
    if v is None:
        return {'nullValue': None}
    if isinstance(v, bool):
        return {'booleanValue': v}
    if isinstance(v, int):
        return {'integerValue': str(v)}
    if isinstance(v, float):
        return {'doubleValue': v}
    if isinstance(v, str):
        return {'stringValue': v}
    if isinstance(v, list):
        return {'arrayValue': {'values': [a_valore(x) for x in v]}}
    if isinstance(v, dict):
        return {'mapValue': {'fields': {k: a_valore(x) for k, x in v.items()}}}
    raise TypeError(type(v))


def da_valore(v):
    k, x = next(iter(v.items()))
    if k == 'mapValue':
        return {a: da_valore(b) for a, b in x.get('fields', {}).items()}
    if k == 'arrayValue':
        return [da_valore(i) for i in x.get('values', [])]
    if k == 'integerValue':
        return int(x)
    if k == 'nullValue':
        return None
    return x


def session():
    from google.oauth2 import service_account
    from google.auth.transport.requests import AuthorizedSession
    info = json.loads(os.environ['FIREBASE_SA_KEY'])
    cred = service_account.Credentials.from_service_account_info(
        info, scopes=['https://www.googleapis.com/auth/datastore'])
    return AuthorizedSession(cred)


def read(s, path):
    r = s.get(f'{BASE}/{path}')
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return {k: da_valore(v) for k, v in r.json().get('fields', {}).items()}


def write(s, path, data):
    r = s.patch(f'{BASE}/{path}', json={'fields': {k: a_valore(v) for k, v in data.items()}})
    if not r.ok:
        sys.exit(f'Errore scrivendo {path}: {r.status_code} {r.text[:300]}')


LANGS = ('it', 'en', 'fr', 'es', 'pt', 'de')


def e(text):
    return {lang: text for lang in LANGS}


# Nomi mostrati delle leghe, uguali a quelli dell'app (folder_names.json).
FOLDER_NAMES = json.load(open(os.path.join(HERE, 'folder_names.json')))
CUP_NAMES = {
    1: ('Coppa Europea 1', 'European Cup 1', 'Coupe européenne 1',
        'Copa Europea 1', 'Taça Europeia 1', 'Europapokal 1'),
    2: ('Coppa Europea 2', 'European Cup 2', 'Coupe européenne 2',
        'Copa Europea 2', 'Taça Europeia 2', 'Europapokal 2'),
    3: ('Coppa Europea 3', 'European Cup 3', 'Coupe européenne 3',
        'Copa Europea 3', 'Taça Europeia 3', 'Europapokal 3'),
}
DAYS = {
    'it': ('Lun', 'Mar', 'Mer', 'Gio', 'Ven', 'Sab', 'Dom'),
    'en': ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'),
    'fr': ('Lun', 'Mar', 'Mer', 'Jeu', 'Ven', 'Sam', 'Dim'),
    'es': ('Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom'),
    'pt': ('Seg', 'Ter', 'Qua', 'Qui', 'Sex', 'Sáb', 'Dom'),
    'de': ('Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'),
}
MONTHS = {
    'it': ('gen', 'feb', 'mar', 'apr', 'mag', 'giu', 'lug', 'ago', 'set', 'ott', 'nov', 'dic'),
    'en': ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'),
    'fr': ('janv.', 'févr.', 'mars', 'avr.', 'mai', 'juin', 'juil.', 'août', 'sept.', 'oct.', 'nov.', 'déc.'),
    'es': ('ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sept', 'oct', 'nov', 'dic'),
    'pt': ('jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez'),
    'de': ('Jan.', 'Feb.', 'März', 'Apr.', 'Mai', 'Juni', 'Juli', 'Aug.', 'Sept.', 'Okt.', 'Nov.', 'Dez.'),
}
WEEK_TITLE = ('Lineups della settimana', 'Lineups of the week', 'Compos de la semaine',
              'Alineaciones de la semana', 'Escalações da semana', 'Aufstellungen der Woche')


# Maglie "Standard" dell'app (colore principale) per le squadre che non
# abbiamo: si prende quella col colore più vicino a quello ESPN della squadra.
STANDARD_KITS = {
    1: (230, 110, 0), 2: (235, 225, 0), 3: (0, 200, 40), 4: (10, 50, 230),
    5: (225, 0, 0), 6: (150, 10, 40), 7: (230, 50, 10), 8: (10, 15, 70),
    9: (0, 160, 160), 10: (235, 110, 140), 11: (200, 140, 20), 12: (40, 40, 40),
    13: (240, 240, 240), 14: (130, 20, 230), 15: (0, 195, 235), 16: (230, 0, 170),
}


def standard_kit(hex_color):
    """'Maglie/Standard/Standard (N).png' col colore più vicino (sennò bianca)."""
    try:
        c = tuple(int(hex_color.strip('#')[i:i + 2], 16) for i in (0, 2, 4))
    except (ValueError, AttributeError, TypeError):
        return 'Maglie/Standard/Standard (13).png'
    n = min(STANDARD_KITS, key=lambda k: sum((a - b) ** 2 for a, b in zip(c, STANDARD_KITS[k])))
    return f'Maglie/Standard/Standard ({n}).png'


def league_names(label):
    """Nome della lega/coppa in 6 lingue (label = chiave di LEAGUES/CUPS)."""
    if label in FOLDER_NAMES:
        return dict(zip(LANGS, FOLDER_NAMES[label]))
    if label.startswith('Europe · Cup '):
        return dict(zip(LANGS, CUP_NAMES[int(label[-1])]))
    return e(label)


def day_title(d):
    out = {}
    for lang in LANGS:
        wd, mo = DAYS[lang][d.weekday()], MONTHS[lang][d.month - 1]
        out[lang] = f'{wd} {d.day} {mo}' if lang != 'de' else f'{wd} {d.day}. {mo}'
    return out


def weekend_section(all_teams, now):
    """Sezione 'weekend': una cartella per giorno, la più recente prima."""
    alive = [t for t in all_teams
             if dt.datetime.fromisoformat(t['expiresAt'].replace('Z', '+00:00')) > now]
    days = {}
    for t in alive:
        d = dt.datetime.fromisoformat(t['kickoff']).astimezone(ROME).date()
        days.setdefault(d, []).append(t)
    # Competizione di ogni formazione: posizione (ordine) e titolino per
    # lingua (dalla build 65 l'app lo mostra sopra ogni gruppo del giorno).
    for t in alive:
        r = comp_rank(t)
        t['compRank'] = r
        if r < len(COMP_ORDER):
            t['compTitle'] = league_names(COMP_ORDER[r])
        else:
            t.pop('compTitle', None)
    folders = []
    for d in sorted(days, reverse=True):
        # Prima le coppe europee, poi i campionati per ranking; dentro ogni
        # competizione le squadre più seguite in alto.
        teams = sorted(days[d], key=lambda t: (
            comp_rank(t),
            -BIG.get(t['name'].split(' (')[0], 0),
            t['kickoff'], t['id']))
        folders.append({
            'id': f'week_{d:%Y%m%d}',
            'title': day_title(d),
            'teams': teams,
        })
    return {'id': 'weekend', 'title': dict(zip(LANGS, WEEK_TITLE)), 'folders': folders}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--prova', action='store_true')
    ap.add_argument('--giorno', help='AAAA-MM-GG: solo questo giorno')
    a = ap.parse_args()
    now = dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(ROME).date()
    days = [dt.date.fromisoformat(a.giorno)] if a.giorno else [today - dt.timedelta(days=1), today]

    fresh = []
    for day in days:
        for g in pick(day):
            if not g['final']:
                print('non finita:', g['home'], '-', g['away'])
                continue
            try:
                got = lineups(g)
            except Exception as ex:
                print('errore partita', g['home'], g['away'], ex)
                continue
            print(f"{day} {g['league']}: {g['home']} - {g['away']} -> {len(got)} formazioni")
            fresh += got

    s = None if a.prova else session()
    # le formazioni già pubblicate si leggono da v4 (completo: v3 non ha le turche)
    cat = None
    if s:  # il più completo che c'è: v5, poi v4, poi v3
        for doc, _, _ in reversed(TARGETS):
            cat = read(s, doc)
            if cat:
                break
    if not cat:
        cat = json.load(open(os.path.join(HERE, 'db_base.json')))
    sections = cat.get('sections', [])
    old = next((x for x in sections if x.get('id') == 'weekend'), None)
    old_teams = [t for f in (old or {}).get('folders', []) for t in f.get('teams', [])
                 if t.get('expiresAt') and t.get('kickoff')]
    by_id = {t['id']: t for t in old_teams}
    for t in fresh:
        by_id[t['id']] = t
    new_section = weekend_section(list(by_id.values()), now)
    changed = json.dumps(new_section, sort_keys=True) != json.dumps(old, sort_keys=True)
    rest = [x for x in sections if x.get('id') != 'weekend']
    cat['sections'] = [new_section] + rest

    if a.prova:
        json.dump(cat, open(os.path.join(HERE, 'anteprima.json'), 'w'), indent=1, ensure_ascii=False)
        n = sum(len(f['teams']) for f in new_section['folders'])
        print(f'prova: {n} formazioni della settimana, cambiato={changed} -> anteprima.json')
        return
    if not publish_section(s, new_section, now):
        print('niente di nuovo')


if __name__ == '__main__':
    main()
