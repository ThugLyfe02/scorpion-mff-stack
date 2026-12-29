"""Offline analysis of time-stamped paired decisions, spend, failures and fills."""
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
import math
import re

from research import holm, sign_test
from trust import fingerprint

MICRO = Decimal(1_000_000)
DAY = 86400
WEEK = DAY*7
ZERO = Decimal(0)
SYSTEMS = {'mff','stock','hive'}
KINDS = {'pair','experiment','incident','transfer','execution'}
SEGMENTS = {'tight','normal','wide'}
BASE = {'kind','id','system','at'}
FIELDS = {
    'pair': {'strategy','candidate','baseline','decision','model','cohort','regime',
             'chosen_usd','control_usd','start','end','split','phase','proof'},
    'experiment': {'program','trial','cost_usd','accepted','outcome'},
    'incident': {'service','severity','opened','recovered'},
    'transfer': {'donor','recipient','packet','accepted','local_usd','imported_usd',
                 'reason','cutoff','window_start'},
    'execution': {'strategy','side','forecast_usd','benchmark','quantity','fills',
                  'multiplier','predicted_at','closed','currency'},
}


def name(value):
    if type(value) is not str or not re.fullmatch(r'[A-Za-z0-9._-]{1,96}',value):
        raise ValueError('identifier')
    return value


def digest(value):
    if type(value) is not str or not re.fullmatch('[a-f0-9]{64}',value):
        raise ValueError('evidence digest')
    return value


def seconds(value):
    if type(value) is not int or not 0 <= value <= 10**11:
        raise ValueError('timestamp')
    return value


def flag(value):
    if type(value) is not bool:
        raise ValueError('boolean')
    return value


def amount(value, positive=False):
    if type(value) not in (str,int):
        raise ValueError('use decimal strings')
    if not re.fullmatch(r'-?(0|[1-9][0-9]{0,14})(\.[0-9]{1,12})?',str(value)):
        raise ValueError('amount precision')
    number = Decimal(value)
    if positive and number <= 0:
        raise ValueError('positive value required')
    return number


def fmt(value):
    if value is None:
        return None
    with localcontext() as ctx:
        ctx.prec = 64
        return str(Decimal(value).quantize(Decimal('0.000001'),rounding=ROUND_HALF_EVEN))


def ratio(n,d):
    return fmt(Decimal(n)/d) if d else None


def quantile(values, fraction):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0,math.ceil(len(values)*fraction)-1)]


