
from flask import Flask, request, jsonify, render_template, render_template_string, redirect, url_for, flash, session
from flask_sqlalchemy import SQLAlchemy
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
import smtplib
from email.mime.text import MIMEText
import csv
from io import StringIO
from fuzzywuzzy import fuzz  # For fuzzy duplicate detection
import os
from dotenv import load_dotenv
load_dotenv()

# -----------------------------
# APP CONFIG
# -----------------------------
app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///internships.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.secret_key = os.environ.get('SECRET_KEY', 'your_secret_key_here')  # For sessions/flash messages

db = SQLAlchemy(app)

# -----------------------------
# DATABASE MODEL (Enhanced)
# -----------------------------
class Application(db.Model):
    __tablename__ = "application"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    college = db.Column(db.String(120))
    skills = db.Column(db.Text, nullable=False)  # Comma-separated skills
    preferred_role = db.Column(db.String(100), nullable=False)
    availability = db.Column(db.String(50), nullable=False)  # Added as required
    score = db.Column(db.Float, default=0.0)
    status = db.Column(db.String(50), default="pending")  # Options: pending, incomplete, duplicate, shortlisted, rejected
    submitted_at = db.Column(db.DateTime, default=db.func.now())

# Create tables safely
with app.app_context():
    db.create_all()

# -----------------------------
# EMAIL FUNCTION (Enhanced with config)
# -----------------------------
def send_email(to_email, subject, body):
    sender = os.environ.get('EMAIL_USER', 'your_email@gmail.com')
    password = os.environ.get('EMAIL_PASS', 'your_app_password')

    try:
        msg = MIMEText(body)
        msg["Subject"] = subject
        msg["From"] = sender
        msg["To"] = to_email

        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(sender, password)
            server.send_message(msg)

        print("Email sent to", to_email)
    except Exception as e:
        print("Email error:", e)

# -----------------------------
# BASIC AUTHENTICATION (Simple for dashboard access)
# -----------------------------
def login_required(f):
    def wrapper(*args, **kwargs):
        if not session.get('logged_in'):
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    wrapper.__name__ = f.__name__
    return wrapper

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        if username == 'admin' and password == 'password':  # Change to secure auth in production
            session['logged_in'] = True
            return redirect(url_for('dashboard'))
        flash('Invalid credentials')
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.pop('logged_in', None)
    return redirect(url_for('login'))

# -----------------------------
# SUBMIT APPLICATION FORM (New Web Form for Candidates)
# -----------------------------
@app.route('/submit', methods=['GET', 'POST'])
def submit_application():
    if request.method == 'POST':
        data = request.form
        required_fields = ["name", "email", "skills", "preferred_role", "availability"]

        # Incomplete validation
        for field in required_fields:
            if not data.get(field):
                flash(f"{field} is required")
                return redirect(url_for('submit_application'))

        # Duplicate check (exact email + fuzzy name)
        existing_email = Application.query.filter_by(email=data["email"]).first()
        if existing_email:
            flash("Duplicate application (email already exists)")
            return redirect(url_for('submit_application'))

        existing_name = Application.query.filter(Application.name.ilike(f"%{data['name']}%")).all()
        for app in existing_name:
            if fuzz.ratio(app.name.lower(), data["name"].lower()) > 80:
                flash("Potential duplicate application (similar name)")
                return redirect(url_for('submit_application'))

        new_app = Application(
            name=data["name"],
            email=data["email"],
            college=data.get("college", ""),
            skills=data["skills"],
            preferred_role=data["preferred_role"],
            availability=data["availability"]
        )

        db.session.add(new_app)
        db.session.commit()
        flash("Application submitted successfully!")
        return redirect(url_for('submit_application'))

    return render_template('submit.html')

# -----------------------------
# APPLY ROUTE (Enhanced with fuzzy duplicates and better validation)
# -----------------------------
@app.route("/apply", methods=["POST"])
def apply():
    data = request.get_json()

    required_fields = ["name", "email", "skills", "preferred_role", "availability"]

    # Incomplete validation
    for field in required_fields:
        if not data.get(field):
            return jsonify({"error": f"{field} is required"}), 400

    # Duplicate check (exact email + fuzzy name)
    existing_email = Application.query.filter_by(email=data["email"]).first()
    if existing_email:
        return jsonify({"error": "Duplicate application (email already exists)"}), 400

    # Fuzzy duplicate on name (threshold 80%)
    existing_name = Application.query.filter(Application.name.ilike(f"%{data['name']}%")).all()
    for app in existing_name:
        if fuzz.ratio(app.name.lower(), data["name"].lower()) > 80:
            return jsonify({"error": "Potential duplicate application (similar name)"}), 400

    new_app = Application(
        name=data["name"],
        email=data["email"],
        college=data.get("college", ""),
        skills=data["skills"],
        preferred_role=data["preferred_role"],
        availability=data["availability"]
    )

    db.session.add(new_app)
    db.session.commit()

    return jsonify({"message": "Application submitted successfully"})

