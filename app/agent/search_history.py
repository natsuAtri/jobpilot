"""Conversation-local search snapshots. Recalling never fetches or re-scores jobs."""
from copy import deepcopy
from datetime import datetime
from uuid import uuid4


def save_current(state: dict) -> None:
    if not state.get('goal') and not state.get('candidates'):
        return
    history = state.setdefault('search_history', [])
    active = state.get('active_search_id')
    entry = next((row for row in history if row['id'] == active), None)
    if entry is None:
        entry = {'id': uuid4().hex[:12], 'created_at': datetime.now().isoformat(timespec='seconds')}
        history.append(entry)
        state['active_search_id'] = entry['id']
    for key in ('goal', 'filters', 'candidates', 'last_search_note', 'last_cid'):
        entry[key] = deepcopy(state.get(key))


def summaries(state: dict) -> list[dict]:
    return [{'search_id': row['id'], 'created_at': row['created_at'],
             'goal': row.get('goal') or {}, 'total': len(row.get('candidates') or []),
             'active': row['id'] == state.get('active_search_id')}
            for row in state.get('search_history', [])]


def restore(state: dict, search_id: str = '', city: str = '', keyword: str = '') -> dict | None:
    save_current(state)
    rows = list(reversed(state.get('search_history', [])))
    if search_id:
        rows = [r for r in rows if r['id'] == search_id]
    if city:
        rows = [r for r in rows if (r.get('goal') or {}).get('city', '').removesuffix('市') == city.removesuffix('市')]
    if keyword:
        rows = [r for r in rows if keyword in (r.get('goal') or {}).get('keyword', '')]
    if not search_id and not city and not keyword:
        rows = [r for r in rows if r['id'] != state.get('active_search_id')]
    if not rows:
        return None
    row = rows[0]
    for key in ('goal', 'filters', 'candidates', 'last_search_note', 'last_cid'):
        state[key] = deepcopy(row.get(key))
    state['goal'] = state.get('goal') or {}
    state['filters'] = state.get('filters') or {}
    state['candidates'] = state.get('candidates') or []
    state['active_search_id'] = row['id']
    state.pop('pending', None)  # Old ordinal confirmations belong to a different candidate list.
    state.pop('last_apply_cid', None)
    return row
