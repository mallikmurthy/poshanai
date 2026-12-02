from datetime import datetime
import os
import sqlite3
import time
import winsound  # Laptop speaker buzzer alerts for deficits
from flask import Flask, jsonify, render_template, request
from flask_cors import CORS
from werkzeug.utils import secure_filename

app = Flask(__name__)
CORS(app)

# ==========================================
# CONFIGURATION
# ==========================================
CAPTURE_DIR = os.path.join("static", "captures")
os.makedirs(CAPTURE_DIR, exist_ok=True)
DB_FILE = "meal_system.db"

# Standard nutritional database values per 100g (fallback if custom menu lookup misses)
NUTRITION_DATABASE = {
    "ragi_mudde": {"calories": 115, "protein": 3.6, "carbs": 25.0, "fat": 1.2},
    "soya_chunks": {"calories": 345, "protein": 52.0, "carbs": 33.0, "fat": 0.5},
    "rice_dal": {"calories": 130, "protein": 3.5, "carbs": 24.0, "fat": 2.0},
    "khichdi": {"calories": 120, "protein": 4.0, "carbs": 22.0, "fat": 2.5},
    "sambar_rice": {"calories": 135, "protein": 3.8, "carbs": 25.0, "fat": 2.2}
}


# ==========================================
# DATABASE SETUP & HELPERS
# ==========================================
def get_db():
  conn = sqlite3.connect(DB_FILE)
  conn.row_factory = sqlite3.Row
  return conn


def init_db():
  conn = get_db()
  c = conn.cursor()
  c.execute(
      """CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        role TEXT,
        name TEXT,
        password TEXT
    )"""
  )
  c.execute(
      """CREATE TABLE IF NOT EXISTS students (
        rfid TEXT PRIMARY KEY,
        name TEXT,
        age INTEGER,
        height_cm REAL,
        weight_kg REAL,
        last_measured_month TEXT,
        required_calories INTEGER,
        required_grams INTEGER
    )"""
  )
  c.execute(
      """CREATE TABLE IF NOT EXISTS daily_menus (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        date TEXT,
        food_name TEXT,
        total_quantity_grams REAL,
        calories_per_100g REAL,
        protein_per_100g REAL,
        image_path TEXT
    )"""
  )
  c.execute(
      """CREATE TABLE IF NOT EXISTS meal_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        rfid TEXT,
        student_name TEXT,
        date TEXT,
        scan_timestamp TEXT,
        food_name TEXT,
        served_grams REAL,
        estimated_calories REAL,
        estimated_protein REAL,
        status TEXT
    )"""
  )
  c.execute(
      """CREATE TABLE IF NOT EXISTS alerts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        rfid TEXT,
        student_name TEXT,
        reason TEXT,
        timestamp TEXT
    )"""
  )

  c.execute(
      "INSERT OR IGNORE INTO users VALUES ('T01', 'teacher', 'School Teacher"
      " (Class 1-8)', '123')"
  )
  c.execute(
      "INSERT OR IGNORE INTO users VALUES ('OFF01', 'officer', 'District"
      " Mid-Day Meal Officer', '123')"
  )
  conn.commit()
  conn.close()


def calculate_targets(age, height_cm, weight_kg):
  bmr = 22.7 * float(weight_kg) + 495
  daily_cals = bmr * 1.45
  meal_cals = round(daily_cals * 0.35)
  required_grams = round(meal_cals / 1.8)
  return meal_cals, required_grams


