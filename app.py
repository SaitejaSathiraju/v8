## Removed duplicate imports and app definition. The correct app = Flask(__name__) and imports are below.
import os
import uuid
import json
from io import BytesIO
from flask import Flask, request, render_template_string, redirect, url_for, session, flash, send_file, abort
import mysql.connector
import face_recognition
import numpy as np

app = Flask(__name__)
app.secret_key = 'your-secret-key'

DB_CONFIG = {
    'host': 'localhost',
    'user': 'root',
    'password': 'admin',
    'database': 'face_recognition_db',
}

ADMIN_USERNAME = 'admin'
ADMIN_PASSWORD = 'admin'
ALLOWED_EXTENSIONS = {'jpg', 'jpeg', 'png'}

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def get_db_connection():
    return mysql.connector.connect(**DB_CONFIG)

def save_photo(filename, original_name, image_bytes, user_id):
    con = get_db_connection()
    cursor = con.cursor()
    file_size = len(image_bytes)
    cursor.execute(
        "INSERT INTO photos (filename, original_name, file_data, file_size, user_id) VALUES (%s, %s, %s, %s, %s)",
        (filename, original_name, image_bytes, file_size, user_id)
    )
    photo_id = cursor.lastrowid
    con.commit()
    cursor.close()
    con.close()
    return photo_id

def save_face_encoding(photo_id, encoding_data, filename, employee_allocated, bulk_processed):
    con = get_db_connection()
    cursor = con.cursor()
    encoding_json = json.dumps(encoding_data.tolist())
    cursor.execute(
        "INSERT INTO face_encodings (photo_id, encoding_data, face_location, confidence_score, filename, employee_allocated, bulk_processed) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (photo_id, encoding_json, "", 1.0, filename, employee_allocated, bulk_processed)
    )
    con.commit()
    cursor.close()
    con.close()

def user_exists(username):
    con = get_db_connection()
    cursor = con.cursor()
    cursor.execute("SELECT id FROM users WHERE username=%s", (username,))
    row = cursor.fetchone()
    cursor.close()
    con.close()
    return row is not None

def add_user(username, password):
    con = get_db_connection()
    cursor = con.cursor()
    try:
        cursor.execute(
            "INSERT INTO users (username, password) VALUES (%s,%s)", (username, password)
        )
        con.commit()
    except mysql.connector.IntegrityError:
        cursor.close()
        con.close()
        return False
    cursor.close()
    con.close()
    return True

def get_employee_face_encodings():
    con = get_db_connection()
    cursor = con.cursor()
    cursor.execute("SELECT encoding_data, filename FROM face_encodings WHERE employee_allocated=TRUE;")
    rows = cursor.fetchall()
    cursor.close()
    con.close()
    encodings = {}
    for enc_data_json, fname in rows:
        arr = np.array(json.loads(enc_data_json))
        encodings.setdefault(fname, []).append(arr)
    return encodings

def get_matched_images_for_employee(filename_prefix):
    # Find all event photos (from photos table) that are matched to this employee
    con = get_db_connection()
    cursor = con.cursor()
    cursor.execute("""
        SELECT p.id, p.filename
        FROM photos p
        JOIN face_encodings f ON p.id = f.photo_id
        WHERE f.bulk_processed=TRUE AND f.filename=%s
    """, (filename_prefix,))
    rows = cursor.fetchall()
    cursor.close()
    con.close()
    return rows