# -----------------------------
# RANKING ROUTE (Enhanced with availability filter and notifications)
# -----------------------------
@app.route("/rank", methods=["POST"])
def rank():
    data = request.get_json()
    required_skills = data.get("required_skills")
    role = data.get("role")
    preferred_availability = data.get("availability")  # New: filter by availability

    if not required_skills or not role:
        return jsonify({"error": "required_skills and role required"}), 400

    # Filter candidates by role and availability
    query = Application.query.filter_by(preferred_role=role, status="pending")
    if preferred_availability:
        query = query.filter_by(availability=preferred_availability)
    candidates = query.all()

    if not candidates:
        return jsonify({"message": "No candidates found matching criteria"})

    skill_texts = [c.skills for c in candidates]
    skill_texts.append(required_skills)

    vectorizer = TfidfVectorizer()
    tfidf_matrix = vectorizer.fit_transform(skill_texts)

    similarity_scores = cosine_similarity(tfidf_matrix[-1], tfidf_matrix[:-1])[0]

    shortlisted = []
    for i, candidate in enumerate(candidates):
        candidate.score = float(similarity_scores[i])
        if candidate.score > 0.3:  # Adjusted threshold
            candidate.status = "shortlisted"
            shortlisted.append(candidate)
        else:
            candidate.status = "rejected"

    db.session.commit()

    # Send emails to shortlisted candidates
    for candidate in shortlisted:
        send_email(
            candidate.email,
            "Internship Shortlist Notification",
            f"Congratulations {candidate.name}, you've been shortlisted for {role}!"
        )

    return jsonify({"message": "Ranking completed and notifications sent"})

# -----------------------------
# DASHBOARD (Updated to use templates with pagination and flash messages)
# -----------------------------
@app.route("/dashboard")
@login_required
def dashboard():
    page = request.args.get('page', 1, type=int)
    per_page = 10  # Show 10 applications per page
    status_filter = request.args.get('status', 'all')
    role_filter = request.args.get('role', 'all')

    query = Application.query
    if status_filter != 'all':
        query = query.filter_by(status=status_filter)
    if role_filter != 'all':
        query = query.filter_by(preferred_role=role_filter)

    applications = query.order_by(Application.score.desc()).paginate(page=page, per_page=per_page, error_out=False)

    # Get unique roles for filter dropdown
    roles = db.session.query(Application.preferred_role).distinct().all()
    roles = [r[0] for r in roles]

    return render_template('dashboard.html', applications=applications, roles=roles, status_filter=status_filter, role_filter=role_filter)

# -----------------------------
# UPDATE STATUS ROUTE
# -----------------------------
@app.route("/update_status/<int:app_id>/<new_status>")
@login_required
def update_status(app_id, new_status):
    app = Application.query.get_or_404(app_id)
    app.status = new_status
    db.session.commit()
    flash(f"Status updated to {new_status}")
    return redirect(url_for('dashboard'))

# -----------------------------
# DELETE APPLICATION ROUTE
# -----------------------------
@app.route("/delete/<int:app_id>")
@login_required
def delete_app(app_id):
    app = Application.query.get_or_404(app_id)
    db.session.delete(app)
    db.session.commit()
    flash("Application deleted")
    return redirect(url_for('dashboard'))

# -----------------------------
# EXPORT SHORTLISTED TO CSV
# -----------------------------
@app.route("/export_shortlisted")
@login_required
def export_shortlisted():
    applications = Application.query.filter_by(status="shortlisted").all()
    si = StringIO()
    writer = csv.writer(si)
    writer.writerow(['Name', 'Email', 'College', 'Skills', 'Preferred Role', 'Availability', 'Score'])
    for app in applications:
        writer.writerow([app.name, app.email, app.college, app.skills, app.preferred_role, app.availability, app.score])
    output = si.getvalue()
    si.close()
    return output, 200, {'Content-Type': 'text/csv', 'Content-Disposition': 'attachment; filename=shortlisted.csv'}

# -----------------------------
# ROOT ROUTE (Added to redirect to dashboard)
# -----------------------------
@app.route("/")
def home():
    return redirect(url_for('dashboard'))

# -----------------------------
# RUN APP
# -----------------------------
if __name__ == "__main__":
    app.run(debug=True)