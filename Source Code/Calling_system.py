from huggingface_hub import InferenceClient
from twilio.rest import Client as TwilioClient
from twilio.twiml.voice_response import VoiceResponse, Gather
import pandas as pd
import os
import time
import threading
import uuid
import tkinter as tk
from tkinter import filedialog
from flask import Flask, request, Response

# ==========================================
# 1. Configuration
# ==========================================
HF_API_TOKEN       = os.getenv("HF_API_TOKEN", "")
TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN  = os.getenv("TWILIO_AUTH_TOKEN", "")
TWILIO_PHONE_FROM  = os.getenv("TWILIO_PHONE_FROM", "")
NGROK_AUTH_TOKEN   = os.getenv("NGROK_AUTH_TOKEN", "")

FLASK_PORT            = 5000
RESPONSE_TIMEOUT_SECS = 90     # Max seconds to wait per student for a spoken response

hf_client     = InferenceClient(api_key=HF_API_TOKEN)
twilio_client = TwilioClient(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)

# ==========================================
# 2. Shared State
# ==========================================
flask_app = Flask(__name__)
call_data = {}   # { student_id: { name, phone, script, df_index,
                 #                 raw_response, reason, confidence, event } }
ngrok_url = None # Set after ngrok tunnel is established

# ==========================================
# 3. Flask Routes — TwiML Server
# ==========================================
@flask_app.route('/call/<student_id>', methods=['GET', 'POST'])
def serve_call_twiml(student_id):
    """
    Twilio fetches this URL when the call connects.
    Returns TwiML: plays the AI-generated message, then listens for a spoken response.
    Accepts Hindi, English, and Marathi (hi-IN covers Devanagari script for both).
    """
    if student_id not in call_data:
        err = VoiceResponse()
        err.say("Sorry, a system error occurred. Goodbye.", voice='Polly.Aditi', language='en-IN')
        return Response(str(err), mimetype='text/xml')

    data   = call_data[student_id]
    script = data['script']

    r = VoiceResponse()

    # ── Part 1: Speak the AI-generated absence notification ──
    r.say(script, voice='Polly.Aditi', language='en-IN')

    # ── Part 2: Ask for reason & gather speech ──
    # language='hi-IN' recognises Devanagari script (covers Hindi & Marathi).
    # English words spoken within Hindi/Marathi context are also captured.
    gather = Gather(
        input='speech',
        action=f"{ngrok_url}/gather/{student_id}",
        method='POST',
        language='hi-IN',
        speech_timeout='auto',
        timeout=10
    )
    gather.say(
        'Kripaya apni anupasthiti ka karan bataayen. '                   # Hindi: "Please state your reason"
        'You may also speak in English or Marathi.',
        voice='Polly.Aditi',
        language='en-IN'
    )
    r.append(gather)

    # ── Part 3: Fallback if no speech detected ──
    r.say(
        'Humein aapka jawab nahi mila. Dhanyavaad. Namaste.',             # "We didn't receive your answer. Thank you. Goodbye."
        voice='Polly.Aditi',
        language='en-IN'
    )
    return Response(str(r), mimetype='text/xml')


@flask_app.route('/gather/<student_id>', methods=['POST'])
def handle_gather(student_id):
    """
    Twilio POSTs here after the student speaks.
    SpeechResult contains the transcribed text (in whatever language they spoke).
    """
    speech_result = request.form.get('SpeechResult', '').strip()
    confidence    = request.form.get('Confidence', 'N/A')

    if student_id in call_data:
        entry = call_data[student_id]
        entry['raw_response'] = speech_result
        entry['confidence']   = confidence
        entry['event'].set()   # Unblock the waiting main thread

        print(f"\n   📥 [{entry['name']}] Heard: \"{speech_result}\" "
              f"(confidence: {confidence})")

    # Acknowledge the student and close the call
    r = VoiceResponse()
    r.say(
        'Shukriya. Aapka jawab record ho gaya hai. Dhanyavaad. Namaste.',  # "Thank you. Your response is recorded. Goodbye."
        voice='Polly.Aditi',
        language='en-IN'
    )
    return Response(str(r), mimetype='text/xml')


# ==========================================
# 4. Flask + ngrok Server Setup
# ==========================================
def _run_flask():
    """Run Flask quietly in a daemon thread."""
    import logging
    logging.getLogger('werkzeug').setLevel(logging.ERROR)
    flask_app.run(port=FLASK_PORT, threaded=True, use_reloader=False, debug=False)


