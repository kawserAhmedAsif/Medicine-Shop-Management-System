"""In-app notification centre: history + read/unread. Created by business events (approvals, family requests, ...)."""
from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .auth import login_required
from .db import get_db
from .rbac import rank

bp = Blueprint("notifications", __name__)


def notify(conn, user_ids, kind, title, body="", link=None):
    for uid in set(user_ids):
        conn.execute("INSERT INTO notifications (user_id, kind, title, body, link) VALUES (?,?,?,?,?)",
                     (uid, kind, title[:120], (body or "")[:500], link))


def users_with_permission(conn, permission, min_rank_exclusive=None, exclude_user_id=None):
    """Active users whose role holds `permission` (super admins always qualify)."""
    roles = {r[0] for r in conn.execute("SELECT role FROM role_permissions WHERE permission=?", (permission,))} | {"super_admin"}
    out = []
    for u in conn.execute("SELECT id, role FROM users WHERE is_active=1").fetchall():
        if u["role"] in roles and u["id"] != exclude_user_id and (min_rank_exclusive is None or rank(u["role"]) > min_rank_exclusive):
            out.append(u["id"])
    return out


@bp.route("/notifications")
@login_required
def inbox():
    only_unread = request.args.get("filter") == "unread"
    rows = get_db().execute(
        "SELECT * FROM notifications WHERE user_id=? " + ("AND is_read=0 " if only_unread else "") + "ORDER BY id DESC LIMIT 200",
        (g.user["id"],)).fetchall()
    return render_template("notifications.html", rows=rows, only_unread=only_unread)


@bp.route("/notifications/read", methods=["POST"])
@login_required
def mark_read():
    db, nid = get_db(), request.form.get("id", "")
    if nid.isdigit():  # a user can only mark THEIR OWN notifications
        db.execute("UPDATE notifications SET is_read=1 WHERE id=? AND user_id=?", (int(nid), g.user["id"]))
        row = db.execute("SELECT link FROM notifications WHERE id=? AND user_id=?", (int(nid), g.user["id"])).fetchone()
        if row and row["link"] and row["link"].startswith("/") and not row["link"].startswith("//"):
            return redirect(row["link"])
    else:
        db.execute("UPDATE notifications SET is_read=1 WHERE user_id=? AND is_read=0", (g.user["id"],))
        flash("All notifications marked as read.", "success")
    return redirect(url_for("notifications.inbox"))
