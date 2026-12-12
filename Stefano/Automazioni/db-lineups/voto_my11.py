"""VOTO MY11 (v2, dic 2026) - voto calcolato da noi, uguale per tutte le leghe.

Niente voti di redazioni o siti (niente Fantacalcio.it, niente rating FotMob):
si usano solo FATTI della partita.
  - statistiche individuali dettagliate (passaggi, contrasti, duelli, xG...) dalla
    pagina partita FotMob: SOLO i numeri, il loro rating non si legge mai;
  - eventi e risultato da ESPN;
  - attese pre-partita dalle quote ESPN (pickcenter: spread = scarto atteso).

Logica da pagella italiana:
  1) parte da 6;
  2) contributo individuale (pericolosità, creatività, costruzione, difesa,
     duelli, portiere, errori), compresso attorno al 6;
  3) la SQUADRA conta: risultato rispetto alle attese (favorita che crolla =
     tutti giù, sfavorita che vince = tutti su); gol subiti pesano anche su
     centrocampo e attacco; in una disfatta i meriti individuali valgono metà;
  4) cartellini pesano poco (giallo -0.2), il rosso molto;
  5) chi segna non va sotto il 6 (salvo rosso/autogol/errori gravi);
  6) meno di 20' senza gol/assist/rosso = s.v. (None);
  7) mezzi punti, minimo 3 (l'app accetta da 2), massimo 9.5.
Se FotMob non risponde si usa lo stesso schema con le sole statistiche ESPN.
"""
import re, json, unicodedata

FOTMOB_LEAGUE = {
    'ita.1': (55, 'serie'), 'ita.2': (86, 'serie-b'), 'eng.1': (47, 'premier-league'), 'esp.1': (87, 'laliga'),
    'ger.1': (54, 'bundesliga'), 'fra.1': (53, 'ligue-1'), 'por.1': (61, 'liga-portugal'),
    'bra.1': (268, 'serie-a'), 'uefa.champions': (42, 'champions-league'),
    'uefa.europa': (73, 'europa-league'), 'uefa.europa.conf': (10216, 'conference-league'),
}


def norm(s):
    s = unicodedata.normalize('NFKD', s or '').encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z ]', ' ', s).split()


# ---------------------------------------------------------------- FotMob
def fotmob_players(get_text, league, home, away, date=None):
    """{nome normalizzato: statistiche} della partita, o {} se non trovata.
    date = 'YYYY-MM-DD' (UTC) della partita: serve a scegliere la partita giusta
    quando le stesse squadre si sono già incontrate (FotMob mette i nomi in ordine suo)."""
    lg = FOTMOB_LEAGUE.get(league)
    if not lg:
        return {}
    try:
        page = get_text(f'https://www.fotmob.com/leagues/{lg[0]}/overview/{lg[1]}')
        urls = set(re.findall(r'/matches/[a-z0-9\-]+/[a-z0-9]+', page))
        stop = {'fc', 'cf', 'ac', 'as', 'sc', 'real', 'club', 'de', 'vs'}
        AL = {'internazionale': 'inter', 'munich': 'munchen', 'atletico': 'atletico', 'prague': 'prague',
              'psv': 'psv', 'eindhoven': 'psv'}
        th = {AL.get(w, w) for w in norm(home)} - stop
        ta = {AL.get(w, w) for w in norm(away)} - stop
        cands = []
        for u in urls:
            slug = set(u.split('/')[2].split('-')) - stop
            sh, sa = len(th & slug), len(ta & slug)
            if sh and sa:
                cands.append((sh + sa - len(slug - th - ta) * 0.1, u))
        cands.sort(reverse=True)
        for _, best in cands[:4]:
            q = get_text('https://www.fotmob.com' + best)
            d = json.loads(re.search(r'__NEXT_DATA__[^>]*>(.*?)</script>', q, re.S).group(1))
            pp = d['props']['pageProps']
            when = ((pp.get('general') or {}).get('matchTimeUTCDate') or '')[:10]
            if date and when and when != date:
                continue
            ps = (pp.get('content') or {}).get('playerStats') or {}
            if not ps:
                continue
            out = {}
            for x in ps.values():
                st = {}
                for g in x.get('stats', []) or []:
                    for k, v in (g.get('stats') or {}).items():
                        if k == 'FotMob rating' or k in st:
                            continue          # il loro voto NON si usa
                        o = v.get('stat') or {}
                        st[k] = (o.get('value'), o.get('total'))
                st['_gk'] = x.get('isGoalkeeper', False)
                out[' '.join(norm(x.get('name', '')))] = st
            return out
        return {}
    except Exception as e:
        print('FotMob non disponibile:', e)
        return {}


def find(fm, name):
    n = norm(name)
    k = ' '.join(n)
    if k in fm:
        return fm[k]
    for kk, v in fm.items():
        ks = kk.split()
        if ks and n and ks[-1] == n[-1] and ks[0][0] == n[0][0]:
            return v
    for kk, v in fm.items():
        if set(kk.split()) == set(n) or (n and kk.replace(' ', '').endswith(n[-1])):
            return v
    return None


# ---------------------------------------------------------------- minuti
def minutes_from_espn(summary):
    """{athlete_id: minuti giocati} dai cambi ESPN (titolari 90, entrati dal minuto
    del cambio, usciti fino al minuto del cambio). FotMob non sempre li dà."""
    def minute(e):
        t = ((e.get('clock') or {}).get('displayValue') or '0').replace("'", '')
        try:
            return min(90, sum(int(x) for x in t.split('+')))
        except Exception:
            return 45
    out = {}
    for r in summary.get('rosters', []):
        for p in r.get('roster') or []:
            if p.get('starter'):
                out[p['athlete']['id']] = 90
    for e in summary.get('keyEvents', []):
        if (e.get('type') or {}).get('type') != 'substitution':
            continue
        ps = e.get('participants') or []
        if len(ps) >= 2:
            m = minute(e)
            out[ps[0]['athlete']['id']] = max(0, 90 - m)
            out[ps[1]['athlete']['id']] = m
    return out