@app.route("/")
def index():
    if "username" in session:
        if session["username"] == ADMIN_USERNAME:
            return redirect(url_for("admin_dashboard"))
        else:
            return redirect(url_for("employee_dashboard"))
    return redirect(url_for("login"))

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username")
        password = request.form.get("password")
        if username == ADMIN_USERNAME and password == ADMIN_PASSWORD:
            session["username"] = ADMIN_USERNAME
            return redirect(url_for("admin_dashboard"))
        con = get_db_connection()
        cursor = con.cursor()
        cursor.execute("SELECT password FROM users WHERE username=%s", (username,))
        row = cursor.fetchone()
        cursor.close()
        con.close()
        if row and row[0] == password:
            session["username"] = username
            return redirect(url_for("employee_dashboard"))
        flash("Invalid credentials")
    return render_template_string(
        """
    <h2>Login</h2>
    {% with messages = get_flashed_messages() %}
      {% if messages %}
        <ul style="color:red;">{% for m in messages %}<li>{{m}}</li>{% endfor %}</ul>
      {% endif %}
    {% endwith %}
    <form method="post">
      Username: <input name="username" required><br>
      Password: <input name="password" type="password" required><br>
      <input type="submit" value="Login">
    </form>
    """
    )

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/admin", methods=["GET", "POST"])
def admin_dashboard():
    if "username" not in session or session["username"] != ADMIN_USERNAME:
        return redirect(url_for("login"))
    if request.method == "POST":
        # Employee photo upload - filename format: username_password.jpg or username.jpg
        if "emp_photo" in request.files:
            emp_photo = request.files["emp_photo"]
            if not emp_photo or not allowed_file(emp_photo.filename):
                flash("Invalid file or type")
                return redirect(url_for("admin_dashboard"))
            base_name = os.path.splitext(emp_photo.filename)[0]
            if "_" in base_name:
                emp_username, emp_password = base_name.split("_", 1)
            else:
                emp_username = emp_password = base_name
            filename = emp_photo.filename
            image_bytes = emp_photo.read()
            # Ensure user exists before inserting photo
            con = get_db_connection()
            cursor = con.cursor()
            cursor.execute("SELECT id FROM users WHERE username=%s", (emp_username,))
            user_row = cursor.fetchone()
            if not user_row:
                cursor.execute(
                    "INSERT INTO users (username, password) VALUES (%s, %s)",
                    (emp_username, emp_password)
                )
                con.commit()
                cursor.execute("SELECT id FROM users WHERE username=%s", (emp_username,))
                user_row = cursor.fetchone()
            user_id = user_row[0]
            cursor.close()
            con.close()
            # Also save as profile image for the user
            con = get_db_connection()
            cursor = con.cursor()
            cursor.execute("UPDATE users SET employee_image=%s, image_filename=%s WHERE id=%s", (image_bytes, filename, user_id))
            con.commit()
            cursor.close()
            con.close()
            photo_id = save_photo(filename, filename, image_bytes, user_id)
            img = face_recognition.load_image_file(BytesIO(image_bytes))
            encodings = face_recognition.face_encodings(img)
            if not encodings:
                flash("No faces found in employee photo")
                return redirect(url_for("admin_dashboard"))
            for enc in encodings:
                save_face_encoding(photo_id, enc, filename, employee_allocated=True, bulk_processed=False)
            flash(f"Employee '{emp_username}' uploaded successfully from file '{filename}'.")
            return redirect(url_for("admin_dashboard"))
        # Bulk event photos upload section
        elif "event_photos" in request.files:
            files = request.files.getlist("event_photos")
            employee_encodings_dict = get_employee_face_encodings()
            all_employee_encs = []
            for emp_fn, enc_list in employee_encodings_dict.items():
                for enc in enc_list:
                    all_employee_encs.append((emp_fn, enc))
            if not all_employee_encs:
                flash("No employee face encodings to match against")
                return redirect(url_for("admin_dashboard"))
            # Get admin user id if present, else use None (NULL)
            con = get_db_connection()
            cursor = con.cursor()
            cursor.execute("SELECT id FROM users WHERE username=%s", (ADMIN_USERNAME,))
            admin_row = cursor.fetchone()
            if admin_row:
                admin_user_id = admin_row[0]
            else:
                admin_user_id = None
            cursor.close()
            con.close()
            matches_found = 0
            for file in files:
                if not file or not allowed_file(file.filename):
                    continue
                image_bytes = file.read()
                query_img = face_recognition.load_image_file(BytesIO(image_bytes))
                query_encodings = face_recognition.face_encodings(query_img)
                if not query_encodings:
                    continue
                query_encoding = query_encodings[0]
                # Save event photo in photos DB
                con = get_db_connection()
                cursor = con.cursor()
                filename = file.filename
                file_size = len(image_bytes)
                cursor.execute("INSERT INTO photos (filename, original_name, file_data, file_size, user_id) VALUES (%s, %s, %s, %s, %s)",
                               (filename, filename, image_bytes, file_size, admin_user_id))
                event_photo_id = cursor.lastrowid
                con.commit()
                cursor.close()
                con.close()
                for emp_fn, emp_enc in all_employee_encs:
                    dist = face_recognition.face_distance([query_encoding], emp_enc)[0]
                    if dist <= 0.35:
                        save_face_encoding(event_photo_id, query_encoding, emp_fn, True, True)
                        matches_found += 1
                        break
                    elif 0.35 < dist <= 0.5:
                        save_face_encoding(event_photo_id, query_encoding, emp_fn, False, True)
                        matches_found += 1
                        break
            flash(f"Processed event photos with {matches_found} matches found.")
            return redirect(url_for("admin_dashboard"))
    return render_template_string(
        '''
        <!DOCTYPE html>
        <html lang="en">
        <head>
            <meta charset="UTF-8">
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <title>Admin Panel</title>
            <script src="https://cdn.tailwindcss.com"></script>
            <style>
                .progress-bar {
                    transition: width 0.3s;
                }
                .spinner {
                    border: 4px solid #e5e7eb;
                    border-top: 4px solid #10b981;
                    border-radius: 50%;
                    width: 32px;
                    height: 32px;
                    animation: spin 1s linear infinite;
                    margin: 0 auto;
                }
                @keyframes spin {
                    0% { transform: rotate(0deg); }
                    100% { transform: rotate(360deg); }
                }
            </style>
        </head>
        <body class="bg-gradient-to-br from-blue-50 to-gray-100 min-h-screen flex flex-col items-center justify-start py-8">
            <div class="w-full max-w-3xl bg-white rounded-2xl shadow-2xl p-10 mt-10">
                <div class="flex flex-col items-center mb-8">
                    <h2 class="text-4xl font-extrabold mb-2 text-blue-800 tracking-tight">Admin Panel</h2>
                    <a href="{{ url_for('logout') }}" class="text-sm text-red-500 hover:underline mb-4">Logout</a>
                </div>
                <div class="mb-10">
                    <h3 class="text-xl font-semibold mb-4 text-blue-700">Upload Employee Photo</h3>
                    <form method="post" enctype="multipart/form-data" class="flex flex-col gap-4 bg-blue-50 rounded-xl p-6 shadow">
                        <label class="font-medium">Photo:
                            <input type="file" name="emp_photo" accept=".jpg,.jpeg,.png" required class="ml-2 border rounded px-2 py-1" />
                        </label>
                        <button type="submit" class="px-6 py-2 bg-blue-700 text-white font-semibold rounded shadow hover:bg-blue-800 transition-all w-fit self-end">Upload Employee</button>
                    </form>
                </div>
                <hr class="my-8" />
                <div class="mb-10">
                    <h3 class="text-xl font-semibold mb-4 text-green-700">Upload Event Photos (bulk or folder)</h3>
                    <form id="event-upload-form" method="post" enctype="multipart/form-data" class="flex flex-col gap-4 bg-green-50 rounded-xl p-6 shadow">
                        <input type="file" name="event_photos" accept=".jpg,.jpeg,.png" multiple webkitdirectory directory class="border rounded px-2 py-1" />
                        <span class="text-xs text-gray-500">You can select multiple files or a folder (folder upload supported in Chrome/Edge).</span>
                        <button type="submit" class="px-6 py-2 bg-green-700 text-white font-semibold rounded shadow hover:bg-green-800 transition-all w-fit self-end">Upload Event Photos</button>
                        <div id="progress-container" class="w-full mt-4 hidden">
                            <div class="w-full bg-gray-200 rounded-full h-4">
                                <div id="progress-bar" class="progress-bar bg-green-500 h-4 rounded-full text-xs text-white flex items-center justify-center" style="width: 0%">0%</div>
                            </div>
                            <div id="progress-text" class="text-center text-sm text-gray-600 mt-2 flex items-center justify-center gap-2">
                                <span id="spinner" class="spinner hidden"></span>
                                <span id="progress-label">Processing...</span>
                            </div>
                        </div>
                    </form>
                </div>
                {% with messages = get_flashed_messages() %}
                  {% if messages %}
                    <ul class="mt-6 text-green-700 font-semibold">{% for m in messages %}
                      <li>{{m}}</li>
                    {% endfor %}</ul>
                  {% endif %}
                {% endwith %}
            </div>
            <script>
                // Progress bar for event photo upload
                const eventForm = document.getElementById('event-upload-form');
                if (eventForm) {
                    eventForm.addEventListener('submit', function(e) {
                        const progressContainer = document.getElementById('progress-container');
                        const progressBar = document.getElementById('progress-bar');
                        const spinner = document.getElementById('spinner');
                        const progressLabel = document.getElementById('progress-label');
                        progressContainer.classList.remove('hidden');
                        progressBar.style.width = '0%';
                        progressBar.textContent = '0%';
                        spinner.classList.remove('hidden');
                        progressLabel.textContent = 'Uploading...';
                        // Simulate upload progress
                        let percent = 0;
                        const interval = setInterval(() => {
                            percent += Math.floor(Math.random() * 10) + 7;
                            if (percent > 100) percent = 100;
                            progressBar.style.width = percent + '%';
                            progressBar.textContent = percent + '%';
                            if (percent >= 100) {
                                clearInterval(interval);
                                // Show spinner and processing message until page reloads
                                progressLabel.textContent = 'Processing on server...';
                                spinner.classList.remove('hidden');
                            }
                        }, 250);
                        // Prevent double submit
                        eventForm.querySelector('button[type="submit"]').disabled = true;
                    });
                    // On page load, if progress bar is visible, reset it
                    window.addEventListener('pageshow', function() {
                        const progressContainer = document.getElementById('progress-container');
                        const progressBar = document.getElementById('progress-bar');
                        const spinner = document.getElementById('spinner');
                        const progressLabel = document.getElementById('progress-label');
                        if (progressContainer && !progressContainer.classList.contains('hidden')) {
                            progressBar.style.width = '0%';
                            progressBar.textContent = '0%';
                            spinner.classList.add('hidden');
                            progressLabel.textContent = '';
                            eventForm.querySelector('button[type="submit"]').disabled = false;
                        }
                    });
                }
            </script>
        </body>
        </html>
        '''
    )

