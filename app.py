import os
import re
import sqlite3
from datetime import datetime
from functools import wraps
from pathlib import Path

from flask import Flask, render_template, request, redirect, url_for, flash, session, send_file
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from pypdf import PdfReader
from docx import Document

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / 'instance'
UPLOAD_DIR = BASE_DIR / 'static' / 'uploads'
BUNDLED_DIR = BASE_DIR / 'bundled_sources'
DB_PATH = INSTANCE_DIR / 'aralplan.db'
ALLOWED_EXTENSIONS = {'.pdf', '.txt', '.docx'}

app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'aralplan-teachers-local-secret')
app.config['UPLOAD_FOLDER'] = str(UPLOAD_DIR)

INSTANCE_DIR.mkdir(exist_ok=True)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
BUNDLED_DIR.mkdir(exist_ok=True)

SUBJECTS = ['Filipino','English','Mathematics','Science','Araling Panlipunan','Arts','Music','PE','Health','EPP/TLE','ESP','General']
LANGUAGES = ['Auto','English','Filipino']
OUTPUT_TYPES = ['Complete 4A\'s Lesson Plan','Activity','Analysis','Abstraction','Application','Assessment']
TEST_TYPES = ['Multiple Choice','True or False','Identification','Matching Type','Essay','Mixed']
ACTIVITY_TYPES = ['Auto','Group Activity','Individual Activity','Game-Based Activity','Role Play','Reporting','Drawing Activity','Reflection','Performance Task','Custom']


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = db()
    conn.executescript('''
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'user',
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS sources (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        filename TEXT NOT NULL,
        original_name TEXT NOT NULL,
        title TEXT,
        subject TEXT,
        grade_level TEXT,
        file_type TEXT,
        uploaded_by INTEGER,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS chunks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source_id INTEGER NOT NULL,
        chunk_text TEXT NOT NULL,
        page_number INTEGER,
        FOREIGN KEY(source_id) REFERENCES sources(id) ON DELETE CASCADE
    );
    CREATE TABLE IF NOT EXISTS history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        output_type TEXT,
        subject TEXT,
        grade_level TEXT,
        topic TEXT,
        question TEXT,
        answer TEXT,
        created_at TEXT NOT NULL
    );
    ''')
    admin_email = os.environ.get('ADMIN_EMAIL', 'admin@aralplan.local')
    admin_password = os.environ.get('ADMIN_PASSWORD', 'admin123')
    existing = conn.execute('SELECT id FROM users WHERE email=?', (admin_email,)).fetchone()
    if not existing:
        conn.execute('INSERT INTO users(name,email,password_hash,role,created_at) VALUES(?,?,?,?,?)',
                     ('Administrator', admin_email, generate_password_hash(admin_password), 'admin', datetime.now().isoformat()))
    conn.commit()
    conn.close()


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please login first.', 'warning')
            return redirect(url_for('login'))
        return fn(*args, **kwargs)
    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if session.get('role') != 'admin':
            flash('Admin access only.', 'danger')
            return redirect(url_for('dashboard'))
        return fn(*args, **kwargs)
    return wrapper


def allowed(filename):
    return Path(filename).suffix.lower() in ALLOWED_EXTENSIONS


def extract_text(path):
    ext = Path(path).suffix.lower()
    pages = []
    if ext == '.pdf':
        reader = PdfReader(str(path))
        for i, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ''
            if text.strip():
                pages.append((i, text))
    elif ext == '.docx':
        doc = Document(str(path))
        text = '\n'.join(p.text for p in doc.paragraphs if p.text.strip())
        if text.strip():
            pages.append((None, text))
    elif ext == '.txt':
        text = Path(path).read_text(encoding='utf-8', errors='ignore')
        if text.strip():
            pages.append((None, text))
    return pages


def chunk_text(text, size=1200, overlap=180):
    clean = re.sub(r'\s+', ' ', text).strip()
    if not clean:
        return []
    chunks = []
    start = 0
    while start < len(clean):
        end = min(start + size, len(clean))
        chunks.append(clean[start:end])
        if end == len(clean):
            break
        start = max(0, end - overlap)
    return chunks


