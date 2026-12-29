"""Convert pinned RSI replay cases, policy transfers and paper fills into observations."""
import datetime
import json
from decimal import Decimal
from pathlib import Path

import arena
from paper_shadow import events, stamp
from trust import fingerprint
from shadow05.metrics import amount, digest, flag, fmt, name, seconds, validate


def pair_rows(db, cfg):
    system = cfg['system']
    cap = arena.integer(cfg['cap'],10000)
    cutoff = seconds(cfg['split'])
    if not cfg['begin'] < cutoff < cfg['until']:
        raise ValueError('time partition')
    for phase,a,b in [('reference',cfg['begin'],cutoff),('holdout',cutoff,cfg['until'])]:
        partition = arena.snapshot(db,cfg['model'],a,b,cfg['strategy'])
        for row in partition['rows']:
            control = Decimal(row['net']) if row['take'] else Decimal(0)
            candidate = control if row['spread']<=cap else Decimal(0)
            regime = 'wide' if row['spread']>200 else 'normal' if row['spread']>50 else 'tight'
            key = fingerprint([row['proof'],cap,cfg['baseline'],cfg['cohort']])
            yield validate(dict(kind='pair',system=system,id=key,
                decision=row['proof'],proof=row['proof'],at=(row['end']+999999)//1000000,
                model=partition['model'],strategy=cfg['strategy'],
                candidate='spread-'+str(cap),baseline=cfg['baseline'],
                cohort=cfg['cohort'],start=row['start']//1000000,
                end=(row['end']+999999)//1000000,split=cutoff,
                chosen_usd=fmt(candidate),control_usd=fmt(control),
                regime=regime,phase=phase))


def transfer_rows(report, donor_map, system, window_start, end):
    for card in report['board']:
        if not card['name'].startswith('donor-'):
            continue
        key = card['name'][6:]
        info = donor_map[key]
        imported = amount(card['validation']['delta'])
        local = imported-amount(card['versus_local'])
        selected = (report['proposal'] or {}).get('source')==card['name']
        reason = 'selected' if selected else 'screened' if not card['passed'] else 'local_preferred'
        token = fingerprint([info['pin'],system,window_start])
        yield validate(dict(kind='transfer',id=token,system=system,recipient=system,
                            donor=info['system'],packet=digest(info['pin']),at=end,
                            imported_usd=fmt(imported),local_usd=fmt(local),
                            accepted=selected,reason=reason,cutoff=info['cutoff'],
                            window_start=window_start))


def execution_rows(db, forecasts, completions, fees, system):
    """Require a prior forecast and explicit broker completion; unmatched rows are counted."""
    grouped = {}
    unknown = 0
    for identifier,fill in events(db,'fill').items():
        order = fill['order_id']
        if order not in forecasts:
            unknown += 1
            continue
        plan = forecasts[order]
        if (plan['symbol'],plan['side'])!=(fill['symbol'],fill['side']):
            raise ValueError('instrument or side mismatch')
        if identifier not in fees:
            raise ValueError('missing fee evidence')
        moment = stamp(fill['transaction_time'])
        grouped.setdefault(order,[]).append(dict(
            id=identifier,at=int(moment.timestamp()),quantity=str(fill['qty']),
            price=str(fill['price']),fee=str(fees[identifier])))
    out = []
    for order,plan in forecasts.items():
        if order not in completions:
            continue
        final = completions[order]
        fills = sorted(grouped.get(order,[]),key=lambda f:(f['at'],f['id']))
        total = sum((amount(f['quantity']) for f in fills),Decimal(0))
        if total != amount(final['filled']):
            raise ValueError('broker quantity mismatch')
        if final['status'] not in ('filled','canceled','expired','rejected'):
            raise ValueError('pending order')
        if final['status']=='filled' and total!=amount(plan['quantity']):
            raise ValueError('incomplete fill')
        out.append(validate(dict(kind='execution',id=name(order),system=system,
                   strategy=plan['strategy'],side=plan['side'],at=final['at'],
                   currency='USD',closed=True,predicted_at=plan['predicted_at'],
                   quantity=plan['quantity'],multiplier=plan['multiplier'],
                   benchmark=plan['benchmark'],forecast_usd=plan['forecast_usd'],
                   fills=fills)))
    return out,dict(unmapped=unknown,open=len(forecasts)-len(out))


def evidence(root, system, revision):
    """Aggregate operational checks. Never export decision-level data from CI."""
    def read(key):
        return json.loads((Path(root)/key).read_bytes())
    tree = read('tree.json')
    if tree['system']!=system or tree['failed'] or not flag(tree['shadow']):
        raise ValueError('manifest check')
    result = dict(system=system,rsi=revision,source=tree['source'],
                  replayed=tree['transitions'],parity_errors=tree['failed'],
                  repairs=tree['repairs'],shadow=True)
    if system=='hive':
        metrics = read('current.json')['medians']
        review = read('admission-review.json')
        if review['automatic_activation'] is not False:
            raise ValueError('activation not authorized')
        result['eligible'] = True
        for mode in ('busy','quiet'):
            baseline = metrics[mode+'_snapshot']
            optimized = metrics[mode+'_adaptive']
            for item in (baseline,optimized):
                if min(item['throughput'],item['p95_ms'])<=0:
                    raise ValueError('invalid timing')
            change = optimized['throughput']/baseline['throughput']-1
            latency = optimized['p95_ms']/baseline['p95_ms']-1
            qualified = change>=-.05 and latency<=-.10
            result[mode] = dict(throughput_change=change,p95_change=latency,
                                pass_review=qualified)
            result['eligible'] &= qualified
        if result['eligible']!=review['both_pass']:
            raise ValueError('review mismatch')
    elif system=='mff':
        summary = read('simulations.json')
        if not 0<=summary['with_bars']<=summary['signals'] or not summary['signals']:
            raise ValueError('bar coverage')
        result['historical_only'] = True
        result['coverage'] = summary['with_bars']/summary['signals']
        result['fragile'] = []
        for name_,pair in summary['paired_comparison']['pairs'].items():
            if amount(pair['delta'])>0>=amount(pair['excluding_best']):
                result['fragile'].append(name_)
    elif system=='stock':
        data = read('watch.json')
        if data!={'stocks':['QQQ','SPY']}:
            raise ValueError('watch scope')
        result['symbols'] = len(data['stocks'])
    else:
        raise ValueError('unsupported integration')
    return result