def record_served_meal(rfid, served_grams):
  conn = get_db()
  now = datetime.now()
  today_str = now.strftime("%Y-%m-%d")
  timestamp_str = now.strftime("%Y-%m-%d %H:%M:%S")

  # 1. Fetch student info & calorie requirement
  student = conn.execute(
      "SELECT * FROM students WHERE TRIM(UPPER(rfid))=?", (rfid.upper(),)
  ).fetchone()
  student_name = student["name"] if student else f"Unknown ({rfid})"
  target_meal_calories = student["required_calories"] if student and student["required_calories"] else 400

  # 2. Fetch today's menu uploaded by the teacher to get exact nutritional profile
  menu = conn.execute(
      "SELECT * FROM daily_menus WHERE date=? ORDER BY id DESC LIMIT 1",
      (today_str,),
  ).fetchone()

  if menu:
    food_name = menu["food_name"]
    cal_per_100 = menu["calories_per_100g"]
    prot_per_100 = menu["protein_per_100g"]
  else:
    food_name = "Standard School Meal"
    cal_per_100 = 130.0
    prot_per_100 = 3.5

  # 3. Calculate nutrients based on served weight
  multiplier = served_grams / 100.0
  est_calories = round(cal_per_100 * multiplier, 2)
  est_protein = round(prot_per_100 * multiplier, 2)

  # 4. Check for Calorie Deficit at Station 1
  is_deficit = est_calories < (target_meal_calories * 0.7)
  status_text = "SERVED (DEFICIT WARNING)" if is_deficit else "SERVED (SUFFICIENT)"

  # 5. Save to meal logs
  conn.execute(
      """INSERT INTO meal_logs
         (rfid, student_name, date, scan_timestamp, food_name, served_grams, estimated_calories, estimated_protein, status)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
      (
          rfid,
          student_name,
          today_str,
          timestamp_str,
          food_name,
          served_grams,
          est_calories,
          est_protein,
          status_text,
      ),
  )

  # 6. If portion served is too small, log an alert and beep
  if is_deficit:
    reason = (
        f"Station 1 Deficit Warning: Served portion of {served_grams}g ({est_calories} kcal) "
        f"is below 70% of student's requirement ({target_meal_calories} kcal)."
    )
    conn.execute(
        "INSERT INTO alerts (rfid, student_name, reason, timestamp) VALUES (?, ?, ?, ?)",
        (rfid, student_name, reason, timestamp_str),
    )
    try:
      winsound.Beep(2500, 800)
    except Exception as e:
      print(f"[AUDIO WARNING ERROR] {e}")

  conn.commit()
  conn.close()
  print(
      f"[STATION 1 SERVED] {student_name} received {served_grams}g of {food_name}"
      f" ({est_calories} kcal / Target: {target_meal_calories} kcal) -> {status_text}"
  )
  return timestamp_str, est_calories, is_deficit


# ==========================================
# WEB & API ROUTES
# ==========================================
@app.route("/")
def index():
  return render_template("index.html")


@app.route("/api/login", methods=["POST"])
def login():
  data = request.get_json(silent=True) or {}
  user_id = str(data.get("id", "")).strip().upper()
  password = str(data.get("password", "")).strip()
  role = str(data.get("role", "")).strip().lower()

  conn = get_db()
  user = conn.execute(
      "SELECT id, role, name FROM users WHERE UPPER(id)=? AND password=? AND"
      " LOWER(role)=?",
      (user_id, password, role),
  ).fetchone()
  conn.close()

  if user:
    return jsonify({"success": True, "user": dict(user)})
  return (
      jsonify({
          "success": False,
          "message": f"Invalid ID or Password for {role.upper()}",
      }),
      401,
  )


@app.route("/api/dashboard", methods=["GET"])
def dashboard_data():
  conn = get_db()
  students = [
      dict(r)
      for r in conn.execute("SELECT * FROM students ORDER BY name").fetchall()
  ]
  menus = [
      dict(r)
      for r in conn.execute(
          "SELECT * FROM daily_menus ORDER BY id DESC LIMIT 20"
      ).fetchall()
  ]
  logs = [
      dict(r)
      for r in conn.execute(
          "SELECT * FROM meal_logs ORDER BY id DESC LIMIT 50"
      ).fetchall()
  ]
  alerts = [
      dict(r)
      for r in conn.execute(
          "SELECT * FROM alerts ORDER BY id DESC LIMIT 30"
      ).fetchall()
  ]
  conn.close()
  return jsonify({
      "students": students,
      "dailyMenus": menus,
      "mealLogs": logs,
      "alerts": alerts,
  })


@app.route("/api/students", methods=["POST"])
def save_student():
  data = request.get_json(silent=True) or {}
  rfid = str(data.get("rfid", "")).strip().upper()
  name = str(data.get("name", "")).strip()
  try:
    age = int(data.get("age", 0))
    height_cm = float(data.get("heightCm", 0))
    weight_kg = float(data.get("weightKg", 0))
  except ValueError:
    age, height_cm, weight_kg = 0, 0.0, 0.0

  meal_cals, required_grams = calculate_targets(age, height_cm, weight_kg)
  measured_month = datetime.now().strftime("%Y-%m")

  conn = get_db()
  conn.execute(
      """INSERT OR REPLACE INTO students 
         (rfid, name, age, height_cm, weight_kg, last_measured_month, required_calories, required_grams)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
      (
          rfid,
          name,
          age,
          height_cm,
          weight_kg,
          measured_month,
          meal_cals,
          required_grams,
      ),
  )
  conn.commit()
  conn.close()

  return (
      jsonify({
          "success": True,
          "message": "Student registered successfully!",
          "required_calories": meal_cals,
          "required_grams": required_grams,
      }),
      200,
  )