def index_file(path, original_name, subject='General', grade_level='', uploaded_by=None):
    pages = extract_text(path)
    if not pages:
        return 0
    conn = db()
    cur = conn.execute('INSERT INTO sources(filename, original_name, title, subject, grade_level, file_type, uploaded_by, created_at) VALUES(?,?,?,?,?,?,?,?)',
                       (Path(path).name, original_name, Path(original_name).stem, subject, grade_level, Path(path).suffix.lower(), uploaded_by, datetime.now().isoformat()))
    sid = cur.lastrowid
    total = 0
    for page_num, text in pages:
        for ch in chunk_text(text):
            conn.execute('INSERT INTO chunks(source_id, chunk_text, page_number) VALUES(?,?,?)', (sid, ch, page_num))
            total += 1
    conn.commit()
    conn.close()
    return total


def tokenize(text):
    return [w.lower() for w in re.findall(r'[A-Za-zÀ-ÿ0-9]+', text) if len(w) > 1]


def search_sources(query, subject='', grade_level='', limit=6):
    terms = tokenize(query + ' ' + subject + ' ' + grade_level)
    if not terms:
        return []
    conn = db()
    rows = conn.execute('''
        SELECT chunks.*, sources.original_name, sources.subject, sources.grade_level
        FROM chunks JOIN sources ON chunks.source_id=sources.id
    ''').fetchall()
    scored = []
    for r in rows:
        text = r['chunk_text'].lower()
        score = 0
        for t in terms:
            if t in text:
                score += 2 if len(t) > 4 else 1
        if subject and subject.lower() in (r['subject'] or '').lower():
            score += 4
        if grade_level and grade_level.lower() in text:
            score += 2
        if score > 0:
            scored.append((score, r))
    conn.close()
    scored.sort(key=lambda x: x[0], reverse=True)
    return [r for _, r in scored[:limit]]


def detect_lang(language, text):
    if language != 'Auto':
        return language
    filipino_words = ['gumawa','banghay','aralin','paksang','mag-aaral','pagtataya','gawain','filipino','pang-uri','panuto','pagganyak']
    low = text.lower()
    return 'Filipino' if any(w in low for w in filipino_words) else 'English'


def bullets_from_context(context):
    sentences = re.split(r'(?<=[.!?])\s+', context)
    return [s.strip() for s in sentences if 40 < len(s.strip()) < 220][:8]


def make_objectives(topic, lang):
    if lang == 'Filipino':
        return [
            f'Nakapagpapaliwanag ng mahahalagang konsepto kaugnay ng {topic}.',
            f'Nakapagpapakita ng pagpapahalaga sa aralin sa pamamagitan ng aktibong pakikilahok sa talakayan at gawain.',
            f'Nakapaglalapat ng natutuhan sa pamamagitan ng pagbuo ng gawain o output na may kaugnayan sa {topic}.'
        ]
    return [
        f'Explain the important concepts related to {topic}.',
        f'Demonstrate appreciation of the lesson through active participation in discussion and activities.',
        f'Apply the learned concepts by producing an output related to {topic}.'
    ]