def setup_ngrok_and_flask():
    """
    Starts Flask in a background daemon thread and opens an ngrok HTTPS tunnel.
    Sets the global ngrok_url so TwiML routes can reference the public URL.
    """
    global ngrok_url

    print("🌐 Starting local Flask server on port", FLASK_PORT)
    t = threading.Thread(target=_run_flask, daemon=True)
    t.start()
    time.sleep(1.5)  # Let Flask boot fully

    print("🔗 Opening ngrok tunnel...")
    try:
        from pyngrok import ngrok as pyngrok, conf
        conf.get_default().auth_token = NGROK_AUTH_TOKEN
        tunnel   = pyngrok.connect(FLASK_PORT, proto="http")
        raw_url  = tunnel.public_url
        # Ensure we always use HTTPS (Twilio requires it)
        ngrok_url = raw_url.replace('http://', 'https://') if raw_url.startswith('http://') else raw_url
        print(f"✅ ngrok active  →  {ngrok_url}")
        return ngrok_url
    except ImportError:
        print("❌ pyngrok not installed. Run:  pip install pyngrok")
        raise
    except Exception as e:
        print(f"❌ ngrok setup failed: {e}")
        raise


# ==========================================
# 5. Attendance File Loader
# ==========================================
def get_attendance_data():
    """Opens a file-picker dialog. Returns (DataFrame, file_path) or (None, None)."""
    script_dir = os.path.dirname(os.path.abspath(__file__))

    print("--- 📂 Attendance Data Loader ---")
    print("Opening file dialog… Select your .xlsx or .csv attendance file.")

    root = tk.Tk()
    root.withdraw()
    root.attributes('-topmost', True)

    file_path = filedialog.askopenfilename(
        initialdir=script_dir,
        title="Select Attendance File",
        filetypes=[("Excel & CSV Files", "*.xlsx *.csv"), ("All Files", "*.*")]
    )

    if not file_path:
        print("❌ No file selected. Exiting.")
        return None, None

    print(f"✅ File selected: {os.path.basename(file_path)}")

    try:
        df = pd.read_csv(file_path) if file_path.endswith('.csv') else pd.read_excel(file_path)
        df.columns = [c.strip().title() for c in df.columns]

        required = ['Name', 'Phone', 'Status', 'Previous_Absences']
        missing  = [c for c in required if c not in df.columns]
        if missing:
            print(f"❌ Missing columns: {missing}")
            print(f"   Found: {list(df.columns)}")
            return None, None

        return df, file_path
    except Exception as e:
        print(f"❌ Failed to read file: {e}")
        return None, None


# ==========================================
# 6. AI — Call Script Generator
# ==========================================
def generate_call_script(name, previous_absences):
    """
    Generates a short, natural spoken notification script via HuggingFace AI.
    Keeps under ~75 words so it reads within 30 seconds.
    """
    if previous_absences == 0:
        instructions = (
            f"Write a very short spoken phone call message for {name}.\n"
            f"Rule 1: Start EXACTLY with 'Hello, {name}.'. Do NOT invent a last name.\n"
            f"Rule 2: Write exactly 3 short sentences. Under 60 words total.\n"
            f"Rule 3: Say they were marked absent at Zeal College today for the first time.\n"
            f"Rule 4: Ask them to check the Zeal College portal for today's notes.\n"
            f"Rule 5: End with 'Thank you.' — NO other sign-offs."
        )
    elif previous_absences <= 2:
        instructions = (
            f"Write a very short spoken phone call message for {name}.\n"
            f"Rule 1: Start EXACTLY with 'Hello, {name}.'. Do NOT invent a last name.\n"
            f"Rule 2: Write exactly 3 short sentences. Under 60 words total.\n"
            f"Rule 3: Say they were absent today at Zeal College; total absences are now {previous_absences}.\n"
            f"Rule 4: Firmly remind them that regular attendance is critical.\n"
            f"Rule 5: End with 'Thank you.' — NO other sign-offs."
        )
    else:
        instructions = (
            f"Write a short, serious, urgent spoken phone call message for {name}.\n"
            f"Rule 1: Start EXACTLY with 'Hello, {name}.'. Do NOT invent a last name.\n"
            f"Rule 2: Write exactly 4 short sentences. Under 75 words total.\n"
            f"Rule 3: Say they were absent today, reaching a critical total of {previous_absences} absences.\n"
            f"Rule 4: State they MUST meet Jadhav Sir tomorrow. This is compulsory.\n"
            f"Rule 5: Warn that further absences may lead to serious academic consequences.\n"
            f"Rule 6: End with 'Goodbye.' — NO other sign-offs."
        )

    try:
        resp = hf_client.chat.completions.create(
            model="Qwen/Qwen2.5-7B-Instruct",
            messages=[
                {"role": "system",
                 "content": "You are a strict automated system generating phone call scripts. "
                            "Follow every rule exactly. Output only the spoken words — no labels, no commentary."},
                {"role": "user", "content": instructions}
            ],
            max_tokens=120,
            temperature=0.2
        )
        return resp.choices[0].message.content.strip()
    except Exception as e:
        print(f"⚠️  AI Error (script): {e}. Using fallback.")
        if previous_absences > 2:
            return (f"Hello, {name}. You were marked absent today at Zeal College, "
                    f"bringing your total to {previous_absences} absences. "
                    f"You must meet Jadhav Sir tomorrow. This is compulsory. Goodbye.")
        return (f"Hello, {name}. You were marked absent at Zeal College today. "
                f"Your total absences are now {previous_absences}. "
                f"Please check the college portal for today's notes. Thank you.")


