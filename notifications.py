import json


VALID_CATEGORIES = {'REQUESTS', 'VERIFICATION', 'DONATIONS', 'REWARDS', 'CERTIFICATES', 'STAFF', 'SYSTEM'}
VALID_PRIORITIES = {'NORMAL', 'IMPORTANT', 'URGENT'}
VALID_ROLES = {'donor', 'hospital', 'medical_staff', 'admin'}


def sanitize_navigation_target(target):
    """Allow only safe internal relative paths or hash anchors."""
    if not target:
        return None
    clean = str(target).strip()
    if clean.startswith('/') and not clean.startswith('//'):
        return clean
    if clean.startswith('#'):
        return clean
    return None


def _log_audit(db, notification_id, recipient_user_id, actor_user_id, action, event_type=None, details=None):
    db.execute(
        """INSERT INTO notification_audit_log
           (notification_id, recipient_user_id, actor_user_id, action, event_type, details)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (notification_id, recipient_user_id, actor_user_id, action, event_type, details),
    )


def create_notification(
    db,
    recipient_user_id,
    recipient_role,
    event_type,
    category,
    title,
    message,
    priority='NORMAL',
    hospital_id=None,
    related_entity_type=None,
    related_entity_id=None,
    navigation_target=None,
    deduplication_key=None,
    actor_user_id=None,
    commit=False,
):
    """
    Create a single privacy-safe in-app notification for an active user.
    Deduplicates when deduplication_key is provided.
    """
    if recipient_role not in VALID_ROLES:
        return None
    cat = category if category in VALID_CATEGORIES else 'SYSTEM'
    prio = priority if priority in VALID_PRIORITIES else 'NORMAL'
    nav = sanitize_navigation_target(navigation_target)

    user_row = db.execute(
        "SELECT id, COALESCE(is_active, 1) AS is_active FROM users WHERE id = ?",
        (recipient_user_id,),
    ).fetchone()
    if not user_row or not user_row['is_active']:
        return None

    try:
        if deduplication_key:
            existing = db.execute(
                "SELECT id FROM notifications WHERE recipient_user_id = ? AND deduplication_key = ?",
                (recipient_user_id, deduplication_key),
            ).fetchone()
            if existing:
                return existing['id']

        cur = db.execute(
            """INSERT OR IGNORE INTO notifications (
                   recipient_user_id, recipient_role, hospital_id, event_type, category,
                   title, message, priority, related_entity_type, related_entity_id,
                   navigation_target, deduplication_key
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                recipient_user_id,
                recipient_role,
                hospital_id,
                event_type,
                cat,
                str(title)[:160],
                str(message)[:500],
                prio,
                related_entity_type,
                related_entity_id,
                nav,
                deduplication_key,
            ),
        )
        notif_id = cur.lastrowid
        if cur.rowcount and notif_id:
            _log_audit(db, notif_id, recipient_user_id, actor_user_id, 'CREATED', event_type=event_type)
        if commit:
            db.commit()
        return notif_id
    except Exception as exc:
        try:
            _log_audit(
                db,
                None,
                recipient_user_id,
                actor_user_id,
                'DELIVERY_ERROR',
                event_type=event_type,
                details=str(exc)[:250],
            )
            if commit:
                db.commit()
        except Exception:
            pass
        return None


def notify_donor(
    db,
    donor_id,
    event_type,
    category,
    title,
    message,
    priority='NORMAL',
    related_entity_type=None,
    related_entity_id=None,
    navigation_target='/donor-dashboard.html',
    deduplication_key=None,
    actor_user_id=None,
    commit=False,
):
    row = db.execute("SELECT user_id FROM donors WHERE id = ?", (donor_id,)).fetchone()
    if not row:
        return None
    return create_notification(
        db,
        recipient_user_id=row['user_id'],
        recipient_role='donor',
        event_type=event_type,
        category=category,
        title=title,
        message=message,
        priority=priority,
        related_entity_type=related_entity_type,
        related_entity_id=related_entity_id,
        navigation_target=navigation_target,
        deduplication_key=deduplication_key,
        actor_user_id=actor_user_id,
        commit=commit,
    )