def validate(record):
    kind = record['kind']
    if kind not in KINDS or set(record)!=BASE|FIELDS[kind]:
        raise ValueError('unexpected event fields')
    if record['system'] not in SYSTEMS:
        raise ValueError('source')
    at = seconds(record['at'])
    name(record['id'])
    if kind=='pair':
        for key in ('strategy','candidate','baseline','decision','cohort'):
            name(record[key])
        for key in ('proof','model'):
            digest(record[key])
        if record['regime'] not in SEGMENTS or record['candidate']==record['baseline']:
            raise ValueError('pair metadata')
        start,end,split = (seconds(record[k]) for k in ('start','end','split'))
        if not start < end <= at:
            raise ValueError('outcome before decision')
        if record['phase']=='reference':
            if end>=split:
                raise ValueError('reference leakage')
        elif record['phase']=='holdout':
            if start<split:
                raise ValueError('holdout leakage')
        else:
            raise ValueError('unknown fold')
        amount(record['chosen_usd'])
        amount(record['control_usd'])
    elif kind=='experiment':
        name(record['program'])
        name(record['trial'])
        if amount(record['cost_usd'])<0:
            raise ValueError('negative cost')
        if flag(record['accepted']):
            digest(record['outcome'])
        elif record['outcome'] is not None:
            raise ValueError('credit on failed trial')
    elif kind=='incident':
        name(record['service'])
        if record['severity'] not in ('degraded','outage'):
            raise ValueError('severity')
        opened = seconds(record['opened'])
        end = record['recovered']
        if opened>at or (end is not None and not opened <= seconds(end) <= at):
            raise ValueError('incident time')
    elif kind=='transfer':
        if record['donor'] not in SYSTEMS or record['recipient']!=record['system']:
            raise ValueError('unrecognized route')
        if record['donor']==record['recipient']:
            raise ValueError('loopback')
        digest(record['packet'])
        name(record['reason'])
        if not seconds(record['cutoff'])<=seconds(record['window_start'])<at:
            raise ValueError('future donor')
        if record['imported_usd'] is None:
            if flag(record['accepted']) or record['local_usd'] is not None:
                raise ValueError('unscored acceptance')
        else:
            gain = amount(record['imported_usd'])-amount(record['local_usd'])
            if flag(record['accepted']) and gain<=0:
                raise ValueError('negative transfer')
    else:
        name(record['strategy'])
        if record['side'] not in ('buy','sell') or record['currency']!='USD':
            raise ValueError('execution scope')
        if type(record['multiplier']) is not int or record['multiplier'] not in (1,100):
            raise ValueError('multiplier')
        amount(record['forecast_usd'])
        amount(record['benchmark'],True)
        qty = amount(record['quantity'],True)
        flag(record['closed'])
        forecast = seconds(record['predicted_at'])
        if forecast>at or not isinstance(record['fills'],list) or len(record['fills'])>4096:
            raise ValueError('forecast bounds')
        seen = set()
        for fill in record['fills']:
            if set(fill)!={'id','at','price','fee','quantity'}:
                raise ValueError('fill fields')
            identity = name(fill['id'])
            if identity in seen:
                raise ValueError('duplicate fill')
            seen.add(identity)
            if not forecast <= seconds(fill['at']) <= at:
                raise ValueError('forecast after fill')
            amount(fill['price'],True)
            if amount(fill['fee'])<0:
                raise ValueError('fee')
            qty -= amount(fill['quantity'],True)
        if qty<0:
            raise ValueError('overfill')
    return record


def identity(row):
    kind = row['kind']
    keys = {
        'pair': ('strategy','candidate','baseline','decision','model'),
        'incident': ('service','opened'),
        'execution': ('id',),
        'experiment': ('trial',),
        'transfer': ('packet','window_start'),
    }
    return fingerprint([row['system'],kind,*[row[k] for k in keys[kind]]])


def grouped(rows, axes):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[key] for key in axes)].append(row)
    for key, cohort in sorted(groups.items()):
        yield dict(zip(axes,key)),cohort


def delta(pair):
    return amount(pair['chosen_usd'])-amount(pair['control_usd'])


