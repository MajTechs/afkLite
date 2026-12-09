"""Append-only audit log of everything that changes money or access."""

import json

from ledgerly import timeutil


def record(conn, actor, action, entity, entity_id=None, **detail):
    conn.execute(
        "INSERT INTO audit_log (at, actor, action, entity, entity_id, detail)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            timeutil.now_iso(),
            actor or "system",
            action,
            entity,
            None if entity_id is None else str(entity_id),
            json.dumps(detail, sort_keys=True),
        ),
    )


def entries(conn, entity=None, entity_id=None, limit=100):
    sql = "SELECT * FROM audit_log"
    clauses, params = [], []
    if entity is not None:
        clauses.append("entity = ?")
        params.append(entity)
    if entity_id is not None:
        clauses.append("entity_id = ?")
        params.append(str(entity_id))
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(int(limit))
    out = []
    for row in conn.execute(sql, params):
        item = dict(row)
        item["detail"] = json.loads(item["detail"])
        out.append(item)
    return out