# ==========================================
# 7. AI — Multilingual Reason Analyzer
# ==========================================
def analyze_reason(raw_text, student_name):
    """
    Takes raw Twilio speech transcription (may be in Hindi, Marathi, or English)
    and returns a clean, professional English summary of the student's reason.
    """
    if not raw_text or raw_text.strip() == '':
        return "No reason provided by student."

    prompt = (
        f"A student named {student_name} missed college and gave the following spoken reason "
        f"(possibly in Hindi, Marathi, or English):\n\n"
        f"Student said: \"{raw_text}\"\n\n"
        f"Instructions:\n"
        f"1. Understand the meaning regardless of language. Hindi and Marathi are common Indian languages — "
        f"interpret them correctly.\n"
        f"2. Write ONE concise, professional English sentence summarising their absence reason.\n"
        f"3. Output ONLY that single sentence. No quotes, no labels, no extra commentary.\n\n"
        f"Examples of correct output:\n"
        f"  Student was unwell with fever and could not attend college.\n"
        f"  Student had a family function that required their presence.\n"
        f"  Student missed the bus and had no alternate transport.\n"
        f"  Student was attending a relative's funeral.\n"
        f"  Student did not provide a clear reason."
    )

    try:
        resp = hf_client.chat.completions.create(
            model="Qwen/Qwen2.5-7B-Instruct",
            messages=[
                {"role": "system",
                 "content": "You are a multilingual assistant who understands Hindi, Marathi, and English fluently. "
                            "You always respond in formal English only."},
                {"role": "user", "content": prompt}
            ],
            max_tokens=80,
            temperature=0.1
        )
        return resp.choices[0].message.content.strip()
    except Exception as e:
        print(f"⚠️  AI Error (reason): {e}")
        return f"Raw response (AI unavailable): {raw_text}"


# ==========================================
# 8. Twilio Call Initiator
# ==========================================
def make_call(student_id, student_phone, student_name):
    """
    Initiates a Twilio outbound call.
    Twilio fetches TwiML live from our Flask server (via the ngrok URL).
    This enables two-way interaction — the inline TwiML approach does not support callbacks.
    """
    call_url = f"{ngrok_url}/call/{student_id}"
    try:
        call = twilio_client.calls.create(
            url=call_url,
            to=student_phone,
            from_=TWILIO_PHONE_FROM
        )
        return True, call.sid
    except Exception as e:
        return False, str(e)


# ==========================================
# 9. Results Saver
# ==========================================
def save_results(df, original_path):
    """
    Writes 'Raw_Response' and 'Reason' back into the DataFrame and saves a new Excel file.
    The original file is NOT overwritten.
    Output: <original_name>_with_reasons.xlsx
    """
    # Ensure columns exist
    df['Raw_Response'] = df.get('Raw_Response', '')
    df['Reason']       = df.get('Reason', '')

    for sid, data in call_data.items():
        idx = data.get('df_index')
        if idx is not None:
            df.at[idx, 'Raw_Response'] = data.get('raw_response', '')
            df.at[idx, 'Reason']       = data.get('reason', '')

    df.drop(columns=['Status_Clean'], errors='ignore', inplace=True)

    base, _     = os.path.splitext(original_path)
    output_path = f"{base}_with_reasons.xlsx"
    df.to_excel(output_path, index=False)

    print(f"\n💾 Results saved → {os.path.basename(output_path)}")
    print(f"   Full path: {output_path}")
    return output_path