@app.route("/employee", methods=["GET", "POST"])
def employee_dashboard():
    if "username" not in session or session["username"] == ADMIN_USERNAME:
        return redirect(url_for("login"))
    username = session["username"]
    profile_img_url = url_for('profile_image', username=username)
    matched_photos = []
    doubtful_photos = []
    password_message = None
    # Handle password change
    # Track all seen event photo IDs and filenames to avoid duplicates
    seen_photo_ids = set()
    seen_filenames = set()
    if request.method == 'POST':
        if request.form.get('action') == 'change_password':
            current_password = request.form.get('current_password', '')
            new_password = request.form.get('new_password', '')
            confirm_password = request.form.get('confirm_password', '')
            con = get_db_connection()
            cursor = con.cursor()
            cursor.execute("SELECT password FROM users WHERE username=%s", (username,))
            row = cursor.fetchone()
            if not row or row[0] != current_password:
                password_message = ('Current password is incorrect.', 'red')
            elif not new_password or new_password != confirm_password:
                password_message = ('New passwords do not match.', 'red')
            else:
                cursor.execute("UPDATE users SET password=%s WHERE username=%s", (new_password, username))
                con.commit()
                password_message = ('Password changed successfully!', 'green')
            cursor.close()
            con.close()
        elif request.form.get('action') == 'search_photos':
            filename_prefix = f"{username}.jpg"
            # Get all event photos and their encodings
            con = get_db_connection()
            cursor = con.cursor()
            cursor.execute("SELECT p.id, p.filename, f.encoding_data FROM photos p JOIN face_encodings f ON p.id = f.photo_id WHERE f.bulk_processed=TRUE")
            event_rows = cursor.fetchall()
            cursor.close()
            con.close()
            # Get employee encodings
            emp_encodings = []
            con = get_db_connection()
            cursor = con.cursor()
            cursor.execute("SELECT encoding_data FROM face_encodings WHERE employee_allocated=TRUE AND filename=%s", (filename_prefix,))
            for (enc_data_json,) in cursor.fetchall():
                emp_encodings.append(np.array(json.loads(enc_data_json)))
            cursor.close()
            con.close()
            import os
            for photo_id, fname, enc_data_json in event_rows:
                base_fname = os.path.basename(fname)
                if base_fname in seen_filenames:
                    continue  # skip duplicates by filename
                event_encoding = np.array(json.loads(enc_data_json))
                found = False
                for emp_enc in emp_encodings:
                    dist = float(face_recognition.face_distance([emp_enc], event_encoding)[0])
                    if dist <= 0.35:
                        matched_photos.append({'url': url_for('get_image', photo_id=photo_id), 'filename': base_fname, 'distance': dist})
                        seen_filenames.add(base_fname)
                        found = True
                        break
                    elif 0.35 < dist <= 0.5:
                        doubtful_photos.append({'url': url_for('get_image', photo_id=photo_id), 'filename': base_fname, 'distance': dist})
                        seen_filenames.add(base_fname)
                        found = True
                        break
                if found:
                    continue
    return render_template_string(
        '''
        <!DOCTYPE html>
        <html lang="en">
        <head>
            <meta charset="UTF-8">
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <title>Employee Dashboard</title>
            <script src="https://cdn.tailwindcss.com"></script>
            <style>
                /* Ensure all photo cards are the same height */
                .photo-card {
                    display: flex;
                    flex-direction: column;
                    align-items: center;
                    height: 100%;
                }
                .photo-img {
                    width: 100%;
                    max-width: 420px;
                    height: 340px;
                    object-fit: contain;
                    background: #fff;
                    border-radius: 1rem;
                    box-shadow: 0 2px 8px 0 rgba(0,0,0,0.08);
                }
                .photo-filename {
                    margin-top: 0.5rem;
                    font-size: 0.95rem;
                    color: #4b5563;
                    word-break: break-all;
                    min-height: 1.5em;
                }
            </style>
        </head>
        <body class="bg-gradient-to-br from-blue-50 to-gray-100 min-h-screen flex flex-col items-center justify-start py-8">
            <div class="w-full max-w-5xl bg-white rounded-2xl shadow-2xl p-10 mt-10">
                <div class="flex flex-col items-center mb-8">
                    <h2 class="text-4xl font-extrabold mb-2 text-blue-800 tracking-tight">Employee Dashboard</h2>
                    <p class="text-lg mb-4">👋 Greetings, <span class="font-semibold text-green-700">{{ username }}</span>!</p>
                    <a href="{{ url_for('logout') }}" class="text-sm text-red-500 hover:underline mb-4">Logout</a>
                    <img src="{{ profile_img_url }}" alt="Your Picture" class="w-44 h-44 rounded-full border-4 border-blue-400 shadow-lg object-contain bg-gray-50 mb-6"/>
                </div>
                <div class="flex flex-col md:flex-row gap-8 mb-8 w-full justify-center">
                    <form method="post" class="flex flex-col items-center bg-blue-50 rounded-xl p-6 shadow w-full md:w-1/2" autocomplete="off">
                        <input type="hidden" name="action" value="change_password">
                        <h4 class="text-lg font-semibold mb-4 text-blue-800">Change Password</h4>
                        <input name="current_password" type="password" placeholder="Current Password" class="mb-2 px-4 py-2 border rounded w-full" required>
                        <input name="new_password" type="password" placeholder="New Password" class="mb-2 px-4 py-2 border rounded w-full" required>
                        <input name="confirm_password" type="password" placeholder="Confirm New Password" class="mb-4 px-4 py-2 border rounded w-full" required>
                        <button type="submit" class="px-6 py-2 bg-blue-700 text-white font-semibold rounded shadow hover:bg-blue-800 transition-all">Update Password</button>
                        {% if password_message %}
                            <span class="mt-3 text-{{ 'green' if password_message[1]=='green' else 'red' }}-600 font-medium">{{ password_message[0] }}</span>
                        {% endif %}
                    </form>
                    <form method="post" class="flex flex-col items-center bg-green-50 rounded-xl p-6 shadow w-full md:w-1/2">
                        <input type="hidden" name="action" value="search_photos">
                        <button type="submit" class="px-8 py-3 bg-green-700 text-white font-semibold rounded-lg shadow hover:bg-green-800 transition-all text-lg">Search My Photos</button>
                    </form>
                </div>
                {% if matched_photos %}
                    <h3 class="text-2xl font-semibold mb-6 text-gray-700 text-center">Your Matched Event Photos</h3>
                    <div class="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-8">
                        {% for photo in matched_photos %}
                            <div class="photo-card bg-gray-50 rounded-xl shadow p-4 h-full">
                                <img src="{{ photo.url }}" class="photo-img" alt="Matched Event Photo">
                                <span class="photo-filename">{{ photo.filename }}</span>
                            </div>
                        {% endfor %}
                    </div>
                {% endif %}
                {% if doubtful_photos %}
                    <h3 class="text-2xl font-semibold mb-6 text-yellow-700 text-center mt-12">Doubtful Matches (Review Carefully)</h3>
                    <div class="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-8">
                        {% for photo in doubtful_photos %}
                            <div class="photo-card bg-yellow-50 rounded-xl shadow p-4 h-full">
                                <img src="{{ photo.url }}" class="photo-img" alt="Doubtful Match Photo">
                                <span class="photo-filename">{{ photo.filename }}</span>
                            </div>
                        {% endfor %}
                    </div>
                {% endif %}
                {% if not matched_photos and not doubtful_photos and request.method == 'POST' and request.form.get('action') == 'search_photos' %}
                    <p class="mt-8 text-gray-500 text-center">No matched event photos found for you.</p>
                {% elif not matched_photos and not doubtful_photos %}
                    <p class="mt-8 text-gray-500 text-center">Click the button above to search for your matched event photos.</p>
                {% endif %}
            </div>
        </body>
        </html>
        ''',
        profile_img_url=profile_img_url,
        matched_photos=matched_photos,
        doubtful_photos=doubtful_photos,
        username=username,
        password_message=password_message
    )

