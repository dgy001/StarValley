import os
import secrets
import sqlite3
from datetime import datetime
from functools import wraps

from flask import (
    Flask,
    g,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    abort,
    send_from_directory,
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename


BASE_DIR = os.path.dirname(__file__)
DB_PATH = os.path.join(BASE_DIR, "database.sqlite3")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
ALLOWED_UPLOAD_EXTS = {"zip", "pdf", "doc", "docx", "ppt", "pptx", "xls", "xlsx", "png", "jpg", "jpeg", "txt", "md"}

# Points config (simple, action-based; can be overridden via env)
# Keep legacy alias for publish bonus
POINTS_PUBLISH = int(os.environ.get("POINTS_PUBLISH", os.environ.get("POINTS_PUBLISH_BONUS", "5")))
POINTS_ACCEPT = int(os.environ.get("POINTS_ACCEPT", "2"))
POINTS_SUBMIT = int(os.environ.get("POINTS_SUBMIT", "10"))
POINTS_COMPLETE_STUDENT = int(os.environ.get("POINTS_COMPLETE_STUDENT", os.environ.get("POINTS_STUDENT_COMPLETE_BASE", "20")))
POINTS_COMPLETE_TEACHER = int(os.environ.get("POINTS_COMPLETE_TEACHER", "2"))
POINTS_COMMENT = int(os.environ.get("POINTS_COMMENT", "1"))
POINTS_DM = int(os.environ.get("POINTS_DM", "1"))
POINTS_RATING = int(os.environ.get("POINTS_RATING", "1"))
POINTS_JURY_REVIEW = int(os.environ.get("POINTS_JURY_REVIEW", "3"))
POINTS_REGISTER = int(os.environ.get("POINTS_REGISTER", "5"))
POINTS_PROFILE_UPDATE = int(os.environ.get("POINTS_PROFILE_UPDATE", "1"))


def ensure_dirs():
    os.makedirs(UPLOAD_DIR, exist_ok=True)


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


def close_db(e=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = get_db()
    db.executescript(
        """
        PRAGMA foreign_keys = ON;

        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            identifier TEXT NOT NULL UNIQUE,
            role TEXT NOT NULL CHECK(role IN ('teacher','student')),
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            is_admin INTEGER NOT NULL DEFAULT 0,
            teacher_level INTEGER NOT NULL DEFAULT 1,
            student_level INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS profiles (
            user_id INTEGER PRIMARY KEY,
            major TEXT,
            skills TEXT,
            bio TEXT,
            links TEXT,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            reward_text TEXT,
            reward_type TEXT,
            reward_amount REAL,
            status TEXT NOT NULL DEFAULT 'open',
            author_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(author_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS task_acceptances (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'accepted', -- accepted | submitted | completed
            submission_link TEXT,
            submission_file TEXT,
            submission_note TEXT,
            submitted_at TEXT,
            completed_at TEXT,
            teacher_rating_score INTEGER,
            teacher_rating_comment TEXT,
            student_rating_score INTEGER,
            student_rating_comment TEXT,
            UNIQUE(task_id, user_id),
            FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            message TEXT NOT NULL,
            link_url TEXT,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS reward_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL,
            from_user_id INTEGER NOT NULL,
            to_user_id INTEGER NOT NULL,
            reward_type TEXT,
            reward_amount REAL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE,
            FOREIGN KEY(from_user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY(to_user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            acc_id INTEGER NOT NULL,
            from_user_id INTEGER NOT NULL,
            to_user_id INTEGER NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(acc_id) REFERENCES task_acceptances(id) ON DELETE CASCADE,
            FOREIGN KEY(from_user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY(to_user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS jury_assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            acc_id INTEGER NOT NULL,
            juror_user_id INTEGER NOT NULL,
            rating INTEGER,
            comment TEXT,
            assigned_at TEXT NOT NULL,
            responded_at TEXT,
            UNIQUE(acc_id, juror_user_id),
            FOREIGN KEY(acc_id) REFERENCES task_acceptances(id) ON DELETE CASCADE,
            FOREIGN KEY(juror_user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        """
    )
    db.commit()


def ensure_schema():
    """Add any missing columns if DB already exists (simple migration)."""
    db = get_db()
    def has_col(table, name):
        cols = db.execute(f"PRAGMA table_info({table})").fetchall()
        return any(c[1] == name for c in cols)

    # profiles table exists above; ensure it exists for legacy DBs
    db.execute(
        "CREATE TABLE IF NOT EXISTS profiles (user_id INTEGER PRIMARY KEY, major TEXT, skills TEXT, bio TEXT, links TEXT, FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE)"
    )

    # task_acceptances columns
    if not has_col("task_acceptances", "status"):
        db.execute("ALTER TABLE task_acceptances ADD COLUMN status TEXT NOT NULL DEFAULT 'accepted'")
    for col, ddl in [
        ("submission_link", "TEXT"),
        ("submission_file", "TEXT"),
        ("submission_note", "TEXT"),
        ("submitted_at", "TEXT"),
        ("completed_at", "TEXT"),
        ("teacher_rating_score", "INTEGER"),
        ("teacher_rating_comment", "TEXT"),
        ("student_rating_score", "INTEGER"),
        ("student_rating_comment", "TEXT"),
    ]:
        if not has_col("task_acceptances", col):
            db.execute(f"ALTER TABLE task_acceptances ADD COLUMN {col} {ddl}")

    # comments table
    db.execute(
        "CREATE TABLE IF NOT EXISTS comments (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL, user_id INTEGER NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL, FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE, FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE)"
    )

    # notifications table
    db.execute(
        "CREATE TABLE IF NOT EXISTS notifications (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, message TEXT NOT NULL, link_url TEXT, is_read INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE)"
    )

    # tasks: add status, reward_type, reward_amount
    def ensure_task_col(name, ddl):
        if not has_col("tasks", name):
            db.execute(f"ALTER TABLE tasks ADD COLUMN {name} {ddl}")
    ensure_task_col("status", "TEXT NOT NULL DEFAULT 'open'")
    ensure_task_col("reward_type", "TEXT")
    ensure_task_col("reward_amount", "REAL")

    # users: add is_admin
    if not has_col("users", "is_admin"):
        db.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
    # users: add levels
    if not has_col("users", "teacher_level"):
        db.execute("ALTER TABLE users ADD COLUMN teacher_level INTEGER NOT NULL DEFAULT 1")
    if not has_col("users", "student_level"):
        db.execute("ALTER TABLE users ADD COLUMN student_level INTEGER NOT NULL DEFAULT 1")

    # reward records table
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS reward_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL,
            from_user_id INTEGER NOT NULL,
            to_user_id INTEGER NOT NULL,
            reward_type TEXT,
            reward_amount REAL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE,
            FOREIGN KEY(from_user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY(to_user_id) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )

    # direct messages table
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            acc_id INTEGER NOT NULL,
            from_user_id INTEGER NOT NULL,
            to_user_id INTEGER NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(acc_id) REFERENCES task_acceptances(id) ON DELETE CASCADE,
            FOREIGN KEY(from_user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY(to_user_id) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )

    # jury assignments
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS jury_assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            acc_id INTEGER NOT NULL,
            juror_user_id INTEGER NOT NULL,
            rating INTEGER,
            comment TEXT,
            assigned_at TEXT NOT NULL,
            responded_at TEXT,
            UNIQUE(acc_id, juror_user_id),
            FOREIGN KEY(acc_id) REFERENCES task_acceptances(id) ON DELETE CASCADE,
            FOREIGN KEY(juror_user_id) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )

    # task_acceptances: bonus_awarded flag
    if not has_col("task_acceptances", "bonus_awarded"):
        db.execute("ALTER TABLE task_acceptances ADD COLUMN bonus_awarded INTEGER NOT NULL DEFAULT 0")

    db.commit()


def create_app():
    ensure_dirs()
    app = Flask(__name__)
    app.config['UPLOAD_FOLDER'] = UPLOAD_DIR
    # Local runs get independent sessions. Set a shared key for persistent sessions.
    app.secret_key = os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32)
    # Comma-separated domains, e.g. "school.edu,univ.edu.cn"
    app.config['ALLOWED_EMAIL_DOMAINS'] = [d.strip().lower() for d in os.environ.get('ALLOWED_EMAIL_DOMAINS', 'school.edu').split(',') if d.strip()]
    # Admin emails (comma separated)
    app.config['ADMIN_EMAILS'] = [e.strip().lower() for e in os.environ.get('ADMIN_EMAILS', '').split(',') if e.strip()]

    @app.before_request
    def before_request():
        get_db()

    @app.teardown_appcontext
    def teardown_db(exception):
        close_db()

    # Initialize DB if missing or empty
    with app.app_context():
        if not os.path.exists(DB_PATH) or os.path.getsize(DB_PATH) == 0:
            init_db()
        else:
            ensure_schema()

    # Helpers
    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if "user_id" not in session:
                flash("请先登录。", "warning")
                return redirect(url_for("login"))
            return view(*args, **kwargs)
        return wrapped

    def role_required(role):
        def decorator(view):
            @wraps(view)
            def wrapped(*args, **kwargs):
                if "user_id" not in session:
                    flash("请先登录。", "warning")
                    return redirect(url_for("login"))
                if session.get("role") != role:
                    abort(403)
                return view(*args, **kwargs)
            return wrapped
        return decorator

    def allowed_email(identifier: str) -> bool:
        identifier = identifier.lower()
        if '@' not in identifier:
            return False
        domain = identifier.rsplit('@', 1)[-1]
        return domain in app.config['ALLOWED_EMAIL_DOMAINS']

    def notify(user_id: int, message: str, link_url: str = None):
        db = get_db()
        db.execute(
            "INSERT INTO notifications (user_id, message, link_url, is_read, created_at) VALUES (?,?,?,?,?)",
            (user_id, message, link_url, 0, datetime.utcnow().isoformat()),
        )
        db.commit()

    def get_system_user_id() -> int:
        """Ensure a system user exists for minting points and return its id."""
        db = get_db()
        row = db.execute("SELECT id FROM users WHERE identifier='SYSTEM'", ()).fetchone()
        if row:
            return row[0]
        # Create system user with a strong random password hash but not used
        cur = db.execute(
            "INSERT INTO users (identifier, role, password_hash, created_at, is_admin) VALUES (?,?,?,?,?)",
            (
                'SYSTEM',
                'teacher',
                generate_password_hash(os.environ.get('SYSTEM_PW','system'), method='pbkdf2:sha256'),
                datetime.utcnow().isoformat(),
                1,
            ),
        )
        db.commit()
        return cur.lastrowid

    def award_points(user_id: int, amount: int, task_id: int = None, note: str = None, link_url: str = None):
        if not amount or amount <= 0:
            return
        db = get_db()
        system_id = get_system_user_id()
        db.execute(
            'INSERT INTO reward_records (task_id, from_user_id, to_user_id, reward_type, reward_amount, created_at) VALUES (?,?,?,?,?,?)',
            (task_id, system_id, user_id, '积分', amount, datetime.utcnow().isoformat()),
        )
        db.commit()
        if note:
            notify(user_id, f"获得 {amount} 积分：{note}", link_url or (url_for('task_detail', task_id=task_id) if task_id else None))

    @app.context_processor
    def inject_user():
        db = get_db()
        current = None
        unread_count = 0
        if session.get("user_id"):
            # fetch levels
            urow = db.execute('SELECT teacher_level, student_level FROM users WHERE id=?', (session['user_id'],)).fetchone()
            teacher_level = urow['teacher_level'] if urow else 1
            student_level = urow['student_level'] if urow else 1
            # points summaries
            pr = db.execute('SELECT COALESCE(SUM(reward_amount),0) FROM reward_records WHERE to_user_id=?', (session['user_id'],)).fetchone()[0]
            pg = db.execute('SELECT COALESCE(SUM(reward_amount),0) FROM reward_records WHERE from_user_id=?', (session['user_id'],)).fetchone()[0]
            points_balance = (pr or 0) - (pg or 0)
            current = {
                "id": session.get("user_id"),
                "identifier": session.get("identifier"),
                "role": session.get("role"),
                "is_admin": session.get("is_admin", 0),
                "teacher_level": teacher_level,
                "student_level": student_level,
                "points_balance": points_balance,
                "points_received": pr or 0,
                "points_given": pg or 0,
            }
            unread_count = db.execute(
                "SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0",
                (session["user_id"],),
            ).fetchone()[0]
        return {"current_user": current, "unread_notifications": unread_count}

    @app.route("/")
    def index():
        return redirect(url_for("task_list"))

    # Static uploads
    @app.route('/uploads/<path:filename>')
    @login_required
    def uploaded_file(filename):
        return send_from_directory(app.config['UPLOAD_FOLDER'], filename, as_attachment=False)

    # Auth
    @app.route("/register", methods=["GET", "POST"])
    def register():
        if request.method == "POST":
            identifier = request.form.get("identifier", "").strip()
            password = request.form.get("password", "")

            if not identifier or not password:
                flash("请填写账号和密码。", "danger")
                return render_template("register.html")

            # 默认角色先设置为 student，用户可在个人信息页更改
            default_role = 'student'

            db = get_db()
            try:
                cur = db.execute(
                    "INSERT INTO users (identifier, role, password_hash, created_at) VALUES (?,?,?,?)",
                    (
                        identifier,
                        default_role,
                        generate_password_hash(password, method='pbkdf2:sha256'),
                        datetime.utcnow().isoformat(),
                    ),
                )
                db.commit()
                # 自动登录
                user_id = cur.lastrowid
                is_admin = 0
                if identifier.lower() in app.config['ADMIN_EMAILS']:
                    db.execute('UPDATE users SET is_admin=1 WHERE id=?', (user_id,))
                    db.commit()
                    is_admin = 1
                session.clear()
                session["user_id"] = user_id
                session["identifier"] = identifier
                session["role"] = default_role
                session["is_admin"] = is_admin
                flash("注册成功，已自动登录。可前往“个人信息”设置角色。", "success")
                return redirect(url_for("task_list"))
            except sqlite3.IntegrityError:
                flash("该账号已被注册。", "danger")

        return render_template("register.html")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            identifier = request.form.get("identifier", "").strip()
            password = request.form.get("password", "")
            db = get_db()
            user = db.execute(
                "SELECT * FROM users WHERE identifier = ?",
                (identifier,),
            ).fetchone()

            if user and check_password_hash(user["password_hash"], password):
                session.clear()
                session["user_id"] = user["id"]
                session["identifier"] = user["identifier"]
                session["role"] = user["role"]
                # elevate admin if configured
                is_admin = user["is_admin"] if "is_admin" in user.keys() else 0
                if user["identifier"].lower() in app.config['ADMIN_EMAILS'] and not is_admin:
                    db.execute('UPDATE users SET is_admin=1 WHERE id=?', (user['id'],))
                    db.commit()
                    is_admin = 1
                session["is_admin"] = is_admin
                flash("登录成功。", "success")
                return redirect(url_for("task_list"))
            elif not user:
                # New user: auto-register on first login
                default_role = 'student'
                cur = db.execute(
                    "INSERT INTO users (identifier, role, password_hash, created_at) VALUES (?,?,?,?)",
                    (
                        identifier,
                        default_role,
                        generate_password_hash(password, method='pbkdf2:sha256'),
                        datetime.utcnow().isoformat(),
                    ),
                )
                db.commit()
                new_id = cur.lastrowid
                is_admin = 0
                if identifier.lower() in app.config['ADMIN_EMAILS']:
                    db.execute('UPDATE users SET is_admin=1 WHERE id=?', (new_id,))
                    db.commit()
                    is_admin = 1
                session.clear()
                session["user_id"] = new_id
                session["identifier"] = identifier
                session["role"] = default_role
                session["is_admin"] = is_admin
                flash("首次登录，已为你创建账号并自动登录。", "success")
                return redirect(url_for("task_list"))
            else:
                flash("账号或密码错误。", "danger")

        return render_template("login.html")

    @app.route("/logout", methods=["POST"]) 
    def logout():
        session.clear()
        flash("已退出登录。", "info")
        return redirect(url_for("login"))

    # Profile
    @app.route('/profile', methods=['GET', 'POST'])
    @login_required
    def profile():
        db = get_db()
        if request.method == 'POST':
            major = request.form.get('major')
            skills = request.form.get('skills')
            bio = request.form.get('bio')
            links = request.form.get('links')
            new_role = request.form.get('role')
            # Upsert
            exists = db.execute('SELECT 1 FROM profiles WHERE user_id=?', (session['user_id'],)).fetchone()
            if exists:
                db.execute('UPDATE profiles SET major=?, skills=?, bio=?, links=? WHERE user_id=?', (major, skills, bio, links, session['user_id']))
            else:
                db.execute('INSERT INTO profiles (user_id, major, skills, bio, links) VALUES (?,?,?,?,?)', (session['user_id'], major, skills, bio, links))
            # Optional role update
            if new_role in ('teacher','student') and new_role != session.get('role'):
                db.execute('UPDATE users SET role=? WHERE id=?', (new_role, session['user_id']))
                session['role'] = new_role
            db.commit()
            flash('资料已更新。', 'success')
            return redirect(url_for('profile'))

        prof = db.execute('SELECT * FROM profiles WHERE user_id=?', (session['user_id'],)).fetchone()
        # current role for selection
        cur_role = db.execute('SELECT role FROM users WHERE id=?', (session['user_id'],)).fetchone()[0]
        return render_template('profile.html', profile=prof, current_role=cur_role)

    # Tasks
    @app.route("/tasks")
    def task_list():
        db = get_db()
        q = request.args.get('q', '').strip()
        status = request.args.get('status', 'all').strip()
        clauses = []
        params = []
        if q:
            clauses.append('(t.title LIKE ? OR t.description LIKE ?)')
            like = f'%{q}%'
            params.extend([like, like])
        if status in ('open','closed'):
            clauses.append('t.status = ?')
            params.append(status)
        where_sql = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
        sql = f'''
            SELECT t.id, t.title, t.created_at, t.status, t.reward_type, t.reward_amount,
                   u.identifier AS author_identifier, u.id as author_id
            FROM tasks t
            JOIN users u ON u.id = t.author_id
            {where_sql}
            ORDER BY t.id DESC
        '''
        tasks = db.execute(sql, params).fetchall()
        return render_template("tasks_list.html", tasks=tasks, q=q, status=status)

    @app.route("/tasks/new", methods=["GET", "POST"])
    @role_required("teacher")
    def task_new():
        if request.method == "POST":
            title = request.form.get("title", "").strip()
            description = request.form.get("description", "").strip()
            if not title or not description:
                flash("请完整填写任务信息。", "danger")
                return render_template("task_new.html")

            db = get_db()
            cur = db.execute(
                "INSERT INTO tasks (title, description, reward_text, reward_type, reward_amount, author_id, created_at) VALUES (?,?,?,?,?,?,?)",
                (
                    title,
                    description,
                    None,
                    None,
                    None,
                    session["user_id"],
                    datetime.utcnow().isoformat(),
                ),
            )
            db.commit()
            # Mint publish bonus to teacher
            # Award simple publish points and level up teacher
            award_points(session['user_id'], POINTS_PUBLISH, task_id=cur.lastrowid, note='发布任务')
            db.execute('UPDATE users SET teacher_level = teacher_level + 1 WHERE id=?', (session['user_id'],))
            db.commit()
            flash("任务发布成功。", "success")
            return redirect(url_for("task_list"))

        return render_template("task_new.html")

    @app.route("/tasks/<int:task_id>")
    def task_detail(task_id: int):
        db = get_db()
        task = db.execute(
            """
            SELECT t.*, u.identifier AS author_identifier, u.id AS author_id, u.teacher_level AS author_teacher_level
            FROM tasks t
            JOIN users u ON u.id = t.author_id
            WHERE t.id = ?
            """,
            (task_id,),
        ).fetchone()
        if not task:
            abort(404)

        acceptors = db.execute(
            """
            SELECT a.*, u.identifier, u.id as user_id, u.student_level AS student_level
            FROM task_acceptances a
            JOIN users u ON u.id = a.user_id
            WHERE a.task_id = ?
            ORDER BY a.id DESC
            """,
            (task_id,),
        ).fetchall()

        user_accepted = None
        if session.get("user_id") and session.get('role') == 'student':
            user_accepted = (
                db.execute(
                    "SELECT 1 FROM task_acceptances WHERE task_id = ? AND user_id = ?",
                    (task_id, session["user_id"]),
                ).fetchone()
                is not None
            )

        comments = db.execute(
            """
            SELECT c.*, u.identifier
            FROM comments c JOIN users u ON u.id = c.user_id
            WHERE c.task_id = ?
            ORDER BY c.id ASC
            """,
            (task_id,),
        ).fetchall()

        return render_template(
            "task_detail.html",
            task=task,
            acceptors=acceptors,
            user_accepted=user_accepted,
            comments=comments,
        )

    @app.route('/tasks/<int:task_id>/close', methods=['POST'])
    @role_required('teacher')
    def task_close(task_id: int):
        db = get_db()
        t = db.execute('SELECT author_id FROM tasks WHERE id=?', (task_id,)).fetchone()
        if not t:
            abort(404)
        if t['author_id'] != session['user_id']:
            abort(403)
        db.execute("UPDATE tasks SET status='closed' WHERE id=?", (task_id,))
        db.commit()
        flash('任务已关闭。', 'success')
        return redirect(url_for('task_detail', task_id=task_id))

    @app.route('/tasks/<int:task_id>/open', methods=['POST'])
    @role_required('teacher')
    def task_open(task_id: int):
        db = get_db()
        t = db.execute('SELECT author_id FROM tasks WHERE id=?', (task_id,)).fetchone()
        if not t:
            abort(404)
        if t['author_id'] != session['user_id']:
            abort(403)
        db.execute("UPDATE tasks SET status='open' WHERE id=?", (task_id,))
        db.commit()
        flash('任务已重新开放。', 'success')
        return redirect(url_for('task_detail', task_id=task_id))

    @app.route("/tasks/<int:task_id>/accept", methods=["POST"])
    @role_required("student")
    def task_accept(task_id: int):
        db = get_db()
        task = db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not task:
            abort(404)
        status = task['status'] if 'status' in task.keys() else 'open'
        if status != 'open':
            flash('该任务已结束，无法接受。', 'warning')
            return redirect(url_for('task_detail', task_id=task_id))
        try:
            db.execute(
                "INSERT INTO task_acceptances (task_id, user_id, created_at, status) VALUES (?,?,?,?)",
                (task_id, session["user_id"], datetime.utcnow().isoformat(), 'accepted'),
            )
            db.commit()
            # notify author
            notify(task['author_id'], f"{session['identifier']} 接受了任务《{task['title']}》", url_for('task_detail', task_id=task_id))
            award_points(session['user_id'], POINTS_ACCEPT, task_id=task_id, note='接受任务')
            flash("已接受任务。", "success")
        except sqlite3.IntegrityError:
            flash("您已接受过该任务。", "info")
        return redirect(url_for("task_detail", task_id=task_id))

    # Comments
    @app.route('/tasks/<int:task_id>/comment', methods=['POST'])
    @login_required
    def add_comment(task_id: int):
        db = get_db()
        task = db.execute('SELECT id FROM tasks WHERE id=?', (task_id,)).fetchone()
        if not task:
            abort(404)
        content = request.form.get('content', '').strip()
        if not content:
            flash('请输入留言内容。', 'danger')
        else:
            db.execute(
                'INSERT INTO comments (task_id, user_id, content, created_at) VALUES (?,?,?,?)',
                (task_id, session['user_id'], content, datetime.utcnow().isoformat())
            )
            db.commit()
            # notify author (if commenter isn't author)
            author_id = db.execute('SELECT author_id FROM tasks WHERE id=?', (task_id,)).fetchone()[0]
            if author_id != session['user_id']:
                notify(author_id, f"{session['identifier']} 在《{db.execute('SELECT title FROM tasks WHERE id=?',(task_id,)).fetchone()[0]}》下留言", url_for('task_detail', task_id=task_id))
            award_points(session['user_id'], POINTS_COMMENT, task_id=task_id, note='发布评论')
            flash('留言成功。', 'success')
        return redirect(url_for('task_detail', task_id=task_id))

    # Submission (student)
    @app.route('/tasks/<int:task_id>/submit', methods=['GET', 'POST'])
    @role_required('student')
    def submit_work(task_id: int):
        db = get_db()
        task = db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        if not task:
            abort(404)
        acc = db.execute('SELECT * FROM task_acceptances WHERE task_id=? AND user_id=?', (task_id, session['user_id'])).fetchone()
        if not acc:
            abort(403)
        closed = (('status' in task.keys()) and task['status'] != 'open')

        if request.method == 'POST':
            if closed:
                flash('任务已结束，不能提交新内容。', 'warning')
                return render_template('submit_work.html', task=task, acc=acc, closed=closed)
            link_url = request.form.get('link_url', '').strip() or None
            note = request.form.get('note', '').strip() or None
            file = request.files.get('file')
            file_path = None
            if file and file.filename:
                filename = secure_filename(file.filename)
                ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
                if ext and ext in ALLOWED_UPLOAD_EXTS:
                    save_name = f"{datetime.utcnow().strftime('%Y%m%d%H%M%S')}_{session['user_id']}_{filename}"
                    file.save(os.path.join(app.config['UPLOAD_FOLDER'], save_name))
                    file_path = save_name
                else:
                    flash('不支持的文件类型。', 'danger')
                    return render_template('submit_work.html', task=task, acc=acc, closed=closed)

            db.execute(
                'UPDATE task_acceptances SET status=?, submission_link=?, submission_file=?, submission_note=?, submitted_at=? WHERE id=?',
                ('submitted', link_url, file_path, note, datetime.utcnow().isoformat(), acc['id'])
            )
            db.commit()
            notify(task['author_id'], f"{session['identifier']} 已提交任务《{task['title']}》的成果", url_for('task_detail', task_id=task_id))
            award_points(session['user_id'], POINTS_SUBMIT, task_id=task_id, note='提交作品')
            # Assign jury if not already assigned
            existing = db.execute('SELECT COUNT(*) FROM jury_assignments WHERE acc_id=?', (acc['id'],)).fetchone()[0]
            if existing == 0:
                # pick up to 10 random users excluding author and student
                jurors = db.execute(
                    'SELECT id FROM users WHERE id NOT IN (?,?) AND identifier != ? ORDER BY RANDOM() LIMIT 10',
                    (task['author_id'], session['user_id'], 'SYSTEM')
                ).fetchall()
                for j in jurors:
                    db.execute(
                        'INSERT OR IGNORE INTO jury_assignments (acc_id, juror_user_id, assigned_at) VALUES (?,?,?)',
                        (acc['id'], j['id'], datetime.utcnow().isoformat())
                    )
                    db.commit()
                    notify(j['id'], f"评审邀请：《{task['title']}》有作品待评审", url_for('jury_review', acc_id=acc['id']))
            flash('已提交成果。', 'success')
            return redirect(url_for('my_tasks'))

        return render_template('submit_work.html', task=task, acc=acc, closed=closed)

    # Complete (teacher)
    @app.route('/acceptances/<int:acc_id>/complete', methods=['POST'])
    @role_required('teacher')
    def mark_complete(acc_id: int):
        db = get_db()
        acc = db.execute('SELECT a.*, t.title, t.author_id FROM task_acceptances a JOIN tasks t ON t.id=a.task_id WHERE a.id=?', (acc_id,)).fetchone()
        if not acc:
            abort(404)
        if acc['author_id'] != session['user_id']:
            abort(403)
        # set acceptance completed and close the task to prevent new acceptances
        db.execute('UPDATE task_acceptances SET status=?, completed_at=? WHERE id=?', ('completed', datetime.utcnow().isoformat(), acc_id))
        db.execute("UPDATE tasks SET status='closed' WHERE id=(SELECT task_id FROM task_acceptances WHERE id=?)", (acc_id,))
        db.commit()
        # base points to student for completion (as an activity/ability metric)
        if POINTS_STUDENT_COMPLETE_BASE > 0:
            system_id = get_system_user_id()
            db.execute(
                'INSERT INTO reward_records (task_id, from_user_id, to_user_id, reward_type, reward_amount, created_at) VALUES (?,?,?,?,?,?)',
                (acc['task_id'], system_id, acc['user_id'], '积分', POINTS_STUDENT_COMPLETE_BASE, datetime.utcnow().isoformat())
            )
            db.commit()
        # encourage teacher confirming completion
        award_points(acc['author_id'], POINTS_COMPLETE_TEACHER, task_id=acc['task_id'], note='确认完成')
        # simple leveling: +1 to teacher (for completion) and +1 to student
        db.execute('UPDATE users SET teacher_level = teacher_level + 1 WHERE id=?', (acc['author_id'],))
        db.execute('UPDATE users SET student_level = student_level + 1 WHERE id=?', (acc['user_id'],))
        db.commit()
        notify(acc['user_id'], f"你的任务《{acc['title']}》已被确认完成", url_for('my_tasks'))
        flash('已确认完成。', 'success')
        return redirect(url_for('my_tasks'))

    # Ratings (both sides)
    @app.route('/acceptances/<int:acc_id>/rate', methods=['GET', 'POST'])
    @login_required
    def rate_each_other(acc_id: int):
        db = get_db()
        acc = db.execute(
            'SELECT a.*, t.title, t.author_id, u.identifier as student_identifier FROM task_acceptances a JOIN tasks t ON t.id=a.task_id JOIN users u ON u.id=a.user_id WHERE a.id=?',
            (acc_id,)
        ).fetchone()
        if not acc:
            abort(404)
        role = session.get('role')
        # Access control: teacher (author) or the student (acc.user_id)
        if role == 'teacher' and acc['author_id'] != session['user_id']:
            abort(403)
        if role == 'student' and acc['user_id'] != session['user_id']:
            abort(403)

        if request.method == 'POST':
            score = request.form.get('score')
            comment = request.form.get('comment', '').strip()
            try:
                score_i = int(score)
                if not (1 <= score_i <= 5):
                    raise ValueError
            except Exception:
                flash('评分需为1-5的整数。', 'danger')
                return render_template('rate.html', acc=acc, role=role)

            if role == 'teacher':
                db.execute('UPDATE task_acceptances SET teacher_rating_score=?, teacher_rating_comment=? WHERE id=?', (score_i, comment, acc_id))
                db.commit()
                notify(acc['user_id'], f"老师为你在《{acc['title']}》的任务打了分", url_for('my_tasks'))
            else:
                db.execute('UPDATE task_acceptances SET student_rating_score=?, student_rating_comment=? WHERE id=?', (score_i, comment, acc_id))
                db.commit()
                notify(acc['author_id'], f"学生为你在《{acc['title']}》的任务打了分", url_for('my_tasks'))
            # encourage rating action
            award_points(session['user_id'], POINTS_RATING, task_id=acc['task_id'], note='参与互评')
            flash('已提交评价。', 'success')
            return redirect(url_for('my_tasks'))

        return render_template('rate.html', acc=acc, role=role)

    # Jury review
    @app.route('/jury/<int:acc_id>', methods=['GET', 'POST'])
    @login_required
    def jury_review(acc_id: int):
        db = get_db()
        acc = db.execute('SELECT a.*, t.title, t.description, t.reward_amount, t.author_id, u.identifier AS student_identifier FROM task_acceptances a JOIN tasks t ON t.id=a.task_id JOIN users u ON u.id=a.user_id WHERE a.id=?', (acc_id,)).fetchone()
        if not acc:
            abort(404)
        # must be assigned juror and not the author/student
        is_assigned = db.execute('SELECT 1 FROM jury_assignments WHERE acc_id=? AND juror_user_id=?', (acc_id, session['user_id'])).fetchone()
        if not is_assigned:
            abort(403)
        if session['user_id'] in (acc['author_id'], acc['user_id']):
            abort(403)
        # current juror record
        my = db.execute('SELECT * FROM jury_assignments WHERE acc_id=? AND juror_user_id=?', (acc_id, session['user_id'])).fetchone()
        if request.method == 'POST':
            score = request.form.get('score')
            comment = request.form.get('comment','').strip()
            try:
                score_i = int(score)
                if not (1 <= score_i <= 5):
                    raise ValueError
            except Exception:
                flash('评分需为1-5的整数。', 'danger')
                return render_template('jury.html', acc=acc, my=my)
            db.execute('UPDATE jury_assignments SET rating=?, comment=?, responded_at=? WHERE id=?', (score_i, comment, datetime.utcnow().isoformat(), my['id']))
            db.commit()
            award_points(session['user_id'], POINTS_JURY_REVIEW, task_id=acc['task_id'], note='参与评审')
            flash('已提交评审。', 'success')
            return redirect(url_for('notifications'))
        # Average so far and total
        stats = db.execute('SELECT COUNT(*), AVG(rating) FROM jury_assignments WHERE acc_id=? AND rating IS NOT NULL', (acc_id,)).fetchone()
        count = stats[0]
        avg = round(stats[1],2) if stats and stats[1] is not None else None
        return render_template('jury.html', acc=acc, my=my, count=count, avg=avg)

    @app.route("/my")
    @login_required
    def my_tasks():
        db = get_db()
        role = session.get("role")

        if role == "teacher":
            # Tasks and acceptors with statuses
            published = db.execute(
                """
                SELECT t.id, t.title, t.status
                FROM tasks t
                WHERE t.author_id = ?
                ORDER BY t.id DESC
                """,
                (session["user_id"],),
            ).fetchall()

            # Acceptances per task
            acceptances_by_task = {}
            for t in published:
                accs = db.execute(
                    """
                    SELECT a.*, u.identifier
                    FROM task_acceptances a JOIN users u ON u.id=a.user_id
                    WHERE a.task_id=?
                    ORDER BY a.id DESC
                    """,
                    (t["id"],),
                ).fetchall()
                acceptances_by_task[t["id"]] = accs

            return render_template(
                "my.html", role=role, published=published, acceptances_by_task=acceptances_by_task
            )

        else:  # student
            accepted = db.execute(
                """
                SELECT a.*, t.title, t.author_id, u.identifier AS author_identifier
                FROM task_acceptances a
                JOIN tasks t ON t.id = a.task_id
                JOIN users u ON u.id = t.author_id
                WHERE a.user_id = ?
                ORDER BY a.id DESC
                """,
                (session["user_id"],),
            ).fetchall()
            return render_template("my.html", role=role, accepted=accepted)

    # Public profile
    @app.route('/u/<int:user_id>')
    def public_profile(user_id: int):
        db = get_db()
        user = db.execute('SELECT id, identifier, role, teacher_level, student_level FROM users WHERE id=?', (user_id,)).fetchone()
        if not user:
            abort(404)
        prof = db.execute('SELECT * FROM profiles WHERE user_id=?', (user_id,)).fetchone()
        # reputation
        if user['role'] == 'student':
            rep_row = db.execute('SELECT AVG(teacher_rating_score) FROM task_acceptances WHERE user_id=? AND teacher_rating_score IS NOT NULL', (user_id,)).fetchone()
        else:
            rep_row = db.execute('SELECT AVG(student_rating_score) FROM task_acceptances a JOIN tasks t ON t.id=a.task_id WHERE t.author_id=? AND student_rating_score IS NOT NULL', (user_id,)).fetchone()
        reputation = round(rep_row[0], 2) if rep_row and rep_row[0] is not None else None
        # ratings history (last 10) with task and rater info
        if user['role'] == 'student':
            ratings = db.execute(
                """
                SELECT a.teacher_rating_score AS score,
                       a.teacher_rating_comment AS comment,
                       a.submitted_at,
                       a.completed_at,
                       t.id AS task_id,
                       t.title AS task_title,
                       u.id AS rater_id,
                       u.identifier AS rater_identifier
                FROM task_acceptances a
                JOIN tasks t ON t.id = a.task_id
                JOIN users u ON u.id = t.author_id
                WHERE a.user_id = ? AND a.teacher_rating_score IS NOT NULL
                ORDER BY a.id DESC
                LIMIT 10
                """,
                (user_id,),
            ).fetchall()
        else:
            ratings = db.execute(
                """
                SELECT a.student_rating_score AS score,
                       a.student_rating_comment AS comment,
                       a.submitted_at,
                       a.completed_at,
                       t.id AS task_id,
                       t.title AS task_title,
                       u.id AS rater_id,
                       u.identifier AS rater_identifier
                FROM task_acceptances a
                JOIN tasks t ON t.id = a.task_id
                JOIN users u ON u.id = a.user_id
                WHERE t.author_id = ? AND a.student_rating_score IS NOT NULL
                ORDER BY a.id DESC
                LIMIT 10
                """,
                (user_id,),
            ).fetchall()
        # reward histories
        rewards_received = db.execute('SELECT r.*, t.title FROM reward_records r JOIN tasks t ON t.id=r.task_id WHERE r.to_user_id=? ORDER BY r.id DESC LIMIT 20', (user_id,)).fetchall()
        rewards_given = db.execute('SELECT r.*, t.title FROM reward_records r JOIN tasks t ON t.id=r.task_id WHERE r.from_user_id=? ORDER BY r.id DESC LIMIT 20', (user_id,)).fetchall()
        points_received = db.execute('SELECT COALESCE(SUM(reward_amount),0) FROM reward_records WHERE to_user_id=?', (user_id,)).fetchone()[0]
        points_given = db.execute('SELECT COALESCE(SUM(reward_amount),0) FROM reward_records WHERE from_user_id=?', (user_id,)).fetchone()[0]
        return render_template('public_profile.html', u=user, profile=prof, reputation=reputation, ratings=ratings, rewards_received=rewards_received, rewards_given=rewards_given, points_received=points_received, points_given=points_given)

    # Direct messages (DM)
    @app.route('/dm/<int:acc_id>', methods=['GET', 'POST'])
    @login_required
    def direct_message(acc_id: int):
        db = get_db()
        acc = db.execute('SELECT a.*, t.title, t.author_id FROM task_acceptances a JOIN tasks t ON t.id=a.task_id WHERE a.id=?', (acc_id,)).fetchone()
        if not acc:
            abort(404)
        # Only author or the student can view
        if session['user_id'] not in (acc['author_id'], acc['user_id']):
            abort(403)
        other_user_id = acc['author_id'] if session['user_id'] == acc['user_id'] else acc['user_id']
        if request.method == 'POST':
            content = request.form.get('content', '').strip()
            if content:
                db.execute('INSERT INTO messages (acc_id, from_user_id, to_user_id, content, created_at) VALUES (?,?,?,?,?)', (acc_id, session['user_id'], other_user_id, content, datetime.utcnow().isoformat()))
                db.commit()
                notify(other_user_id, f"你有一条来自《{acc['title']}》的私信", url_for('direct_message', acc_id=acc_id))
                award_points(session['user_id'], POINTS_DM, task_id=acc['task_id'], note='私信交流')
            return redirect(url_for('direct_message', acc_id=acc_id))
        msgs = db.execute('SELECT m.*, uf.identifier AS from_identifier, ut.identifier AS to_identifier FROM messages m JOIN users uf ON uf.id=m.from_user_id JOIN users ut ON ut.id=m.to_user_id WHERE m.acc_id=? ORDER BY m.id ASC', (acc_id,)).fetchall()
        return render_template('dm.html', acc=acc, messages=msgs, other_user_id=other_user_id)

    # Admin
    def admin_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get('is_admin'):
                abort(403)
            return view(*args, **kwargs)
        return wrapped

    @app.route('/admin')
    @login_required
    @admin_required
    def admin_home():
        db = get_db()
        users = db.execute('SELECT id, identifier, role, is_admin, teacher_level, student_level FROM users ORDER BY id DESC').fetchall()
        tasks = db.execute('SELECT t.id, t.title, t.status, u.identifier AS author FROM tasks t JOIN users u ON u.id=t.author_id ORDER BY t.id DESC').fetchall()
        comments = db.execute('SELECT c.id, c.content, u.identifier AS author, t.title AS task_title FROM comments c JOIN users u ON u.id=c.user_id JOIN tasks t ON t.id=c.task_id ORDER BY c.id DESC LIMIT 100').fetchall()
        return render_template('admin.html', users=users, tasks=tasks, comments=comments)

    @app.route('/admin/users/<int:user_id>/delete', methods=['POST'])
    @login_required
    @admin_required
    def admin_delete_user(user_id: int):
        db = get_db()
        db.execute('DELETE FROM users WHERE id=?', (user_id,))
        db.commit()
        flash('已删除用户。', 'success')
        return redirect(url_for('admin_home'))

    @app.route('/admin/tasks/<int:task_id>/delete', methods=['POST'])
    @login_required
    @admin_required
    def admin_delete_task(task_id: int):
        db = get_db()
        db.execute('DELETE FROM tasks WHERE id=?', (task_id,))
        db.commit()
        flash('已删除任务。', 'success')
        return redirect(url_for('admin_home'))

    @app.route('/admin/comments/<int:comment_id>/delete', methods=['POST'])
    @login_required
    @admin_required
    def admin_delete_comment(comment_id: int):
        db = get_db()
        db.execute('DELETE FROM comments WHERE id=?', (comment_id,))
        db.commit()
        flash('已删除留言。', 'success')
        return redirect(url_for('admin_home'))

    # Notifications
    @app.route('/notifications', methods=['GET', 'POST'])
    @login_required
    def notifications():
        db = get_db()
        if request.method == 'POST':
            # mark all read
            db.execute('UPDATE notifications SET is_read=1 WHERE user_id=?', (session['user_id'],))
            db.commit()
            flash('已清空通知。', 'success')
            return redirect(url_for('notifications'))
        items = db.execute('SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC', (session['user_id'],)).fetchall()
        return render_template('notifications.html', items=items)

    return app


if __name__ == "__main__":
    app = create_app()
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 5000)), debug=False)
