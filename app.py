from flask import Flask, request, jsonify, send_from_directory, redirect
from flask_login import LoginManager, UserMixin, login_user, login_required, current_user, logout_user
from flask_socketio import SocketIO, emit
import sqlite3
import uuid
import time
import json
import random
import hashlib

app = Flask(__name__)
app.secret_key = "supersecret"
socketio = SocketIO(app, cors_allowed_origins="*")

DATABASE = "exam.db"
MAX_VIOLATIONS = 3
EXAM_DURATION = 300

login_manager = LoginManager()
login_manager.init_app(app)

# -------------------------
# DATABASE INIT
# -------------------------
def init_db():
    conn = sqlite3.connect(DATABASE)
    c = conn.cursor()

    c.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE,
        password TEXT,
        role TEXT
    )
    """)

    c.execute("""
    CREATE TABLE IF NOT EXISTS sessions (
        session_id TEXT PRIMARY KEY,
        user_id INTEGER,
        start_time INTEGER,
        submitted INTEGER DEFAULT 0,
        score INTEGER DEFAULT 0
    )
    """)

    c.execute("""
    CREATE TABLE IF NOT EXISTS violations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id TEXT,
        timestamp INTEGER
    )
    """)

    conn.commit()

    # Create default admin
    c.execute("SELECT * FROM users WHERE username='admin'")
    if not c.fetchone():
        hashed = hashlib.sha256("admin123".encode()).hexdigest()
        c.execute("INSERT INTO users (username,password,role) VALUES (?,?,?)",
                  ("admin", hashed, "admin"))
        conn.commit()

    conn.close()

init_db()

# -------------------------
# USER MODEL
# -------------------------
class User(UserMixin):
    def __init__(self, id, username, role):
        self.id = id
        self.username = username
        self.role = role

@login_manager.user_loader
def load_user(user_id):
    conn = sqlite3.connect(DATABASE)
    c = conn.cursor()
    c.execute("SELECT id,username,role FROM users WHERE id=?", (user_id,))
    row = c.fetchone()
    conn.close()
    if row:
        return User(*row)
    return None

# -------------------------
# ROUTES
# -------------------------

@app.route("/")
def home():
    return send_from_directory("static", "login.html")

@app.route("/login", methods=["POST"])
def login():
    data = request.json
    username = data["username"]
    password = hashlib.sha256(data["password"].encode()).hexdigest()

    conn = sqlite3.connect(DATABASE)
    c = conn.cursor()
    c.execute("SELECT id,username,role FROM users WHERE username=? AND password=?",
              (username, password))
    row = c.fetchone()
    conn.close()

    if row:
        user = User(*row)
        login_user(user)
        return jsonify({"role": user.role})

    return jsonify({"error": "Invalid credentials"}), 401

@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect("/")

# -------------------------
# EXAM START
# -------------------------
@app.route("/start-exam", methods=["POST"])
@login_required
def start_exam():
    if current_user.role != "student":
        return jsonify({"error": "Unauthorized"}), 403

    session_id = str(uuid.uuid4())
    start_time = int(time.time())

    conn = sqlite3.connect(DATABASE)
    c = conn.cursor()
    c.execute("""
    INSERT INTO sessions (session_id,user_id,start_time)
    VALUES (?,?,?)
    """, (session_id, current_user.id, start_time))
    conn.commit()
    conn.close()

    with open("questions.json") as f:
        QUESTIONS = json.load(f)["questions"]

    random.shuffle(QUESTIONS)

    safe_questions = [
        {"id": q["id"], "question": q["question"], "options": q["options"]}
        for q in QUESTIONS
    ]

    socketio.emit("new_session", {"session_id": session_id})

    return jsonify({
        "session_id": session_id,
        "questions": safe_questions,
        "duration": EXAM_DURATION
    })

# -------------------------
# VIOLATIONS
# -------------------------
@app.route("/log-violation", methods=["POST"])
@login_required
def log_violation():
    data = request.json
    session_id = data["session_id"]

    conn = sqlite3.connect(DATABASE)
    c = conn.cursor()
    c.execute("INSERT INTO violations (session_id,timestamp) VALUES (?,?)",
              (session_id, int(time.time())))

    c.execute("SELECT COUNT(*) FROM violations WHERE session_id=?",
              (session_id,))
    count = c.fetchone()[0]

    auto_terminated = False

    if count >= MAX_VIOLATIONS:
        c.execute("UPDATE sessions SET submitted=1 WHERE session_id=?",
                  (session_id,))
        auto_terminated = True

    conn.commit()
    conn.close()

    socketio.emit("violation_update", {
        "session_id": session_id,
        "violations": count
    })

    return jsonify({"violations": count, "auto_terminated": auto_terminated})

# -------------------------
# SUBMIT
# -------------------------
@app.route("/submit-exam", methods=["POST"])
@login_required
def submit_exam():
    data = request.json
    session_id = data["session_id"]

    conn = sqlite3.connect(DATABASE)
    c = conn.cursor()
    c.execute("UPDATE sessions SET submitted=1 WHERE session_id=?",
              (session_id,))
    conn.commit()
    conn.close()

    socketio.emit("submission_update", {
        "session_id": session_id
    })

    return jsonify({"status": "submitted"})

# -------------------------
# ADMIN DATA
# -------------------------
@app.route("/admin-data")
@login_required
def admin_data():
    if current_user.role != "admin":
        return jsonify({"error": "Unauthorized"}), 403

    conn = sqlite3.connect(DATABASE)
    c = conn.cursor()
    c.execute("""
    SELECT session_id, submitted FROM sessions
    """)
    rows = c.fetchall()
    conn.close()

    return jsonify(rows)

if __name__ == "__main__":
    socketio.run(app, debug=True)