def notify_hospital_coordinators(
    db,
    hospital_id,
    event_type,
    category,
    title,
    message,
    priority='NORMAL',
    related_entity_type=None,
    related_entity_id=None,
    navigation_target='/hospital-dashboard.html',
    deduplication_key=None,
    actor_user_id=None,
    commit=False,
):
    if not hospital_id:
        return []
    rows = db.execute(
        """SELECT DISTINCT u.id
           FROM users u
           LEFT JOIN user_roles ur ON ur.user_id = u.id AND ur.role = 'hospital'
           LEFT JOIN hospitals h ON h.user_id = u.id
           WHERE COALESCE(u.is_active, 1) = 1
             AND (
                 (u.role = 'hospital' AND COALESCE(u.hospital_id, h.id) = ?)
                 OR (ur.role = 'hospital' AND ur.hospital_id = ? AND COALESCE(ur.association_status, 'APPROVED') = 'APPROVED')
             )""",
        (hospital_id, hospital_id),
    ).fetchall()
    ids = []
    for r in rows:
        nid = create_notification(
            db,
            recipient_user_id=r['id'],
            recipient_role='hospital',
            event_type=event_type,
            category=category,
            title=title,
            message=message,
            priority=priority,
            hospital_id=hospital_id,
            related_entity_type=related_entity_type,
            related_entity_id=related_entity_id,
            navigation_target=navigation_target,
            deduplication_key=deduplication_key,
            actor_user_id=actor_user_id,
            commit=False,
        )
        if nid:
            ids.append(nid)
    if commit:
        db.commit()
    return ids


def notify_hospital_medical_staff(
    db,
    hospital_id,
    event_type,
    category,
    title,
    message,
    priority='NORMAL',
    related_entity_type=None,
    related_entity_id=None,
    navigation_target='/medical-staff-dashboard.html',
    deduplication_key=None,
    actor_user_id=None,
    commit=False,
):
    if not hospital_id:
        return []
    rows = db.execute(
        """SELECT DISTINCT u.id
           FROM users u
           JOIN user_roles ur ON ur.user_id = u.id AND ur.role = 'medical_staff'
           LEFT JOIN medical_staff_profiles msp ON msp.user_id = u.id
           WHERE COALESCE(u.is_active, 1) = 1
             AND COALESCE(ur.association_status, 'APPROVED') = 'APPROVED'
             AND COALESCE(msp.hospital_id, ur.hospital_id, u.hospital_id) = ?""",
        (hospital_id,),
    ).fetchall()
    ids = []
    for r in rows:
        nid = create_notification(
            db,
            recipient_user_id=r['id'],
            recipient_role='medical_staff',
            event_type=event_type,
            category=category,
            title=title,
            message=message,
            priority=priority,
            hospital_id=hospital_id,
            related_entity_type=related_entity_type,
            related_entity_id=related_entity_id,
            navigation_target=navigation_target,
            deduplication_key=deduplication_key,
            actor_user_id=actor_user_id,
            commit=False,
        )
        if nid:
            ids.append(nid)
    if commit:
        db.commit()
    return ids


def notify_admins(
    db,
    event_type,
    category,
    title,
    message,
    priority='NORMAL',
    related_entity_type=None,
    related_entity_id=None,
    navigation_target='/administrator-dashboard.html',
    deduplication_key=None,
    actor_user_id=None,
    commit=False,
):
    rows = db.execute(
        "SELECT id FROM users WHERE role = 'admin' AND COALESCE(is_active, 1) = 1"
    ).fetchall()
    ids = []
    for r in rows:
        nid = create_notification(
            db,
            recipient_user_id=r['id'],
            recipient_role='admin',
            event_type=event_type,
            category=category,
            title=title,
            message=message,
            priority=priority,
            related_entity_type=related_entity_type,
            related_entity_id=related_entity_id,
            navigation_target=navigation_target,
            deduplication_key=deduplication_key,
            actor_user_id=actor_user_id,
            commit=False,
        )
        if nid:
            ids.append(nid)
    if commit:
        db.commit()
    return ids


def _serialize_notification(row):
    return {
        'id': row['id'],
        'recipient_user_id': row['recipient_user_id'],
        'recipient_role': row['recipient_role'],
        'hospital_id': row['hospital_id'],
        'event_type': row['event_type'],
        'category': row['category'],
        'title': row['title'],
        'message': row['message'],
        'priority': row['priority'],
        'related_entity_type': row['related_entity_type'],
        'related_entity_id': row['related_entity_id'],
        'navigation_target': row['navigation_target'],
        'is_read': bool(row['is_read']),
        'read_at': str(row['read_at']) if row['read_at'] else None,
        'archived_at': str(row['archived_at']) if row['archived_at'] else None,
        'created_at': str(row['created_at']),
    }


