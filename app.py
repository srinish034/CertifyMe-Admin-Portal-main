import os
import sqlite3
import uuid
import hashlib
import secrets
from datetime import datetime, timedelta
from functools import wraps

from flask import (
    Flask, request, jsonify, session,
    send_from_directory, redirect
)
from flask_cors import CORS
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__, static_folder='sky', static_url_path='')
app.secret_key = secrets.token_hex(32)
CORS(app, supports_credentials=True)

app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)

DATABASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'admin_portal.db')




def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS admins (
            id TEXT PRIMARY KEY,
            full_name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS password_resets (
            id TEXT PRIMARY KEY,
            admin_id TEXT NOT NULL,
            token TEXT UNIQUE NOT NULL,
            expires_at TEXT NOT NULL,
            used INTEGER DEFAULT 0,
            FOREIGN KEY (admin_id) REFERENCES admins(id)
        );

        CREATE TABLE IF NOT EXISTS opportunities (
            id TEXT PRIMARY KEY,
            admin_id TEXT NOT NULL,
            name TEXT NOT NULL,
            duration TEXT NOT NULL,
            start_date TEXT NOT NULL,
            description TEXT NOT NULL,
            skills TEXT NOT NULL,
            category TEXT NOT NULL,
            future_opportunities TEXT NOT NULL,
            max_applicants INTEGER,
            created_at TEXT NOT NULL,
            FOREIGN KEY (admin_id) REFERENCES admins(id)
        );
    """)
    conn.commit()
    conn.close()


init_db()



#  AUTH DECORATOR


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'admin_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401
        return f(*args, **kwargs)
    return decorated



#  SERVE FRONTEND


@app.route('/')
def index():
    return send_from_directory('sky', 'admin.html')



#  AUTH ROUTES


@app.route('/api/auth/signup', methods=['POST'])
def signup():
    data = request.get_json()
    full_name = (data.get('full_name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    password = data.get('password') or ''
    confirm_password = data.get('confirm_password') or ''

    if not full_name or not email or not password or not confirm_password:
        return jsonify({'error': 'All fields are required'}), 400

    if '@' not in email or '.' not in email.split('@')[-1]:
        return jsonify({'error': 'Please enter a valid email address'}), 400

    if len(password) < 8:
        return jsonify({'error': 'Password must be at least 8 characters'}), 400

    if password != confirm_password:
        return jsonify({'error': 'Passwords do not match'}), 400

    conn = get_db()
    existing = conn.execute('SELECT id FROM admins WHERE email = ?', (email,)).fetchone()
    if existing:
        conn.close()
        return jsonify({'error': 'An account with this email already exists'}), 409

    admin_id = str(uuid.uuid4())
    password_hash = generate_password_hash(password)
    now = datetime.utcnow().isoformat()

    conn.execute(
        'INSERT INTO admins (id, full_name, email, password_hash, created_at) VALUES (?, ?, ?, ?, ?)',
        (admin_id, full_name, email, password_hash, now)
    )
    conn.commit()
    conn.close()

    return jsonify({'message': 'Account created successfully!'}), 201


@app.route('/api/auth/login', methods=['POST'])
def login():
    data = request.get_json()
    email = (data.get('email') or '').strip().lower()
    password = data.get('password') or ''
    remember_me = data.get('remember_me', False)

    if not email or not password:
        return jsonify({'error': 'Invalid email or password'}), 401

    conn = get_db()
    admin = conn.execute('SELECT * FROM admins WHERE email = ?', (email,)).fetchone()
    conn.close()

    if not admin or not check_password_hash(admin['password_hash'], password):
        return jsonify({'error': 'Invalid email or password'}), 401

    session.permanent = bool(remember_me)
    session['admin_id'] = admin['id']
    session['admin_email'] = admin['email']
    session['admin_name'] = admin['full_name']

    return jsonify({
        'message': 'Login successful! Redirecting...',
        'admin': {
            'id': admin['id'],
            'full_name': admin['full_name'],
            'email': admin['email']
        }
    }), 200


@app.route('/api/auth/logout', methods=['POST'])
def logout():
    session.clear()
    return jsonify({'message': 'Signed out successfully'}), 200


@app.route('/api/auth/me', methods=['GET'])
@login_required
def get_current_user():
    conn = get_db()
    admin = conn.execute('SELECT id, full_name, email FROM admins WHERE id = ?',
                         (session['admin_id'],)).fetchone()
    conn.close()
    if not admin:
        session.clear()
        return jsonify({'error': 'User not found'}), 401
    return jsonify({
        'id': admin['id'],
        'full_name': admin['full_name'],
        'email': admin['email']
    }), 200


@app.route('/api/auth/forgot-password', methods=['POST'])
def forgot_password():
    data = request.get_json()
    email = (data.get('email') or '').strip().lower()

    success_msg = 'If this email is registered, a reset link has been sent.'

    if not email:
        return jsonify({'message': success_msg}), 200

    conn = get_db()
    admin = conn.execute('SELECT id FROM admins WHERE email = ?', (email,)).fetchone()

    if admin:
        token = secrets.token_urlsafe(48)
        expires_at = (datetime.utcnow() + timedelta(hours=1)).isoformat()
        reset_id = str(uuid.uuid4())

        conn.execute(
            'INSERT INTO password_resets (id, admin_id, token, expires_at) VALUES (?, ?, ?, ?)',
            (reset_id, admin['id'], token, expires_at)
        )
        conn.commit()

        reset_link = f"{request.host_url}reset-password?token={token}"
        print(f"[PASSWORD RESET] Link for {email}: {reset_link}")

    conn.close()
    return jsonify({'message': success_msg}), 200


@app.route('/api/auth/reset-password', methods=['POST'])
def reset_password():
    data = request.get_json()
    token = (data.get('token') or '').strip()
    new_password = data.get('new_password') or ''

    if not token or not new_password:
        return jsonify({'error': 'Token and new password are required'}), 400

    if len(new_password) < 8:
        return jsonify({'error': 'Password must be at least 8 characters'}), 400

    conn = get_db()
    reset_row = conn.execute(
        'SELECT * FROM password_resets WHERE token = ? AND used = 0', (token,)
    ).fetchone()

    if not reset_row:
        conn.close()
        return jsonify({'error': 'Invalid or already used reset link'}), 400

    if datetime.utcnow() > datetime.fromisoformat(reset_row['expires_at']):
        conn.execute('UPDATE password_resets SET used = 1 WHERE id = ?', (reset_row['id'],))
        conn.commit()
        conn.close()
        return jsonify({'error': 'This reset link has expired. Please request a new one.'}), 400

    password_hash = generate_password_hash(new_password)
    conn.execute('UPDATE admins SET password_hash = ? WHERE id = ?',
                 (password_hash, reset_row['admin_id']))
    conn.execute('UPDATE password_resets SET used = 1 WHERE id = ?', (reset_row['id'],))
    conn.commit()
    conn.close()

    return jsonify({'message': 'Password reset successfully! You can now log in.'}), 200




@app.route('/api/opportunities', methods=['GET'])
@login_required
def get_opportunities():
    conn = get_db()
    rows = conn.execute(
        'SELECT * FROM opportunities WHERE admin_id = ? ORDER BY created_at DESC',
        (session['admin_id'],)
    ).fetchall()
    conn.close()

    opportunities = []
    for row in rows:
        opportunities.append({
            'id': row['id'],
            'name': row['name'],
            'duration': row['duration'],
            'start_date': row['start_date'],
            'description': row['description'],
            'skills': row['skills'].split(','),
            'category': row['category'],
            'future_opportunities': row['future_opportunities'],
            'max_applicants': row['max_applicants'],
            'created_at': row['created_at']
        })

    return jsonify(opportunities), 200


@app.route('/api/opportunities', methods=['POST'])
@login_required
def create_opportunity():
    data = request.get_json()

    name = (data.get('name') or '').strip()
    duration = (data.get('duration') or '').strip()
    start_date = (data.get('start_date') or '').strip()
    description = (data.get('description') or '').strip()
    skills_raw = (data.get('skills') or '').strip()
    category = (data.get('category') or '').strip()
    future_opportunities = (data.get('future_opportunities') or '').strip()
    max_applicants = data.get('max_applicants')

    if not all([name, duration, start_date, description, skills_raw, category, future_opportunities]):
        return jsonify({'error': 'Please fill all required fields'}), 400

    skills = ','.join([s.strip() for s in skills_raw.split(',') if s.strip()])
    opp_id = str(uuid.uuid4())
    now = datetime.utcnow().isoformat()

    max_app_val = None
    if max_applicants is not None and str(max_applicants).strip():
        try:
            max_app_val = int(max_applicants)
        except (ValueError, TypeError):
            pass

    conn = get_db()
    conn.execute(
        '''INSERT INTO opportunities
           (id, admin_id, name, duration, start_date, description, skills, category,
            future_opportunities, max_applicants, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        (opp_id, session['admin_id'], name, duration, start_date, description,
         skills, category, future_opportunities, max_app_val, now)
    )
    conn.commit()
    conn.close()

    return jsonify({
        'message': 'Opportunity created successfully!',
        'opportunity': {
            'id': opp_id,
            'name': name,
            'duration': duration,
            'start_date': start_date,
            'description': description,
            'skills': skills.split(','),
            'category': category,
            'future_opportunities': future_opportunities,
            'max_applicants': max_app_val,
            'created_at': now
        }
    }), 201


@app.route('/api/opportunities/<opp_id>', methods=['GET'])
@login_required
def get_opportunity(opp_id):
    conn = get_db()
    row = conn.execute(
        'SELECT * FROM opportunities WHERE id = ? AND admin_id = ?',
        (opp_id, session['admin_id'])
    ).fetchone()
    conn.close()

    if not row:
        return jsonify({'error': 'Opportunity not found'}), 404

    return jsonify({
        'id': row['id'],
        'name': row['name'],
        'duration': row['duration'],
        'start_date': row['start_date'],
        'description': row['description'],
        'skills': row['skills'].split(','),
        'category': row['category'],
        'future_opportunities': row['future_opportunities'],
        'max_applicants': row['max_applicants'],
        'created_at': row['created_at']
    }), 200


@app.route('/api/opportunities/<opp_id>', methods=['PUT'])
@login_required
def update_opportunity(opp_id):
    conn = get_db()
    existing = conn.execute(
        'SELECT * FROM opportunities WHERE id = ? AND admin_id = ?',
        (opp_id, session['admin_id'])
    ).fetchone()

    if not existing:
        conn.close()
        return jsonify({'error': 'Opportunity not found'}), 404

    data = request.get_json()

    name = (data.get('name') or '').strip()
    duration = (data.get('duration') or '').strip()
    start_date = (data.get('start_date') or '').strip()
    description = (data.get('description') or '').strip()
    skills_raw = (data.get('skills') or '').strip()
    category = (data.get('category') or '').strip()
    future_opportunities = (data.get('future_opportunities') or '').strip()
    max_applicants = data.get('max_applicants')

    if not all([name, duration, start_date, description, skills_raw, category, future_opportunities]):
        conn.close()
        return jsonify({'error': 'Please fill all required fields'}), 400

    skills = ','.join([s.strip() for s in skills_raw.split(',') if s.strip()])

    max_app_val = None
    if max_applicants is not None and str(max_applicants).strip():
        try:
            max_app_val = int(max_applicants)
        except (ValueError, TypeError):
            pass

    conn.execute(
        '''UPDATE opportunities SET
           name=?, duration=?, start_date=?, description=?, skills=?, category=?,
           future_opportunities=?, max_applicants=?
           WHERE id=? AND admin_id=?''',
        (name, duration, start_date, description, skills, category,
         future_opportunities, max_app_val, opp_id, session['admin_id'])
    )
    conn.commit()
    conn.close()

    return jsonify({
        'message': 'Opportunity updated successfully!',
        'opportunity': {
            'id': opp_id,
            'name': name,
            'duration': duration,
            'start_date': start_date,
            'description': description,
            'skills': skills.split(','),
            'category': category,
            'future_opportunities': future_opportunities,
            'max_applicants': max_app_val
        }
    }), 200


@app.route('/api/opportunities/<opp_id>', methods=['DELETE'])
@login_required
def delete_opportunity(opp_id):
    conn = get_db()
    existing = conn.execute(
        'SELECT id FROM opportunities WHERE id = ? AND admin_id = ?',
        (opp_id, session['admin_id'])
    ).fetchone()

    if not existing:
        conn.close()
        return jsonify({'error': 'Opportunity not found'}), 404

    conn.execute('DELETE FROM opportunities WHERE id = ? AND admin_id = ?',
                 (opp_id, session['admin_id']))
    conn.commit()
    conn.close()

    return jsonify({'message': 'Opportunity deleted successfully!'}), 200


if __name__ == '__main__':
    print("Admin Portal running at http://localhost:5000")
    app.run(debug=True, port=5000)
