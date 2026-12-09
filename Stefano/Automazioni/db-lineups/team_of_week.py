#!/usr/bin/env python3
"""TEAM OF THE WEEK MY11: il 4-3-3 dei migliori della settimana.

Si pubblica il lunedì alle 9:00 (ora di Roma) e copre la settimana prima,
da lunedì a domenica. Solo 5 campionati: Inghilterra, Spagna, Italia,
Germania, Francia, e si cerca di avere almeno un giocatore da ognuno.

Voto: "voto MY11" v2 per tutti (voto_my11.py): statistiche della partita + risultato rispetto alle attese (gol,
assist, parate, porta inviolata, risultato, cartellini). Vedi voto_my11().
Stessa scala in ogni lega.

Eventi sullo slot: solo voto, gol, assist e rigori parati.

Uso:
  python3 team_of_week.py --prova                  # settimana scorsa, anteprima_totw.json
  python3 team_of_week.py --settimana 2026-11-23   # settimana che inizia quel lunedì
  python3 team_of_week.py                          # pubblica (solo lunedì alle 9 Roma)
"""
import argparse
import datetime as dt
import json
import os
import sys

import weekly_lineups as W

HERE = os.path.dirname(os.path.abspath(__file__))
LEAGUES = ['eng.1', 'esp.1', 'ita.1', 'ger.1', 'fra.1']
SECTION_ID = 'totw'
NAME = 'TEAM OF THE WEEK MY11'
MODULE = '4-3-3'
# Quanti per ruolo nel 4-3-3.
NEED = {'gk': 1, 'def': 4, 'mid': 3, 'fw': 3}
LIFE_DAYS = 7


def role(abbr):
    d = W.DEPTH.get((abbr or '').upper(), 2.5)
    if d < 0.5:
        return 'gk'
    if d < 1.8:
        return 'def'
    if d < 3.3:
        return 'mid'
    return 'fw'


def half(v):
    return max(3.0, min(10.0, round(v * 2) / 2))


def voto_my11(st, rl, team_goals, opp_goals, pens_saved):
    """Voto stimato dalle statistiche (scala 3-10, mezzi punti)."""
    v = 6.0
    goals = st.get('totalGoals', 0)
    v += goals * (1.5 if rl in ('gk', 'def') else 1.0)
    v += st.get('goalAssists', 0) * 0.5
    if team_goals > opp_goals:
        v += 0.25
    elif team_goals < opp_goals:
        v -= 0.25
    if rl == 'gk':
        v += min(1.0, st.get('saves', 0) * 0.15)
        v += pens_saved * 1.0
    if rl in ('gk', 'def'):
        if opp_goals == 0:
            v += 0.5 if rl == 'gk' else 0.25
        elif opp_goals >= 3:
            v -= 0.5
    v -= st.get('yellowCards', 0) * 0.25
    v -= st.get('redCards', 0) * 1.5
    v -= st.get('ownGoals', 0) * 1.0
    return half(v)


def penalties_saved(summary):
    """{id squadra che ha parato: quanti rigori} dai keyEvents ESPN."""
    out = {}
    for ev in summary.get('keyEvents', []):
        text = (ev.get('type', {}).get('text') or '').lower()
        if 'penalty' in text and 'saved' in text:
            shooter_team = (ev.get('team') or {}).get('id')
            if shooter_team:
                out[shooter_team] = out.get(shooter_team, 0) + 1
    return out