# ==========================================
# 10. Main Processing Loop
# ==========================================
def process_absences(df, original_path):
    if df is None:
        return

    df['Status_Clean'] = df['Status'].astype(str).str.strip().str.lower()
    absent_df    = df[df['Status_Clean'] == 'absent']
    absent_count = len(absent_df)

    if absent_count == 0:
        print("\n🎉 No absent students found. Nothing to do.")
        print("=" * 55 + "\n")
        return

    print(f"\n📋 Found {absent_count} absent student(s) out of {len(df)} records.")

    # ── Setup Flask + ngrok ──────────────────────────────────
    print("\n" + "=" * 55)
    setup_ngrok_and_flask()
    print("=" * 55)

    success_count   = 0
    failed_students = []

    # ────────────────────────────────────────────────────────
    # PHASE 1 — Generate scripts & initiate all calls
    # ────────────────────────────────────────────────────────
    print(f"\n📞 PHASE 1 — Calling {absent_count} student(s)...\n")

    for i, (index, row) in enumerate(absent_df.iterrows(), start=1):
        name          = str(row['Name']).strip()
        phone         = str(row['Phone']).strip()
        prev_absences = int(row['Previous_Absences'])

        # Ensure E.164 format (+91 for India)
        if not phone.startswith('+'):
            phone = '+91' + phone.lstrip('0')

        student_id = str(uuid.uuid4())
        progress   = f"[{i}/{absent_count}]"

        print(f"{progress} 🤖 Generating script for {name}  (past absences: {prev_absences})...")
        script = generate_call_script(name, prev_absences)
        preview = script[:90] + ('...' if len(script) > 90 else '')
        print(f"         Script: \"{preview}\"")

        # Register in shared state BEFORE making the call
        call_data[student_id] = {
            'name':         name,
            'phone':        phone,
            'script':       script,
            'df_index':     index,
            'raw_response': '',
            'reason':       '',
            'confidence':   '',
            'event':        threading.Event()
        }

        print(f"{progress} 📞 Placing call to {name} ({phone})...")
        ok, result = make_call(student_id, phone, name)

        if ok:
            print(f"         ✅ Call placed  — SID: {result}")
            success_count += 1
        else:
            print(f"         ❌ Call FAILED  — {result}")
            failed_students.append(name)
            # Mark as failed so Phase 2 doesn't wait for it
            call_data[student_id]['raw_response'] = 'CALL_FAILED'
            call_data[student_id]['reason']       = 'Call could not be placed.'
            call_data[student_id]['event'].set()

        print("-" * 55)
        if i < absent_count:
            time.sleep(1.5)   # Respect Twilio rate limits

    # ────────────────────────────────────────────────────────
    # PHASE 2 — Wait for student responses (parallel wait)
    # ────────────────────────────────────────────────────────
    print(f"\n⏳ PHASE 2 — Waiting for responses "
          f"(up to {RESPONSE_TIMEOUT_SECS}s per student)...\n")

    for sid, data in call_data.items():
        name     = data['name']
        received = data['event'].wait(timeout=RESPONSE_TIMEOUT_SECS)

        if not received:
            # Timeout — student never spoke
            data['raw_response'] = 'NO_RESPONSE'
            data['reason']       = 'No spoken response received within the timeout period.'
            print(f"   ⏰ {name}: Timed out — no response.")
            continue

        raw = data['raw_response']

        if raw in ('CALL_FAILED', ''):
            # Call failed or Twilio got empty speech
            if raw == '':
                data['raw_response'] = 'SILENT'
                data['reason']       = 'Student was silent or speech was not detected.'
                print(f"   🔇 {name}: No speech detected.")
            continue  # Already handled above for CALL_FAILED

        # ── Analyze the student's multilingual response ──
        print(f"   🔍 Analyzing [{name}]'s response: \"{raw}\"")
        reason         = analyze_reason(raw, name)
        data['reason'] = reason
        print(f"   ✔️  English summary: \"{reason}\"")

    # ────────────────────────────────────────────────────────
    # PHASE 3 — Save updated Excel
    # ────────────────────────────────────────────────────────
    print("\n" + "=" * 55)
    save_results(df, original_path)

    # ── Final Summary ────────────────────────────────────────
    responded = sum(
        1 for d in call_data.values()
        if d['raw_response'] not in ('', 'CALL_FAILED', 'NO_RESPONSE', 'SILENT')
    )

    print(f"\n📊 FINAL SUMMARY")
    print(f"   {'Total Records:':<30} {len(df)}")
    print(f"   {'Absent Students:':<30} {absent_count}")
    print(f"   {'Calls Placed:':<30} {success_count}")
    print(f"   {'Spoken Responses Received:':<30} {responded} / {success_count}")
    if failed_students:
        print(f"   {'Failed Calls:':<30} {', '.join(failed_students)}")
    print("=" * 55 + "\n")


# ==========================================
# 11. Entry Point
# ==========================================
if __name__ == "__main__":
    print("=" * 55)
    print("  📞 Zeal College — AI Two-Way Absence Caller  ")
    print("     Supports: Hindi  •  English  •  Marathi   ")
    print("=" * 55 + "\n")

    attendance_df, file_path = get_attendance_data()
    if attendance_df is not None:
        process_absences(attendance_df, file_path)