import os
import re
import sqlite3
import requests
from flask import Flask, request, jsonify, render_template_string, session, redirect, url_for

app = Flask(__name__)
app.secret_key = os.environ.get("SESSION_SECRET", "change-this-secret-before-deploying")

DB_PATH = os.environ.get("DB_PATH", "votes.db")
VERIFY_TOKEN = os.environ.get("VERIFY_TOKEN", "")
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN", "")
PHONE_NUMBER_ID = os.environ.get("PHONE_NUMBER_ID", "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "change-me")
GRAPH_VERSION = os.environ.get("GRAPH_VERSION", "v23.0")

# Edit this list to change the candidates.
CANDIDATES = {
    1: "المتسابق الأول",
    2: "المتسابق الثاني",
    3: "المتسابق الثالث",
}

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS votes (
                phone TEXT PRIMARY KEY,
                candidate_id INTEGER NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)

def send_whatsapp(to, body):
    if not WHATSAPP_TOKEN or not PHONE_NUMBER_ID:
        app.logger.warning("WhatsApp credentials are not configured.")
        return
    url = f"https://graph.facebook.com/{GRAPH_VERSION}/{PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "text",
        "text": {"preview_url": False, "body": body},
    }
    response = requests.post(url, headers=headers, json=payload, timeout=20)
    response.raise_for_status()

def menu_text():
    lines = ["مرحباً بك في نظام التصويت.", "أرسل رقم المتسابق الذي تريد التصويت له:"]
    lines += [f"{number} - {name}" for number, name in CANDIDATES.items()]
    lines += ["يسمح بصوت واحد فقط لكل رقم واتساب."]
    return "\n".join(lines)

def parse_candidate(message):
    match = re.search(r"\d+", message or "")
    if not match:
        return None
    try:
        number = int(match.group())
    except ValueError:
        return None
    return number if number in CANDIDATES else None

@app.get("/")
def home():
    return "نظام التصويت يعمل. اربط Webhook من إعدادات WhatsApp Cloud API."

@app.get("/webhook")
def verify_webhook():
    mode = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token")
    challenge = request.args.get("hub.challenge")
    if mode == "subscribe" and token == VERIFY_TOKEN:
        return challenge or "", 200
    return "Verification failed", 403

@app.post("/webhook")
def receive_webhook():
    data = request.get_json(silent=True) or {}
    try:
        entries = data.get("entry", [])
        for entry in entries:
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for message in value.get("messages", []):
                    sender = message.get("from")
                    message_type = message.get("type")
                    if not sender or message_type != "text":
                        continue
                    body = message.get("text", {}).get("body", "").strip()

                    with db() as conn:
                        existing = conn.execute(
                            "SELECT candidate_id FROM votes WHERE phone = ?", (sender,)
                        ).fetchone()

                        if existing:
                            reply = "عذراً، لقد سبق لك التصويت، ولا يمكنك التصويت مرة أخرى."
                        else:
                            candidate_id = parse_candidate(body)
                            if candidate_id is None:
                                reply = menu_text()
                            else:
                                try:
                                    conn.execute(
                                        "INSERT INTO votes (phone, candidate_id) VALUES (?, ?)",
                                        (sender, candidate_id),
                                    )
                                    reply = f"تم تسجيل صوتك بنجاح للمتسابق: {CANDIDATES[candidate_id]}. شكراً لمشاركتك."
                                except sqlite3.IntegrityError:
                                    reply = "عذراً، لقد سبق لك التصويت، ولا يمكنك التصويت مرة أخرى."
                    send_whatsapp(sender, reply)
    except Exception:
        app.logger.exception("Webhook processing error")
    return jsonify({"status": "ok"}), 200

LOGIN_HTML = """
<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>دخول الإدارة</title>
<style>body{font-family:Arial;background:#f4f4f4;padding:25px}main{max-width:420px;margin:40px auto;background:white;padding:22px;border-radius:14px}
input,button{width:100%;padding:13px;margin-top:12px;font-size:17px}button{background:#176b45;color:white;border:0;border-radius:8px}</style>
<main><h2>لوحة إدارة التصويت</h2><form method="post"><label>كلمة مرور الإدارة</label>
<input type="password" name="password" required><button>دخول</button></form>{{error}}</main></html>
"""

ADMIN_HTML = """
<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>نتائج التصويت</title>
<style>body{font-family:Arial;background:#f4f4f4;padding:18px}main{max-width:800px;margin:auto;background:white;padding:20px;border-radius:14px}
table{width:100%;border-collapse:collapse}td,th{padding:12px;border-bottom:1px solid #ddd;text-align:right}.count{font-size:24px;font-weight:bold}</style>
<main><h2>نتائج التصويت</h2><p>إجمالي الأصوات: <span class="count">{{total}}</span></p>
<table><tr><th>المتسابق</th><th>عدد الأصوات</th></tr>
{% for name,count in results %}<tr><td>{{name}}</td><td>{{count}}</td></tr>{% endfor %}</table>
<p><a href="{{url_for('logout')}}">تسجيل الخروج</a></p></main></html>
"""

@app.route("/admin", methods=["GET", "POST"])
def admin():
    if not session.get("admin"):
        error = ""
        if request.method == "POST":
            if request.form.get("password") == ADMIN_PASSWORD:
                session["admin"] = True
                return redirect(url_for("admin"))
            error = "كلمة المرور غير صحيحة"
        return render_template_string(LOGIN_HTML, error=error)

    results = []
    total = 0
    with db() as conn:
        for candidate_id, name in CANDIDATES.items():
            count = conn.execute(
                "SELECT COUNT(*) AS n FROM votes WHERE candidate_id = ?", (candidate_id,)
            ).fetchone()["n"]
            results.append((name, count))
            total += count
    return render_template_string(ADMIN_HTML, results=results, total=total)

@app.get("/logout")
def logout():
    session.clear()
    return redirect(url_for("admin"))

init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
