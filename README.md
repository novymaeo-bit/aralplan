# araLPlan Teachers

AI 4A's Lesson Plan Assistant built with Flask + SQLite.

## Features
- Uses the provided araLPlan Teachers logo across the app and browser tab
- Responsive UI for Android, iOS, tablet, and desktop browsers
- Admin and user login
- Admin upload/index sources: PDF, DOCX, TXT
- Import bundled learning sources and sample lesson-plan templates
- Generate: Complete 4A's Lesson Plan, Activity, Analysis, Abstraction, Application, Assessment
- User controls language, topic, activity type, and number of assessment items
- PWA-ready with manifest and service worker

## Default Admin
Email: `admin@aralplan.local`
Password: `admin123`

## Run on Windows
```powershell
cd araLPlanTeachers
py -3.11 -m pip install -r requirements.txt
py -3.11 app.py
```

Open on the same PC:
```text
http://127.0.0.1:5000
```

Open on Android/iOS/Desktop in same Wi-Fi:
```text
http://YOUR-LAPTOP-IP:5000
```

## First Setup
1. Login as admin.
2. Go to Sources.
3. Click **Import Bundled Sources**.
4. Users can now generate lesson plans and outputs.

## Notes
- Keep the terminal open while using the app locally.
- For PythonAnywhere, upload this folder and point WSGI to `wsgi.py`.