def generate_assessment(topic, subject, grade, lang, count, test_type='Multiple Choice'):
    count = max(1, min(int(count or 10), 50))
    lines = []
    answers = []
    if lang == 'Filipino':
        lines.append('V. PAGTATAYA')
        lines.append(f'Panuto: Basahin at piliin ang pinakamahusay na sagot. Bilugan ang titik ng tamang sagot. ({count} aytem)')
        stems = [
            'Ano ang pangunahing ideya ng aralin tungkol sa {topic}?',
            'Bakit mahalagang pag-aralan ang {topic}?',
            'Alin sa sumusunod ang pinakaangkop na halimbawa ng {topic}?',
            'Paano maipapakita ng mag-aaral ang pag-unawa sa {topic}?',
            'Ano ang maaaring mangyari kung hindi nauunawaan ang {topic}?'
        ]
        for i in range(1, count+1):
            stem = stems[(i-1) % len(stems)].format(topic=topic)
            lines += [f'{i}. {stem}',
                      f'A. Kaugnay na konsepto sa {topic}',
                      'B. Hindi mahalagang impormasyon',
                      'C. Walang kaugnayan sa aralin',
                      'D. Hindi tiyak na sagot']
            answers.append(f'{i}. A')
        lines.append('\nAnswer Key:')
        lines += answers
    else:
        lines.append('V. ASSESSMENT')
        lines.append(f'Direction: Read each item carefully and choose the best answer. ({count} items)')
        stems = [
            'What is the main idea of the lesson about {topic}?',
            'Why is it important to study {topic}?',
            'Which of the following best shows understanding of {topic}?',
            'How can learners apply the concept of {topic}?',
            'What should students remember most about {topic}?'
        ]
        for i in range(1, count+1):
            stem = stems[(i-1) % len(stems)].format(topic=topic)
            lines += [f'{i}. {stem}',
                      f'A. A correct concept related to {topic}',
                      'B. An unrelated classroom rule',
                      'C. A random personal opinion',
                      'D. None of the above']
            answers.append(f'{i}. A')
        lines.append('\nAnswer Key:')
        lines += answers
    return '\n'.join(lines)