@app.route("/api/teacher/upload_menu", methods=["POST"])
def upload_menu():
  food_name = request.form.get("food_name", "").strip()
  try:
    total_grams = float(request.form.get("total_quantity_grams", 0))
  except ValueError:
    total_grams = 0.0

  image_relative_path = None
  if "photo" in request.files:
    file = request.files["photo"]
    if file and file.filename != "":
      filename = secure_filename(
          f"menu_{int(time.time())}_{file.filename}"
      )
      image_absolute_path = os.path.join(CAPTURE_DIR, filename)
      file.save(image_absolute_path)
      image_relative_path = f"/static/captures/{filename}"

  key = food_name.lower().replace(" ", "_")
  item_info = NUTRITION_DATABASE.get(key, {"calories": 130, "protein": 3.5})

  today_str = datetime.now().strftime("%Y-%m-%d")

  conn = get_db()
  conn.execute(
      """INSERT INTO daily_menus (date, food_name, total_quantity_grams, calories_per_100g, protein_per_100g, image_path)
         VALUES (?, ?, ?, ?, ?, ?)""",
      (
          today_str,
          food_name,
          total_grams,
          item_info["calories"],
          item_info["protein"],
          image_relative_path,
      ),
  )
  conn.commit()
  conn.close()

  return jsonify({
      "success": True,
      "message": "Daily menu and photo uploaded successfully!",
      "food_name": food_name,
      "calories_per_100g": item_info["calories"],
      "protein_per_100g": item_info["protein"],
  })


@app.route("/serve", methods=["POST"])
def serve_food():
  data = request.get_json(silent=True) or {}
  uid = str(data.get("uid", "")).strip().upper()
  served_weight = float(data.get("served_weight", 0.0))

  conn = get_db()
  student = conn.execute(
      "SELECT * FROM students WHERE TRIM(UPPER(rfid))=?", (uid,)
  ).fetchone()
  conn.close()
  student_name = student["name"] if student else "Student"

  scan_time, est_cals, is_deficit = record_served_meal(uid, served_weight)

  return (
      jsonify({
          "status": "success",
          "name": student_name,
          "served_weight": served_weight,
          "estimated_calories": est_cals,
          "is_deficit": is_deficit,
          "scan_timestamp": scan_time,
      }),
      200,
  )


if __name__ == "__main__":
  init_db()

  print("====================================================")
  print("Station 1 Server running! Open: http://127.0.0.1:5000")
  print("Teacher Login -> ID: T01   | Password: 123")
  print("Officer Login -> ID: OFF01 | Password: 123")
  print("====================================================")
  app.run(host="0.0.0.0", port=5000, debug=False)