def improvement(pairs):
    cards = []
    axes = ('system','strategy','candidate','baseline','model','cohort','split')
    for key,rows in grouped(pairs,axes):
        held = [r for r in rows if r['phase']=='holdout']
        blocks = defaultdict(Decimal)
        for row in held:
            blocks[row['start']//WEEK] += delta(row)
        values = list(blocks.values())
        wins = sum(v>0 for v in values)
        losses = sum(v<0 for v in values)
        total = sum(values,ZERO)
        robust = total-max(values,default=ZERO)
        cards.append(dict(key,
            decisions=len(held),
            blocks=len(values),
            wins=wins,
            losses=losses,
            ties=len(values)-wins-losses,
            usd=fmt(total) if held else None,
            usd_per_decision=ratio(total,len(held)),
            without_best_week_usd=fmt(robust) if held else None,
            worst_week_usd=fmt(min(values)) if values else None,
            p=sign_test(wins,losses)))
    if not cards:
        return []
    corrected = holm({i:card['p'] for i,card in enumerate(cards)})
    for i,card in enumerate(cards):
        card['adjusted_p'] = corrected[i]
        card['supported'] = bool(
            card['wins']+card['losses']>=12 and corrected[i]<=.05
            and Decimal(card['without_best_week_usd'])>0
        )
    return cards


def evidence_key(card):
    return fingerprint({k:card[k] for k in
        ('system','strategy','candidate','baseline','model','cohort','split')})


def research_yield(experiments, cards):
    indexed = {evidence_key(c):c for c in cards}
    credited = set()
    output = []
    for key,rows in grouped(experiments,('system','program')):
        spend = sum((amount(r['cost_usd']) for r in rows),ZERO)
        verified = 0
        unresolved = 0
        gain = ZERO
        for r in rows:
            if not r['accepted']:
                continue
            item = indexed.get(r['outcome'])
            if not item or not item['supported'] or item['system']!=r['system']:
                unresolved += 1
                continue
            if r['outcome'] in credited:
                raise ValueError('double research credit')
            credited.add(r['outcome'])
            gain += Decimal(item['usd'])
            verified += 1
        output.append(dict(key,
            trials=len(rows),
            spend_usd=fmt(spend),
            supported=verified,
            unresolved=unresolved,
            verified_per_dollar=ratio(verified,spend) if not unresolved else None,
            paired_usd_per_dollar=ratio(gain,spend) if not unresolved else None,
            cost_per_success=ratio(spend,verified) if not unresolved else None))
    return output


def recovery(incidents, start, stop):
    """Account for incidents crossing either boundary and overlapping outages."""
    results = []
    for key,rows in grouped(incidents,('system','service','severity')):
        durations = []
        spans = []
        active = []
        for r in rows:
            end = r['recovered']
            if r['opened']>=stop or (end is not None and end<start):
                continue
            a = max(start,r['opened'])
            b = stop if end is None else min(stop,end)
            spans.append((a,b))
            if end is None or end>=stop:
                active.append(stop-r['opened'])
            else:
                durations.append(end-r['opened'])
        if not spans:
            continue
        cursor = start
        downtime = 0
        for a,b in sorted(spans):
            downtime += max(0,b-max(a,cursor))
            cursor = max(cursor,b)
        results.append(dict(key,
            resolved=len(durations),
            open=len(active),
            oldest_open_seconds=max(active,default=None),
            resolved_mean_seconds=ratio(sum(durations),len(durations)),
            p50_seconds=quantile(durations,.50),
            p95_seconds=quantile(durations,.95),
            impaired_seconds=downtime,
            impaired_fraction=ratio(downtime,stop-start)))
    return results


def transfer(rows):
    output = []
    for key,attempts in grouped(rows,('donor','recipient')):
        scored = [r for r in attempts if r['imported_usd'] is not None]
        gains = [amount(r['imported_usd'])-amount(r['local_usd']) for r in scored]
        successes = sum(r['accepted'] for r in attempts)
        output.append(dict(key,
            attempts=len(attempts),
            distinct_packets=len({r['packet'] for r in attempts}),
            scored=len(scored),
            successes=successes,
            success_rate=ratio(successes,len(attempts)),
            conditional_win_rate=ratio(sum(v>0 for v in gains),len(gains)),
            negative_transfers=sum(v<0 for v in gains),
            avoided_loss_usd=fmt(-sum((v for v in gains if v<0),ZERO)) if gains else None,
            median_gain_usd=fmt(quantile(gains,.5)),
            reasons=dict(sorted(Counter(r['reason'] for r in attempts).items()))))
    return output


def settle(record):
    """Forecast is for the full order. Compare on executed size pro rata."""
    unit = record['multiplier']
    direction = 1 if record['side']=='buy' else -1
    requested = amount(record['quantity'])
    mark = amount(record['benchmark'])
    filled = actual = ZERO
    for fill in record['fills']:
        qty = amount(fill['quantity'])
        filled += qty
        actual += (amount(fill['price'])-mark)*direction*qty*unit+amount(fill['fee'])
    predicted = amount(record['forecast_usd'])*filled/requested
    error = actual-predicted
    notional = filled*mark*unit
    return filled,actual,predicted,error,notional


def execution(rows):
    output = []
    for key,orders in grouped(rows,('system','strategy','side')):
        errors = []
        bps = []
        partial = pending = empty = 0
        absolute = notional = ZERO
        for r in orders:
            if not r['closed']:
                pending += 1
                continue
            size,actual,predicted,error,value = settle(r)
            if not size:
                empty += 1
                continue
            if size < amount(r['quantity']):
                partial += 1
            errors.append(error)
            bps.append(abs(error)*10000/value)
            absolute += abs(error)
            notional += value
        n = len(errors)
        output.append(dict(key,
            scored=n,
            pending=pending,
            unfilled=empty,
            partial=partial,
            actual_minus_predicted_usd=ratio(sum(errors,ZERO),n),
            mae_usd=ratio(absolute,n),
            rmse_usd=fmt((sum(e*e for e in errors)/n).sqrt()) if n else None,
            p95_absolute_bps=fmt(quantile(bps,.95)),
            weighted_absolute_bps=ratio(absolute*10000,notional)))
    return output


def deterioration(rows):
    result = []
    axes = ('system','strategy','candidate','baseline','model','cohort','split')
    for key,cohort in grouped(rows,axes):
        ref = defaultdict(list)
        test = defaultdict(list)
        for pair in cohort:
            bucket = ref if pair['phase']=='reference' else test
            bucket[pair['regime']].append(delta(pair))
        n = sum(map(len,ref.values()))
        support = 0
        baseline = current = ZERO
        breakdown = []
        for segment in sorted(set(ref)|set(test)):
            old,new = ref[segment],test[segment]
            enough = min(len(old),len(new))>=5
            if enough:
                support += len(old)
                baseline += sum(old)
                current += sum(new)*len(old)/len(new)
            breakdown.append(dict(regime=segment,
                reference=len(old),holdout=len(new),
                change=fmt(sum(new)/len(new)-sum(old)/len(old)) if enough else None))
        ready = bool(n and support==n)
        result.append(dict(key,
            strata=breakdown,
            supported_reference_mass=ratio(support,n),
            reference_usd=ratio(baseline,n) if ready else None,
            holdout_at_reference_mix_usd=ratio(current,n) if ready else None,
            deterioration_usd=ratio(baseline-current,n) if ready else None,
            deterioration_fraction=ratio(baseline-current,abs(baseline))
                if ready and baseline>0 else None))
    return result


def compute(events, start, stop):
    seconds(start)
    seconds(stop)
    if start>=stop:
        raise ValueError('time window')
    groups = defaultdict(list)
    ids,proofs,fills = set(),set(),set()
    for event in events:
        row = validate(event)
        if row['at']>=stop:
            continue
        if row['at']<start and row['kind']!='incident':
            continue
        key = identity(row)
        if key in ids:
            raise ValueError('duplicate event')
        ids.add(key)
        if row['kind']=='pair':
            proof = (row['system'],row['candidate'],row['proof'])
            if proof in proofs:
                raise ValueError('reused evidence')
            proofs.add(proof)
        if row['kind']=='execution':
            for item in row['fills']:
                token = (row['system'],item['id'])
                if token in fills:
                    raise ValueError('reused fill')
                fills.add(token)
        groups[row['kind']].append(row)
    cards = improvement(groups['pair'])
    return dict(schema=1,shadow=True,start=start,stop=stop,
                counts={kind:len(groups[kind]) for kind in sorted(KINDS)},
                strategy_improvement=cards,
                research_yield=research_yield(groups['experiment'],cards),
                recovery=recovery(groups['incident'],start,stop),
                transfer_success=transfer(groups['transfer']),
                execution_error=execution(groups['execution']),
                out_of_sample_decay=deterioration(groups['pair']))