def generate_output(data, context_rows):
    output_type = data.get('output_type') or 'Complete 4A\'s Lesson Plan'
    subject = data.get('subject') or 'General'
    grade = data.get('grade_level') or 'Grade Level'
    topic = data.get('topic') or data.get('question') or 'Selected Topic'
    lang = detect_lang(data.get('language','Auto'), ' '.join([topic, subject, data.get('question','')]))
    item_count = data.get('item_count') or 10
    activity_type = data.get('activity_type') or 'Auto'
    context = '\n'.join([r['chunk_text'] for r in context_rows])
    refs = '\n'.join([f"- {r['original_name']}" + (f", p. {r['page_number']}" if r['page_number'] else '') for r in context_rows[:4]])
    ideas = bullets_from_context(context)

    if output_type == 'Assessment':
        return generate_assessment(topic, subject, grade, lang, item_count, data.get('test_type'))

    if lang == 'Filipino':
        objectives = make_objectives(topic, lang)
        if output_type == 'Activity':
            return f'''AKTIBITI / PAGGANYAK\nUri ng Gawain: {activity_type}\nPaksa: {topic}\n\nPanuto / Mekaniks:\n1. Hahatiin ang klase ayon sa pangangailangan ng gawain.\n2. Ipakikita ng guro ang tanong o sitwasyon na may kaugnayan sa {topic}.\n3. Magbibigay ang mga mag-aaral ng sagot o output batay sa napiling uri ng gawain.\n4. Iuulat o ipapakita ng bawat pangkat/indibidwal ang kanilang sagot.\n\nLayunin: Maihanda ang mga mag-aaral sa talakayan at masukat ang kanilang paunang kaalaman.\n\nSanggunian:\n{refs or '- Uploaded learning sources'}'''
        if output_type == 'Analysis':
            return f'''ANALISIS\nBatay sa ginawang aktibiti tungkol sa {topic}, sagutin ang sumusunod:\n\n1. Ano ang napansin mo sa ginawang gawain?\n2. Paano ito nauugnay sa paksang {topic}?\n3. Bakit mahalaga ang konseptong ito sa pang-araw-araw na pagkatuto?\n4. Anong bahagi ng gawain ang nakatulong upang mas maunawaan ang aralin?\n5. Paano mo magagamit ang natutuhan sa ibang sitwasyon?'''
        if output_type == 'Abstraction':
            body = '\n'.join([f'- {x}' for x in ideas]) or f'Ang {topic} ay mahalagang bahagi ng pagkatuto sa {subject}. Ipinaliliwanag nito ang mga konsepto, kasanayan, at pagpapahalagang dapat malinang ng mga mag-aaral.'
            return f'''ABSTRAKSYON / PAGLALAHAD\nPaksa: {topic}\n\n{body}\n\nSa kabuuan, ang araling ito ay tumutulong sa mga mag-aaral na maunawaan, mapahalagahan, at mailapat ang konsepto sa makabuluhang gawain.\n\nSanggunian:\n{refs or '- Uploaded learning sources'}'''
        if output_type == 'Application':
            return f'''APLIKASYON / PAGLALAPAT\nGawain: Paglalapat ng Natutuhan\n\nPanuto: Bumuo ng isang output na nagpapakita ng pag-unawa sa {topic}. Maaaring ito ay maikling paliwanag, poster, talahanayan, presentasyon, o pangkatang gawain depende sa hinihingi ng guro.\n\nPamantayan:\n1. Nilalaman - 40%\n2. Kaayusan at organisasyon - 30%\n3. Pagkamalikhain / aplikasyon - 20%\n4. Pakikilahok - 10%'''
        assessment = generate_assessment(topic, subject, grade, lang, item_count, data.get('test_type'))
        abstraction_text = "\n".join(['- ' + x for x in ideas[:5]]) if ideas else 'Tatalakayin ng guro ang mahahalagang konsepto, kahulugan, halimbawa, at gamit ng paksa. Iuugnay ito sa karanasan ng mga mag-aaral upang mas maging makabuluhan ang pagkatuto.'
        return f'''MALA-MASUSING BANGHAY-ARALIN (4A's)\n\nAsignatura: {subject}\nBaitang: {grade}\nPaksang-Aralin: {topic}\nWika: Filipino\n\nI. MGA INAASAHANG BUNGA\nPagkatapos ng talakayan, ang mga mag-aaral ay inaasahang:\na. {objectives[0]}\nb. {objectives[1]}\nc. {objectives[2]}\n\nII. NILALAMAN\n{topic}\n\nIII. KAGAMITANG PANTURO\nA. Sanggunian\n{refs or '- Uploaded learning sources / teacher references'}\nB. Iba pang Kagamitang Panturo\nPowerPoint presentation, laptop, marker, papel, larawan, at iba pang lokal na kagamitan.\n\nIV. PAMAMARAAN\nPanimulang Gawain:\na. Pagdarasal\nb. Pagbati sa mga mag-aaral\nc. Pagsasaayos ng silid-aralan\nd. Pagtatala ng lumiban\ne. Pagbabalik-aral\n\nA. AKTIBITI / PAGGANYAK\nUri ng Gawain: {activity_type}\nMagsasagawa ang guro ng maikling gawain upang maikonekta ang dating kaalaman ng mag-aaral sa paksang {topic}. Ang mga mag-aaral ay magbibigay ng ideya, halimbawa, o obserbasyon tungkol sa paksa.\n\nB. ANALISIS\n1. Ano ang natuklasan ninyo sa gawain?\n2. Paano nauugnay ang gawain sa paksang {topic}?\n3. Bakit mahalagang maunawaan ang araling ito?\n\nC. ABSTRAKSYON / PAGLALAHAD\n{abstraction_text}\n\nD. APLIKASYON / PAGLALAPAT\nPanuto: Gumawa ng output o gawain na nagpapakita ng wastong pag-unawa sa {topic}. Maaaring ipagawa ito nang pangkatan o indibidwal batay sa oras at pangangailangan ng klase.\n\n{assessment}\n\nVI. TAKDANG-ARALIN\nMagbigay ng tatlong halimbawa o sitwasyon na nagpapakita ng natutuhan tungkol sa {topic}.'''
    else:
        objectives = make_objectives(topic, lang)
        assessment = generate_assessment(topic, subject, grade, lang, item_count, data.get('test_type'))
        abstraction_text = "\n".join(['- ' + x for x in ideas[:5]]) if ideas else "The teacher discusses the key concepts, examples, and importance of the topic. The discussion connects the lesson to learners' experiences for meaningful understanding."
        return f'''DETAILED LESSON PLAN (4A's)\n\nSubject: {subject}\nGrade Level: {grade}\nTopic: {topic}\nLanguage: English\n\nI. OBJECTIVES\nBy the end of the lesson, learners will be able to:\nA. Cognitive - {objectives[0]}\nB. Affective - {objectives[1]}\nC. Psychomotor - {objectives[2]}\n\nII. SUBJECT MATTER\n{topic}\n\nIII. INSTRUCTIONAL MATERIALS\nA. References\n{refs or '- Uploaded learning sources / teacher references'}\nB. Materials\nPowerPoint presentation, laptop, marker, paper, pictures, and available local materials.\n\nIV. PROCEDURE\nPreliminaries:\n- Prayer\n- Greetings\n- Checking of attendance\n- Classroom management\n- Review\n\nA. ACTIVITY\nActivity Type: {activity_type}\nThe teacher will facilitate a short motivational activity related to {topic}. Learners will share prior knowledge, examples, or observations connected to the lesson.\n\nB. ANALYSIS\n1. What did you observe during the activity?\n2. How is the activity connected to {topic}?\n3. Why is this lesson important?\n\nC. ABSTRACTION
{abstraction_text}

D. APPLICATION\nDirection: Create an output or perform a task that shows understanding of {topic}. This may be done individually or by group depending on the class need.\n\n{assessment}\n\nVI. ASSIGNMENT\nWrite three examples or situations that show what you learned about {topic}.'''