def candidates(game):
    """Titolari della partita con ruolo, voto e eventi."""
    s = W.get_json(f"{W.ESPN}/{game['league']}/summary?event={game['id']}")
    comp = s['header']['competitions'][0]
    teams = {c['homeAway']: c for c in comp['competitors']}
    score = {c['team']['id']: int(c.get('score') or 0) for c in comp['competitors']}
    folder = W.folder_of(game)
    # Voto MY11 per tutti (stessa scala in ogni lega).
    saved_against = penalties_saved(s)
    import voto_my11 as VM
    fm_all = VM.fotmob_players(W.get_text, game['league'], game['home'], game['away'], game['kickoff'].astimezone(W.dt.timezone.utc).strftime('%Y-%m-%d'))
    MINS = VM.minutes_from_espn(s)
    out = []
    for roster in s.get('rosters', []):
        tid = roster['team']['id']
        opp = next(c['team']['id'] for c in teams.values() if c['team']['id'] != tid)
        team_name = roster['team']['displayName']
        our = W.our_team(team_name, folder)
        players = roster.get('roster') or []
        lasts = [W.surname(p['athlete']) for p in players]
        for p in players:
            if not p.get('starter'):
                continue
            st = {x['name']: int(x.get('value') or 0) for x in p.get('stats', [])}
            rl = role(p.get('position', {}).get('abbreviation'))
            pens = saved_against.get(opp, 0) if rl == 'gk' else 0
            fm = VM.find(fm_all, p['athlete'].get('displayName', '')) if fm_all else None
            mins = MINS.get(p['athlete']['id'])
            voto = VM.voto(st, rl, score[tid], score[opp], VM.expected_diff(s, tid), fm, mins, pens)
            if voto is None:
                continue
            ev = {}
            if st.get('totalGoals'):
                ev['goal'] = st['totalGoals']
            if st.get('goalAssists'):
                ev['assist'] = st['goalAssists']
            if pens:
                ev['savedPenalty'] = pens
            a = p['athlete']
            out.append({
                'league': game['league'],
                'role': rl,
                'side': W.side_of(p.get('position', {}).get('abbreviation', '')),
                'name': W.label(a, lasts.count(W.surname(a)) > 1),
                'team': our['name'] if our else team_name,
                'jersey': (f"Maglie/{our['folder']}/{our['file']}.webp" if our
                           else W.standard_kit(roster['team'].get('color'))),
                'voto': voto,
                'events': ev,
                'rank': (voto, st.get('totalGoals', 0) * 2 + st.get('goalAssists', 0),
                         score[tid] - score[opp]),
            })
    return out


def choose(cands):
    """4-3-3 dei migliori, cercando almeno uno per campionato."""
    cands = sorted(cands, key=lambda c: c['rank'], reverse=True)
    left = dict(NEED)
    chosen = []
    # 1) il migliore di ogni campionato che entra in un ruolo libero.
    best_of = {}
    for c in cands:
        best_of.setdefault(c['league'], []).append(c)
    for lg in sorted(best_of, key=lambda lg: best_of[lg][0]['rank'], reverse=True):
        for c in best_of[lg]:
            if left[c['role']] > 0:
                chosen.append(c)
                left[c['role']] -= 1
                break
    # 2) il resto per voto.
    for c in cands:
        if c in chosen or left[c['role']] <= 0:
            continue
        chosen.append(c)
        left[c['role']] -= 1
    return chosen


def club_label(name):
    n = W.plain(name).upper()
    for pre in ('AC ', 'AS ', 'FC ', 'SC ', 'SSC ', 'CF ', 'RC ', 'SL ', 'AFC ', 'OGC '):
        if n.startswith(pre):
            n = n[len(pre):]
    return n[:15].strip()


def place(chosen):
    """Ruoli → slot del 4-3-3 (da sinistra a destra)."""
    rows = W.MODS[MODULE]  # [['gk'], [lb,lcb,rcb,rb], [mid...], [att...]]
    by_role = {r: sorted([c for c in chosen if c['role'] == r], key=lambda c: c['side'])
               for r in NEED}
    out = []
    for ids, r in zip(rows, ['gk', 'def', 'mid', 'fw']):
        for sid, c in zip(ids, by_role[r]):
            # Nella riserva la squadra del giocatore (nome MY11, non ufficiale:
            # MILAN, non AC MILAN).
            item = {'id': sid, 'starter': c['name'], 'reserve': club_label(c['team']),
                    'rating': c['voto'], 'jersey': c['jersey']}
            if c['events']:
                item['events'] = c['events']
            out.append(item)
    return out


def week_title(monday):
    sunday = monday + dt.timedelta(days=6)
    out = {}
    for lang in W.LANGS:
        m1, m2 = W.MONTHS[lang][monday.month - 1], W.MONTHS[lang][sunday.month - 1]
        dot = '.' if lang == 'de' else ''
        if m1 == m2:
            out[lang] = f'{monday.day}{dot}–{sunday.day}{dot} {m2}'
        else:
            out[lang] = f'{monday.day}{dot} {m1} – {sunday.day}{dot} {m2}'
    return out