# ---------------------------------------------------------------- attese
def expected_diff(summary, team_id):
    """Scarto gol atteso per team_id (positivo = favorita) dalle quote ESPN."""
    try:
        pc = (summary.get('pickcenter') or summary.get('odds') or [])[0]
        sp = float(pc.get('spread') or 0)          # riferito alla squadra di casa
        comp = summary['header']['competitions'][0]
        home = [c['team']['id'] for c in comp['competitors'] if c['homeAway'] == 'home'][0]
        return -sp if str(team_id) == str(home) else sp
    except Exception:
        return 0.0


# ---------------------------------------------------------------- voto
def _v(s, k):
    try:
        return float((s.get(k) or (0, 0))[0] or 0)
    except Exception:
        return 0.0


def _t(s, k):
    try:
        return float((s.get(k) or (0, 0))[1] or 0)
    except Exception:
        return 0.0


def voto(espn_stats, role, team_goals, opp_goals, exp_diff=0.0, fm=None,
         minutes=None, pens_saved=0):
    """espn_stats: {nome: valore} delle statistiche ESPN del giocatore.
    role: gk/def/mid/fw. fm: statistiche FotMob del giocatore (o None)."""
    es = espn_stats or {}
    s = fm or {}
    g = es.get('totalGoals', 0) or _v(s, 'Goals')
    a = es.get('goalAssists', 0) or _v(s, 'Assists')
    yel, red = es.get('yellowCards', 0), es.get('redCards', 0)
    og = es.get('ownGoals', 0)
    mins = minutes if minutes is not None else (_v(s, 'Minutes played') if fm and _v(s, 'Minutes played') else 90)
    if mins < 20 and not (g or a or red):
        return None
    f = min(1.0, max(mins, 30) / 90.0)

    v = 6.0
    v += g * {'gk': 2.0, 'def': 1.5, 'mid': 1.2, 'fw': 1.0}[role]
    v += a * 0.7
    if fm:
        v += 0.6 * _v(s, 'Expected goals (xG)') + 0.6 * _v(s, 'Expected assists (xA)')
        v += min(0.6, 0.12 * _v(s, 'Chances created')) + 0.15 * _v(s, 'Big chances created')
        v += min(0.4, 0.1 * _v(s, 'Successful dribbles'))
        v += min(0.3, 0.05 * _v(s, 'Shots on target'))
        v -= 0.25 * _v(s, 'Big chances missed')
        ap, at = _v(s, 'Accurate passes'), _t(s, 'Accurate passes')
        if at >= 10:
            v += (ap / at - 0.85) * (1.0 if role in ('mid', 'def') else 0.5)
        v += min(0.35, 0.04 * _v(s, 'Passes into final third'))
        v += min(0.3, 0.04 * _v(s, 'Line breaking passes'))
        dw = {'gk': 0.0, 'def': 1.0, 'mid': 0.8, 'fw': 0.5}[role]
        v += dw * (0.12 * _v(s, 'Tackles') + 0.12 * _v(s, 'Interceptions') + 0.1 * _v(s, 'Blocks')
                   + 0.04 * _v(s, 'Clearances') + 0.03 * _v(s, 'Recoveries'))
        v += 0.05 * (_v(s, 'Duels won') - _v(s, 'Duels lost'))
        v -= 0.1 * _v(s, 'Dribbled past') + 0.04 * _v(s, 'Dispossessed') + 0.04 * _v(s, 'Fouls committed')
        v -= 0.4 * _v(s, 'Errors led to shot') + 1.0 * _v(s, 'Errors led to goal')
        if role == 'gk':
            v += 0.2 * _v(s, 'Saves') + 0.6 * _v(s, 'Goals prevented')
    else:
        v += min(0.3, 0.1 * es.get('shotsOnTarget', 0))
        if role == 'gk':
            v += min(1.0, es.get('saves', 0) * 0.15)
    if role == 'gk':
        v += pens_saved * 1.0
        v += 0.5 if opp_goals == 0 else -0.35 * max(0, opp_goals - 1)
    elif role == 'def':
        v += 0.3 if opp_goals == 0 else -0.3 * max(0, opp_goals - 1)
    v -= 0.2 * (yel if not red else 0) + 1.5 * red + 1.0 * og

    ind = (v - 6.0) * (0.6 + 0.4 * f) * 0.7
    if ind > 1.0:                      # sopra il 7 si sale piano (scala italiana)
        ind = 1.0 + (ind - 1.0) * 0.5
    diff = team_goals - opp_goals
    team = (0.3 if diff > 0 else (-0.4 if diff < 0 else 0.0)) + max(-1.5, min(1.0, 0.25 * (diff - exp_diff)))
    team = min(team, 0.5)              # vincere alza, ma non regala voti a tutti
    team *= {'gk': 1.0, 'def': 1.0, 'mid': 0.9, 'fw': 0.8}[role]
    team -= {'gk': 0.0, 'def': 0.0, 'mid': 0.12, 'fw': 0.05}[role] * max(0, opp_goals - 1)
    if team <= -0.75 and ind > 0:
        ind *= 0.5
    out = 6.0 + ind + team
    if g and not red and not og:
        out = max(out, 6.0)
    return max(3.0, min(9.5, round(out * 2) / 2))