@app.context_processor
def inject_user():
    return dict(current_user=session.get('name'), current_role=session.get('role'))


@app.route('/sw.js')
def service_worker():
    return send_file(str(BASE_DIR / 'static' / 'sw.js'), mimetype='application/javascript')


@app.route('/')
def index():
    if session.get('user_id'):
        return redirect(url_for('dashboard'))
    return render_template('index.html')


@app.route('/register', methods=['GET','POST'])
def register():
    if request.method == 'POST':
        name = request.form['name'].strip()
        email = request.form['email'].strip().lower()
        password = request.form['password']
        if not name or not email or not password:
            flash('Please complete all fields.', 'danger')
            return redirect(url_for('register'))
        conn = db()
        try:
            conn.execute('INSERT INTO users(name,email,password_hash,role,created_at) VALUES(?,?,?,?,?)',
                         (name,email,generate_password_hash(password),'user',datetime.now().isoformat()))
            conn.commit()
            flash('Account created. Please login.', 'success')
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            flash('Email already exists.', 'danger')
        finally:
            conn.close()
    return render_template('auth.html', mode='register')


@app.route('/login', methods=['GET','POST'])
def login():
    if request.method == 'POST':
        email = request.form['email'].strip().lower()
        password = request.form['password']
        conn = db()
        user = conn.execute('SELECT * FROM users WHERE email=?', (email,)).fetchone()
        conn.close()
        if user and check_password_hash(user['password_hash'], password):
            session.clear()
            session['user_id'] = user['id']
            session['name'] = user['name']
            session['role'] = user['role']
            flash('Welcome to araLPlan Teachers!', 'success')
            return redirect(url_for('dashboard'))
        flash('Invalid email or password.', 'danger')
    return render_template('auth.html', mode='login')


@app.route('/logout')
def logout():
    session.clear()
    flash('Logged out successfully.', 'info')
    return redirect(url_for('index'))


@app.route('/dashboard')
@login_required
def dashboard():
    conn = db()
    source_count = conn.execute('SELECT COUNT(*) c FROM sources').fetchone()['c']
    history_count = conn.execute('SELECT COUNT(*) c FROM history WHERE user_id=?', (session['user_id'],)).fetchone()['c']
    conn.close()
    return render_template('dashboard.html', subjects=SUBJECTS, languages=LANGUAGES, output_types=OUTPUT_TYPES,
                           test_types=TEST_TYPES, activity_types=ACTIVITY_TYPES, source_count=source_count, history_count=history_count)