@app.route('/image/<int:photo_id>')
def get_image(photo_id):
    con = get_db_connection()
    cursor = con.cursor()
    cursor.execute("SELECT file_data, filename FROM photos WHERE id=%s", (photo_id,))
    row = cursor.fetchone()
    cursor.close()
    con.close()
    if not row:
        abort(404)
    file_data, filename = row
    ext = os.path.splitext(filename)[1].lower()
    if ext in ['.jpg', '.jpeg']:
        mimetype = 'image/jpeg'
    elif ext == '.png':
        mimetype = 'image/png'
    else:
        mimetype = 'application/octet-stream'
    return send_file(BytesIO(file_data), mimetype=mimetype)

@app.route('/profile_image/<username>')
def profile_image(username):
    con = get_db_connection()
    cursor = con.cursor()
    cursor.execute("SELECT employee_image, image_filename FROM users WHERE username=%s", (username,))
    row = cursor.fetchone()
    cursor.close()
    con.close()
    if not row or not row[0]:
        # Return a default placeholder image if no profile image is set
        from flask import send_from_directory
        default_path = os.path.join(app.root_path, 'static')
        if not os.path.exists(default_path):
            os.makedirs(default_path)
        placeholder = os.path.join(default_path, 'default_profile.png')
        # If the placeholder doesn't exist, create a simple one
        if not os.path.exists(placeholder):
            from PIL import Image, ImageDraw
            img = Image.new('RGB', (256, 256), color=(220, 220, 220))
            d = ImageDraw.Draw(img)
            d.ellipse((56, 40, 200, 184), fill=(180, 180, 180))
            d.rectangle((80, 180, 176, 240), fill=(180, 180, 180))
            img.save(placeholder)
        return send_from_directory(default_path, 'default_profile.png')
    image_data, filename = row
    ext = os.path.splitext(filename)[1].lower()
    if ext in ['.jpg', '.jpeg']:
        mimetype = 'image/jpeg'
    elif ext == '.png':
        mimetype = 'image/png'
    else:
        mimetype = 'application/octet-stream'
    return send_file(BytesIO(image_data), mimetype=mimetype)

if __name__ == "__main__":
    app.run(debug=True)