def last_round(games):
    """Solo l'ULTIMA giornata giocata del campionato (regola di Stefano).

    Si parte dal giorno dell'ultima partita finita e si torna indietro finché
    i giorni con partite sono consecutivi (ven-sab-dom-lun). Un turno
    infrasettimanale prima (es. mar-gio) resta fuori, così non si mischiano
    giornate diverse."""
    days = sorted({g['kickoff'].astimezone(W.ROME).date() for g in games}, reverse=True)
    if not days:
        return []
    keep = [days[0]]
    for d in days[1:]:
        if (keep[-1] - d).days <= 1:
            keep.append(d)
        else:
            break
    return [g for g in games if g['kickoff'].astimezone(W.ROME).date() in keep]


def build(monday, now):
    cands = []
    for lg in LEAGUES:
        finals = []
        for i in range(7):
            day = monday + dt.timedelta(days=i)
            try:
                games = W.scoreboard(lg, day)
            except Exception as ex:
                print('scoreboard', lg, day, ex)
                continue
            finals += [g for g in games if g['final']]
        chosen_games = last_round(finals)
        giorni = sorted({g['kickoff'].astimezone(W.ROME).strftime('%a %d/%m') for g in chosen_games})
        print(f'{lg}: {len(chosen_games)} partite dell\'ultima giornata ({", ".join(giorni)}),'
              f' escluse {len(finals) - len(chosen_games)}')
        for g in chosen_games:
            try:
                got = candidates(g)
            except Exception as ex:
                print('errore partita', g['home'], g['away'], ex)
                continue
            cands += got
    print(f'{len(cands)} titolari letti')
    chosen = choose(cands)
    for c in chosen:
        print(f"  {c['role']:3} {c['name']:18} {c['team']:16} {c['league']} voto {c['voto']}"
              f" {c['events']}")
    if sum(1 for c in chosen) != 11:
        sys.exit('meno di 11 giocatori: niente TEAM OF THE WEEK')
    publish_at = dt.datetime.combine(monday + dt.timedelta(days=7), dt.time(9), W.ROME)
    expires = publish_at + dt.timedelta(days=LIFE_DAYS)
    title = week_title(monday)
    team = {
        'id': f'totw_{monday:%Y%m%d}',
        'name': f"{NAME} ({title['en']})",
        'title': NAME,
        'subtitle': title,
        'module': MODULE,
        # Logo MY11 ai due lati (file dell'app: assets/images/Icons/my11_logo.webp).
        'logo': 'Icons/my11_logo.webp',
        'logoRight': '',
        'jersey': '',
        'isNew': True,
        'expiresAt': expires.astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'players': place(chosen),
    }
    return {'id': SECTION_ID, 'title': W.e(NAME),
            'folders': [{'id': f'totw_{monday:%Y%m%d}', 'title': title, 'teams': [team]}]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--prova', action='store_true')
    ap.add_argument('--settimana', help='AAAA-MM-GG: il lunedì della settimana')
    ap.add_argument('--forza', action='store_true', help='pubblica anche se non è lunedì 9:00')
    a = ap.parse_args()
    now = dt.datetime.now(dt.timezone.utc)
    rome = now.astimezone(W.ROME)
    if a.settimana:
        monday = dt.date.fromisoformat(a.settimana)
    else:
        monday = rome.date() - dt.timedelta(days=rome.weekday() + 7)
    if not (a.prova or a.forza or a.settimana) and not (rome.weekday() == 0 and rome.hour == 9):
        print('non è lunedì alle 9 (Roma): niente da fare')
        return
    section = build(monday, now)
    if a.prova:
        json.dump(section, open(os.path.join(HERE, 'anteprima_totw.json'), 'w'),
                  indent=1, ensure_ascii=False)
        print('prova -> anteprima_totw.json')
        return
    s = W.session()
    # stessa sezione in db_lineups_v3 (versioni vecchie) e v4 (dalla build 65)
    if W.publish_section(s, section, now):
        print('pubblicato TEAM OF THE WEEK')
    else:
        print('TEAM OF THE WEEK già aggiornato')


if __name__ == '__main__':
    main()
