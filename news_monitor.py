"""Read-only aggregation over existing publisher-supplied News records."""
import json
from company_news import STATUSES, DEVELOPMENT, choice, identifier
from news_presentation import present, search_text


def dashboard(store, companies, symbol=None, status=None, development=None, q='', offset=0, limit=30):
    if status:
        choice(status, STATUSES)
    if development:
        choice(development, DEVELOPMENT)
    if symbol:
        if not isinstance(symbol, str):
            raise ValueError('Invalid company filter')
        symbol = symbol.strip().upper()
    if not isinstance(q, str) or len(q) > 200:
        raise ValueError('Search must be at most 200 characters')
    if type(offset) is not int or not 0 <= offset <= 1000000 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Invalid news pagination')
    # Saved analysis symbols have a wider grammar than the News publisher API.
    # Preserve every followed root, including those News cannot report on yet.
    followed = {c['symbol'].strip().upper(): str(c.get('company_name') or c['symbol']) for c in companies}
    def news_supported(name):
        try:
            identifier(name,30)
            return True
        except ValueError:
            return False
    coverage = [dict(symbol=s, company_name=n, news_supported=news_supported(s),
                     last_attempt=None, last_success=None) for s,n in sorted(followed.items())]
    summary = dict(followed_companies=len(coverage), stories=0, developing=0, awaiting_approval=0,
                   updated=0, needs_attention=0, successfully_scanned=0,
                   never_successfully_scanned=len(coverage), scan_issues=0)
    out = dict(companies=coverage, summary=summary, stories=[], total=0, has_more=False,
               offset=offset, limit=limit)
    if not followed:
        return out
    values = ','.join('(?,?)' for _ in coverage)
    bindings = [value for company in coverage for value in (company['symbol'],company['company_name'])]
    prefix = f'WITH followed(symbol,company_name) AS (VALUES {values}) '
    with store.connection() as conn:
        if store.exists(conn, 'news_scan_receipts'):
            scans = conn.execute(prefix + """SELECT f.symbol,
                (SELECT data FROM news_scan_receipts s WHERE s.symbol=f.symbol
                 ORDER BY s.checked_at DESC,s.scan_id DESC LIMIT 1),
                (SELECT data FROM news_scan_receipts s WHERE s.symbol=f.symbol AND s.status='ok'
                 ORDER BY s.checked_at DESC,s.scan_id DESC LIMIT 1)
                FROM followed f""", bindings).fetchall()
            by_symbol = {c['symbol']:c for c in coverage}
            for name, attempt, success in scans:
                by_symbol[name].update(last_attempt=json.loads(attempt) if attempt else None,
                                       last_success=json.loads(success) if success else None)
            summary['successfully_scanned'] = sum(c['last_success'] is not None for c in coverage)
            summary['never_successfully_scanned'] = len(coverage) - summary['successfully_scanned']
            summary['scan_issues'] = sum(bool(c['last_attempt'] and c['last_attempt']['status'] != 'ok') for c in coverage)
        if not store.exists(conn, 'news_story_revisions'):
            return out
        latest = prefix.rstrip() + """, latest AS (
            SELECT r.symbol,r.story_id,r.revision,r.overview,f.company_name
            FROM news_story_revisions r JOIN followed f ON f.symbol=r.symbol
            WHERE r.revision=(SELECT MAX(n.revision) FROM news_story_revisions n
                              WHERE n.symbol=r.symbol AND n.story_id=r.story_id)) """
        groups = conn.execute(latest + """SELECT json_extract(overview,'$.status'),
            json_extract(overview,'$.development'),COUNT(*) FROM latest GROUP BY 1,2""", bindings).fetchall()
        for state, stage, count in groups:
            summary['stories'] += count
            summary['developing'] += count if stage == 'developing' else 0
            summary['awaiting_approval'] += count if state == 'awaiting_approval' else 0
            summary['updated'] += count if state == 'updated' else 0
            summary['needs_attention'] += count if state in {'awaiting_approval','blocked','failed'} else 0
        conditions, params = [], list(bindings)
        for field, value in [('symbol',symbol),('status',status),('development',development)]:
            if value:
                conditions.append(('l.symbol' if field == 'symbol' else f"json_extract(l.overview,'$.{field}')") + '=?')
                params.append(value)
        if q.strip():
            conn.create_function('news_reader_text', 3, search_text)
            conditions.append("""instr(lower(l.symbol || ' ' || l.company_name || ' ' ||
                news_reader_text(l.symbol,l.story_id,l.overview)),lower(?))>0""")
            params.append(q.strip())
        where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
        out['total'] = conn.execute(latest + 'SELECT COUNT(*) FROM latest l' + where, params).fetchone()[0]
        rows = conn.execute(latest + """SELECT l.symbol,l.company_name,l.overview,
            json_extract(r.data,'$.sources[0]'),json_extract(r.data,'$.review_run_id') FROM latest l JOIN news_story_revisions r
            ON r.symbol=l.symbol AND r.story_id=l.story_id AND r.revision=l.revision""" + where + """
            ORDER BY json_extract(l.overview,'$.updated_at') DESC,l.symbol,l.story_id
            LIMIT ? OFFSET ?""", [*params,limit+1,offset]).fetchall()
        from review_recovery import linked_execution
        out['stories'] = [dict(present(name,json.loads(overview)), symbol=name, company_name=company,
                               primary_source=json.loads(source) if source else None,
                               review_execution=linked_execution(conn,name,run_id))
                          for name,company,overview,source,run_id in rows[:limit]]
        out['has_more'] = len(rows) > limit
    return out