@app.route('/generate', methods=['POST'])
@login_required
def generate():
    data = dict(request.form)
    query = ' '.join([data.get('question',''), data.get('topic',''), data.get('subject',''), data.get('grade_level','')])
    rows = search_sources(query, data.get('subject',''), data.get('grade_level',''))
    answer = generate_output(data, rows)
    conn = db()
    conn.execute('INSERT INTO history(user_id,output_type,subject,grade_level,topic,question,answer,created_at) VALUES(?,?,?,?,?,?,?,?)',
                 (session['user_id'], data.get('output_type'), data.get('subject'), data.get('grade_level'), data.get('topic'), data.get('question'), answer, datetime.now().isoformat()))
    conn.commit()
    hid = conn.execute('SELECT last_insert_rowid() id').fetchone()['id']
    conn.close()
    return render_template('result.html', answer=answer, history_id=hid)


@app.route('/history')
@login_required
def history():
    conn = db()
    rows = conn.execute('SELECT * FROM history WHERE user_id=? ORDER BY id DESC', (session['user_id'],)).fetchall()
    conn.close()
    return render_template('history.html', rows=rows)


@app.route('/history/<int:hid>')
@login_required
def history_detail(hid):
    conn = db()
    row = conn.execute('SELECT * FROM history WHERE id=? AND user_id=?', (hid, session['user_id'])).fetchone()
    conn.close()
    if not row:
        flash('History not found.', 'danger')
        return redirect(url_for('history'))
    return render_template('result.html', answer=row['answer'], history_id=hid)


@app.route('/admin/sources')
@login_required
@admin_required
def sources():
    conn = db()
    rows = conn.execute('SELECT * FROM sources ORDER BY id DESC').fetchall()
    conn.close()
    return render_template('sources.html', rows=rows, subjects=SUBJECTS)


@app.route('/admin/upload', methods=['POST'])
@login_required
@admin_required
def upload():
    file = request.files.get('file')
    subject = request.form.get('subject','General')
    grade = request.form.get('grade_level','')
    if not file or not file.filename:
        flash('Please select a file.', 'danger')
        return redirect(url_for('sources'))
    if not allowed(file.filename):
        flash('Only PDF, DOCX, and TXT files are allowed.', 'danger')
        return redirect(url_for('sources'))
    filename = datetime.now().strftime('%Y%m%d%H%M%S_') + secure_filename(file.filename)
    path = UPLOAD_DIR / filename
    file.save(path)
    chunks = index_file(path, file.filename, subject, grade, session['user_id'])
    flash(f'Uploaded and indexed {chunks} text chunks.', 'success' if chunks else 'warning')
    return redirect(url_for('sources'))


@app.route('/admin/import-bundled', methods=['POST'])
@login_required
@admin_required
def import_bundled():
    total_files = 0
    total_chunks = 0
    for path in BUNDLED_DIR.iterdir():
        if path.is_file() and allowed(path.name):
            conn = db()
            exists = conn.execute('SELECT id FROM sources WHERE original_name=?', (path.name,)).fetchone()
            conn.close()
            if exists:
                continue
            subject = 'General'
            up = path.name.upper()
            for s in SUBJECTS:
                if s.upper().split('/')[0] in up:
                    subject = s
                    break
            chunks = index_file(path, path.name, subject, '', session['user_id'])
            total_files += 1
            total_chunks += chunks
    flash(f'Imported {total_files} bundled files with {total_chunks} chunks.', 'success')
    return redirect(url_for('sources'))


@app.route('/admin/source/<int:sid>/delete', methods=['POST'])
@login_required
@admin_required
def delete_source(sid):
    conn = db()
    conn.execute('DELETE FROM chunks WHERE source_id=?', (sid,))
    conn.execute('DELETE FROM sources WHERE id=?', (sid,))
    conn.commit()
    conn.close()
    flash('Source deleted.', 'info')
    return redirect(url_for('sources'))


@app.route('/admin/users')
@login_required
@admin_required
def users():
    conn = db()
    rows = conn.execute('SELECT id,name,email,role,created_at FROM users ORDER BY id DESC').fetchall()
    conn.close()
    return render_template('users.html', rows=rows)


if __name__ == '__main__':
    init_db()
    app.run(host='0.0.0.0', port=5000, debug=True)
else:
    init_db()