def get_user_notifications(
    db,
    user_id,
    recipient_role=None,
    filter_status='all',
    category=None,
    page=1,
    per_page=20,
):
    clauses = ["recipient_user_id = ?", "deleted_at IS NULL"]
    params = [user_id]
    if recipient_role in VALID_ROLES:
        clauses.append("recipient_role = ?")
        params.append(recipient_role)

    status_clean = (filter_status or 'all').strip().lower()
    if status_clean == 'archived':
        clauses.append("archived_at IS NOT NULL")
    else:
        clauses.append("archived_at IS NULL")
        if status_clean == 'unread':
            clauses.append("is_read = 0")
        elif status_clean == 'read':
            clauses.append("is_read = 1")

    if category and category.strip().upper() in VALID_CATEGORIES:
        clauses.append("category = ?")
        params.append(category.strip().upper())

    where_sql = " AND ".join(clauses)
    total_row = db.execute(f"SELECT COUNT(*) AS cnt FROM notifications WHERE {where_sql}", params).fetchone()
    total = total_row['cnt'] if total_row else 0

    safe_per_page = max(1, min(int(per_page or 20), 50))
    safe_page = max(1, int(page or 1))
    offset = (safe_page - 1) * safe_per_page

    rows = db.execute(
        f"""SELECT * FROM notifications
            WHERE {where_sql}
            ORDER BY
              CASE priority WHEN 'URGENT' THEN 0 WHEN 'IMPORTANT' THEN 1 ELSE 2 END ASC,
              created_at DESC, id DESC
            LIMIT ? OFFSET ?""",
        params + [safe_per_page, offset],
    ).fetchall()

    return {
        'notifications': [_serialize_notification(r) for r in rows],
        'total': total,
        'page': safe_page,
        'per_page': safe_per_page,
        'has_more': (offset + len(rows)) < total,
    }


def get_unread_count(db, user_id, recipient_role=None):
    if recipient_role in VALID_ROLES:
        row = db.execute(
            """SELECT COUNT(*) AS cnt FROM notifications
               WHERE recipient_user_id = ? AND recipient_role = ?
                 AND deleted_at IS NULL AND archived_at IS NULL AND is_read = 0""",
            (user_id, recipient_role),
        ).fetchone()
    else:
        row = db.execute(
            """SELECT COUNT(*) AS cnt FROM notifications
               WHERE recipient_user_id = ?
                 AND deleted_at IS NULL AND archived_at IS NULL AND is_read = 0""",
            (user_id,),
        ).fetchone()
    return row['cnt'] if row else 0


def _get_owned_notification(db, notification_id, user_id, recipient_role=None):
    if recipient_role in VALID_ROLES:
        return db.execute(
            """SELECT * FROM notifications
               WHERE id = ? AND recipient_user_id = ? AND recipient_role = ? AND deleted_at IS NULL""",
            (notification_id, user_id, recipient_role),
        ).fetchone()
    return db.execute(
        "SELECT * FROM notifications WHERE id = ? AND recipient_user_id = ? AND deleted_at IS NULL",
        (notification_id, user_id),
    ).fetchone()


def mark_notification_read(db, notification_id, user_id, recipient_role=None):
    row = _get_owned_notification(db, notification_id, user_id, recipient_role)
    if not row:
        return False, "Notification not found."
    if not row['is_read']:
        db.execute(
            "UPDATE notifications SET is_read = 1, read_at = CURRENT_TIMESTAMP WHERE id = ? AND recipient_user_id = ?",
            (notification_id, user_id),
        )
        _log_audit(db, notification_id, user_id, user_id, 'READ', event_type=row['event_type'])
        db.commit()
    return True, "Notification marked as read."


def mark_all_notifications_read(db, user_id, recipient_role=None):
    if recipient_role in VALID_ROLES:
        cur = db.execute(
            """UPDATE notifications SET is_read = 1, read_at = CURRENT_TIMESTAMP
               WHERE recipient_user_id = ? AND recipient_role = ?
                 AND deleted_at IS NULL AND archived_at IS NULL AND is_read = 0""",
            (user_id, recipient_role),
        )
    else:
        cur = db.execute(
            """UPDATE notifications SET is_read = 1, read_at = CURRENT_TIMESTAMP
               WHERE recipient_user_id = ? AND deleted_at IS NULL AND archived_at IS NULL AND is_read = 0""",
            (user_id,),
        )
    _log_audit(db, None, user_id, user_id, 'READ_ALL', details=json.dumps({'updated': cur.rowcount}))
    db.commit()
    return cur.rowcount


def archive_notification(db, notification_id, user_id, recipient_role=None):
    row = _get_owned_notification(db, notification_id, user_id, recipient_role)
    if not row:
        return False, "Notification not found."
    db.execute(
        "UPDATE notifications SET archived_at = CURRENT_TIMESTAMP, is_read = 1, read_at = COALESCE(read_at, CURRENT_TIMESTAMP) WHERE id = ? AND recipient_user_id = ?",
        (notification_id, user_id),
    )
    _log_audit(db, notification_id, user_id, user_id, 'ARCHIVED', event_type=row['event_type'])
    db.commit()
    return True, "Notification archived."


def delete_notification(db, notification_id, user_id, recipient_role=None):
    row = _get_owned_notification(db, notification_id, user_id, recipient_role)
    if not row:
        return False, "Notification not found."
    db.execute(
        "UPDATE notifications SET deleted_at = CURRENT_TIMESTAMP WHERE id = ? AND recipient_user_id = ?",
        (notification_id, user_id),
    )
    _log_audit(db, notification_id, user_id, user_id, 'DELETED', event_type=row['event_type'])
    db.commit()
    return True, "Notification deleted."
