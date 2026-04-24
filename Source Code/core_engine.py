import os
import time
import threading
import uuid
import pandas as pd
from flask import Flask, request, Response
from huggingface_hub import InferenceClient
from twilio.rest import Client as TwilioClient
from twilio.twiml.voice_response import VoiceResponse, Gather
from mailjet_rest import Client as MailjetClient

# Import dependencies
from config_manager import load_config
from report_generator import generate_pdf_report

# ==========================================
# 1. Global State for Flask / Twilio
# ==========================================
flask_app = Flask(__name__)
call_data = {}   # { student_id: { ... } }
ngrok_url = None
engine_config = {}

flask_thread = None

# ==========================================
# 2. Flask Routes 
# ==========================================
@flask_app.route('/call/<student_id>', methods=['GET', 'POST'])
def serve_call_twiml(student_id):
    if student_id not in call_data:
        err = VoiceResponse()
        err.say("Sorry, a system error occurred. Goodbye.", voice='Polly.Aditi', language='en-IN')
        return Response(str(err), mimetype='text/xml')

    r = VoiceResponse()
    r.pause(length=1)  # Brief pause to ensure the call connects before speaking

    gather = Gather(
        num_digits=1,
        action=f"{ngrok_url}/language_select/{student_id}",
        method='POST',
        timeout=10
    )
    # Give the prompt in all 3 languages
    gather.say("Welcome to Zeal College. For English, press 1.", voice='Polly.Aditi', language='en-IN')
    gather.say("Hindi mein aage badhne ke liye, 2 dabaye.", voice='Polly.Aditi', language='hi-IN')
    # Using hi-IN for Marathi pronunciation approximation since Aditi is widely supported
    gather.say("Marathi sathi, 3 dabaa.", voice='Polly.Aditi', language='hi-IN') 
    
    r.append(gather)
    
    # Fallback if no digit pressed (default to English logic)
    r.redirect(f"{ngrok_url}/language_select/{student_id}?Digits=1")
    return Response(str(r), mimetype='text/xml')

@flask_app.route('/language_select/<student_id>', methods=['GET', 'POST'])
def language_select(student_id):
    if student_id not in call_data:
        err = VoiceResponse()
        err.say("System error. Goodbye.", voice='Polly.Aditi', language='en-IN')
        return Response(str(err), mimetype='text/xml')

    digit_pressed = request.values.get('Digits', '1').strip()
    data = call_data[student_id]

    lang = 'en-IN'
    if digit_pressed == '2':
        lang = 'hi-IN'
    elif digit_pressed == '3':
        lang = 'mr-IN'

    data['selected_lang'] = lang

    # Generate script on the fly based on the language selected
    try:
        script = generate_call_script(data['hf_client'], data['name'], data['prev_ab'], lang)
    except Exception as e:
        script = "System error formatting the reason. Goodbye."

    r = VoiceResponse()
    v = 'Polly.Aditi' if lang in ['hi-IN', 'en-IN'] else '' # Twilio defaults voice when left blank for mr-IN
    
    # Speak the generated message
    if v:
        r.say(script, voice=v, language=lang)
    else:
        r.say(script, language=lang)

    # Gather their spoken reason in their exact language
    gather = Gather(
        input='speech',
        action=f"{ngrok_url}/gather/{student_id}",
        method='POST',
        language=lang,
        speech_timeout='auto',
        timeout=10
    )
    
    if lang == 'hi-IN':
        prompt_txt = 'Kripaya apni anupasthiti ka karan bataayen.'
    elif lang == 'mr-IN':
        prompt_txt = 'Krupaya tumchya anupasthitiche karan sanga.'
    else:
        prompt_txt = 'Please state your reason for absence.'

    if v:
        gather.say(prompt_txt, voice=v, language=lang)
    else:
        gather.say(prompt_txt, language=lang)
        
    r.append(gather)
    
    if v:
        r.say('Humein aapka jawab nahi mila. Dhanyavaad. Namaste.', voice=v, language=lang if lang != 'mr-IN' else 'hi-IN')
    else:
        r.say('Humein aapka jawab nahi mila. Dhanyavaad. Namaste.', language=lang)
        
    return Response(str(r), mimetype='text/xml')

@flask_app.route('/gather/<student_id>', methods=['POST'])
def handle_gather(student_id):
    speech_result = request.form.get('SpeechResult', '').strip()
    lang = 'en-IN'
    if student_id in call_data:
        entry = call_data[student_id]
        entry['raw_response'] = speech_result
        entry['event'].set()
        lang = entry.get('selected_lang', 'en-IN')
        
    r = VoiceResponse()
    v = 'Polly.Aditi' if lang in ['hi-IN', 'en-IN'] else ''
    
    msg_en = 'Thank you. Your response is recorded. Goodbye.'
    msg_hi = 'Shukriya. Aapka jawab record ho gaya hai. Dhanyavaad.'
    msg_mr = 'Dhanyavaad. Tumche uttar nondavle ahe. Namaste.'

    if lang == 'hi-IN':
        final_msg = msg_hi
    elif lang == 'mr-IN':
        final_msg = msg_mr
    else:
        final_msg = msg_en
        
    if v:
        r.say(final_msg, voice=v, language=lang)
    else:
        r.say(final_msg, language=lang)
        
    return Response(str(r), mimetype='text/xml')

# ==========================================
# 3. Engine Functions
# ==========================================
def _run_flask(port):
    import logging
    logging.getLogger('werkzeug').setLevel(logging.ERROR)
    flask_app.run(port=port, threaded=True, use_reloader=False, debug=False)

def setup_ngrok_and_flask(log_callback):
    """Start Flask and Ngrok."""
    global ngrok_url, flask_thread
    port = 5000
    if flask_thread is None or not flask_thread.is_alive():
        log_callback("🌐 Starting local Flask server...")
        flask_thread = threading.Thread(target=_run_flask, args=(port,), daemon=True)
        flask_thread.start()
        time.sleep(1.5)

    try:
        from pyngrok import ngrok as pyngrok, conf
        conf.get_default().auth_token = engine_config.get("NGROK_AUTH_TOKEN")
        tunnel = pyngrok.connect(port, proto="http")
        raw_url = tunnel.public_url
        ngrok_url = raw_url.replace('http://', 'https://') if raw_url.startswith('http://') else raw_url
        log_callback(f"✅ ngrok active → {ngrok_url}")
        return True
    except Exception as e:
        log_callback(f"❌ ngrok setup failed: {e}")
        return False

def get_static_fallback(name, previous_absences, lang):
    """Fallback static templates if AI generation times out."""
    if lang == 'hi-IN':
        if previous_absences == 0:
            return f"Namaste {name}. Aapko aaj Zeal College mein anupasthit darj kiya gaya hai. Kripaya apne portal par jankari dekhein. Dhanyavaad."
        elif previous_absences <= 2:
            return f"Namaste {name}. Aap aaj Zeal College mein anupasthit the. Aapki kul anupasthiti {previous_absences} ho gayi hai. Niyamit upastithi zaroori hai. Dhanyavaad."
        else:
            return f"Namaste {name}. Aap aaj anupasthit the. Aapki kul anupasthiti ghabhir roop se {previous_absences} ho gayi hai. Aapko kal Jadhav Sir se milna anivarya hai. Dhanyavaad."
    elif lang == 'mr-IN':
        if previous_absences == 0:
            return f"Namaskar {name}. Tumi aaj Zeal College madhye gairhajar hotnat. Krupaya portal varil mahiti tpasun paha. Dhanyavaad."
        elif previous_absences <= 2:
            return f"Namaskar {name}. Tumi aaj gairhajar hotnat. Tumchi ekun gairhajeri {previous_absences} jhali ahe. Roj upastithi mahatvachi ahe. Dhanyavaad."
        else:
            return f"Namaskar {name}. Tumi aaj gairhajar hotnat. Tumchi ekun gairhajeri {previous_absences} itki ahe, ji atik gabhir ahe. Udya Jadhav Siranna bhetne anivarya ahe. Dhanyavaad."
    else:
        if previous_absences == 0:
            return f"Hello, {name}. You were marked absent at Zeal College today. Please check the portal for updates. Thank you."
        elif previous_absences <= 2:
            return f"Hello, {name}. You were absent today. Your total absences are now {previous_absences}. Regular attendance is critical. Thank you."
        else:
            return f"Hello, {name}. You were absent today, bringing your total to a critical {previous_absences} absences. You must meet Jadhav Sir tomorrow strictly. Goodbye."

def generate_call_script(hf_client, name, previous_absences, lang='en-IN'):
    lang_mapping = {
        'en-IN': 'English',
        'hi-IN': 'Hindi (in Latin script transliteration or pure Devanagari script)',
        'mr-IN': 'Marathi (in Marathi script)'
    }
    target_lang = lang_mapping.get(lang, 'English')

    if previous_absences == 0:
        instructions = f"Write a very short spoken phone call message for {name}. Rule 1: Output only in {target_lang}. Rule 2: Start EXACTLY with translating 'Hello, {name}'. Rule 3: Under 60 words. Rule 4: Say they were marked absent at Zeal College today for the first time. Rule 5: Ask to check portal. Rule 6: End politely."
    elif previous_absences <= 2:
        instructions = f"Write a very short spoken phone call message for {name}. Rule 1: Output only in {target_lang}. Rule 2: Start EXACTLY with translating 'Hello, {name}'. Rule 3: Under 60 words. Rule 4: Say they were absent today at Zeal College; total absences are now {previous_absences}. Rule 5: Remind regular attendance is critical. Rule 6: End politely."
    else:
        instructions = f"Write a short, serious, urgent spoken phone call message for {name}. Rule 1: Output only in {target_lang}. Rule 2: Start EXACTLY with translating 'Hello, {name}'. Rule 3: Under 75 words. Rule 4: Absent today, critical total {previous_absences} absences. Rule 5: MUST meet Jadhav Sir tomorrow (compulsory). Rule 6: Warn consequences."

    try:
        resp = hf_client.chat.completions.create(
            model="Qwen/Qwen2.5-7B-Instruct",
            messages=[
                {"role": "system", "content": "You are a strict automated system generating phone call scripts. Follow every rule exactly. Output ONLY the translated spoken words - NO LABELS."},
                {"role": "user", "content": instructions}
            ], max_tokens=150, temperature=0.2
        )
        return resp.choices[0].message.content.strip()
    except Exception as e:
        print(f"Fallback trigged: {e}")
        return get_static_fallback(name, previous_absences, lang)

def generate_ai_email_body(hf_client, name, previous_absences):
    if previous_absences == 0:
        instructions = f"Draft an email to {name}. Rule 1: 'Dear {name},'. Rule 2: 7 sentences. Rule 3: Absent today first time, ask if well. Rule 4: Check portal. Rule 5: End after 7th sentence. NO sign-offs."
    elif previous_absences <= 2:
        instructions = f"Draft a firm email to {name}. Rule 1: 'Dear {name},'. Rule 2: 7 sentences. Rule 3: Absent today, total {previous_absences}. Rule 4: Attendance is crucial. Rule 5: NO sign-offs."
    else:
        instructions = f"Draft a severe, urgent email to {name}. Rule 1: 'Dear {name},'. Rule 2: 10 sentences. Rule 3: Absent today, total {previous_absences}. Rule 4: Meet Jadhav Sir strictly compulsory. Rule 5: NO sign-offs. Rule 6: End with 'Zeal Attendance Section.'"

    try:
        resp = hf_client.chat.completions.create(
            model="Qwen/Qwen2.5-7B-Instruct",
            messages=[
                {"role": "system", "content": "You are a strict automated system. Follow the user's rules exactly. Never add extra commentary."},
                {"role": "user", "content": instructions}
            ], max_tokens=150, temperature=0.3
        )
        return resp.choices[0].message.content.strip()
    except:
        return f"Dear {name},\n\nYou were marked absent today. Total absences: {previous_absences}. You must meet Jadhav Sir tomorrow compulsory.\n\nZeal Attendance Section."

def analyze_reason(hf_client, raw_text, student_name):
    if not raw_text or raw_text.strip() == '':
        return "No reason provided by student."
    prompt = f"Student {student_name} said: \"{raw_text}\"\n1. Understand meaning in Hindi/Marathi/English.\n2. Write ONE professional English sentence summarising reason.\n3. ONLY that sentence."
    try:
        resp = hf_client.chat.completions.create(
            model="Qwen/Qwen2.5-7B-Instruct",
            messages=[
                {"role": "system", "content": "You are a multilingual assistant. Respond in formal English only."},
                {"role": "user", "content": prompt}
            ], max_tokens=80, temperature=0.1
        )
        return resp.choices[0].message.content.strip()
    except:
        return f"Raw response: {raw_text}"

def send_email(mailjet_client, student_email, student_name, body):
    data = {'Messages': [{
        "From": {"Email": engine_config.get("SENDER_EMAIL"), "Name": engine_config.get("SENDER_NAME")},
        "To": [{"Email": student_email, "Name": student_name}],
        "Subject": "Attendance Notice: Absent Today",
        "TextPart": body
    }]}
    res = mailjet_client.send.create(data=data)
    return res.status_code == 200


# ==========================================
# 4. Main Execution
# ==========================================
def run_attendance_workflow(df, filepath, enable_calls, enable_emails, log_cb, progress_cb, completion_cb, target_date):
    try:
        global call_data, engine_config
        call_data.clear()
        
        # Load keys
        engine_config = load_config()
        
        log_cb("Initializing AI Clients...")
        hf_client = InferenceClient(api_key=engine_config.get("HF_API_TOKEN"))
        
        twilio_client = None
        mailjet_client = None
        
        if enable_calls:
            twilio_client = TwilioClient(engine_config.get("TWILIO_ACCOUNT_SID"), engine_config.get("TWILIO_AUTH_TOKEN"))
            if not setup_ngrok_and_flask(log_cb):
                log_cb("Aborting Calls: Ngrok failed.")
                enable_calls = False
                
        if enable_emails:
            mailjet_client = MailjetClient(auth=(engine_config.get("MAILJET_API_KEY"), engine_config.get("MAILJET_API_SECRET")), version='v3.1')

        # Identify date columns (logic matches main_app.py)
        non_date_cols = [
            'Name', 'Phone', 'Email', 'Status', 
            'Previous_Absences', 'Previous Absence', 'Previous Absences',
            'Total_Absence', 'Total Absence', 'Total Absences',
            'Reason_History', 'Raw_Response', 'Reason'
        ]
        date_cols = [col for col in df.columns if col not in non_date_cols]
        
        if target_date not in date_cols:
            log_cb(f"❌ Error: Target date {target_date} not found in sheet!")
            completion_cb()
            return

        # Absents for the specific target date
        absents = df[df[target_date].astype(str).str.strip().str.upper() == 'A']
        absent_count = len(absents)
        
        if absent_count == 0:
            log_cb("🎉 No absent students found.")
            progress_cb(1.0)
            completion_cb()
            return
            
        log_cb(f"📋 Found {absent_count} absent student(s). Starting...")
        
        report_records = []
        calls_made = 0
        emails_sent = 0
        
        for i, (index, row) in enumerate(absents.iterrows(), start=1):
            name = str(row['Name']).strip()
            phone = str(row['Phone']).strip()
            email = str(row.get('Email', '')).strip()
            
            # Calculate total absences in the month up to target_date
            # We take columns in date_cols until we find target_date
            relevant_dates = []
            for d in date_cols:
                relevant_dates.append(d)
                if d == target_date:
                    break
            
            # Count 'A's for this row across relevant dates
            monthly_count = 0
            for d in relevant_dates:
                if str(row[d]).strip().upper() == 'A':
                    monthly_count += 1
            
            # Start with previous absences from the sheet if available
            prev_ab_val = 0
            prev_col_names = ['Previous_Absences', 'Previous Absence', 'Previous Absences']
            for pc in prev_col_names:
                if pc in row:
                    try:
                        val = row[pc]
                        prev_ab_val = int(val) if pd.notnull(val) else 0
                    except:
                        prev_ab_val = 0
                    break
            
            total_ab = monthly_count + prev_ab_val
            
            if not phone.startswith('+'):
                phone = '+91' + phone.lstrip('0')
                
            record = {"name": name, "call_placed": False, "email_sent": False, "reason": f"Absence on {target_date}. Total: {total_ab}"}
            
            log_cb(f"[{i}/{absent_count}] Processing {name}...")
            
            call_answered_and_reasoned = False
            reason_text = ""
            raw_eval = ""

            # 1. Place Call
            if enable_calls:
                student_id = str(uuid.uuid4())
                call_data[student_id] = {
                    'name': name,
                    'prev_ab': total_ab,
                    'hf_client': hf_client,
                    'script': '', 
                    'event': threading.Event(), 
                    'raw_response': '',
                    'selected_lang': 'en-IN'
                }
                
                try:
                    call = twilio_client.calls.create(url=f"{ngrok_url}/call/{student_id}", to=phone, from_=engine_config.get("TWILIO_PHONE_FROM"))
                    log_cb(f"  📞 Call placed to {phone} (SID: {call.sid}). Waiting for response...")
                    calls_made += 1
                    record["call_placed"] = True
                    
                    received = call_data[student_id]['event'].wait(timeout=90)
                    if received:
                        raw = call_data[student_id]['raw_response']
                        if raw and raw not in ('CALL_FAILED', 'SILENT', 'NO_RESPONSE'):
                            reason_text = analyze_reason(hf_client, raw, name)
                            log_cb(f"  ✔️ Speech detected. Extracted Reason: {reason_text}")
                            call_answered_and_reasoned = True
                            raw_eval = raw
                        else:
                            log_cb(f"  🔇 No valid speech detected from {name}.")
                            reason_text = "Call placed but no valid speech."
                    else:
                        log_cb(f"  ⏰ Timeout: {name} did not provide a reason.")
                        reason_text = "Call placed but timed out."
                except Exception as e:
                    log_cb(f"  ❌ Call failed: {e}")
                    reason_text = "Call failed to connect."

            # 2. Email Fallback
            # Send email IF emails are enabled AND (calls were disabled OR the call was not answered properly)
            if enable_emails and email and email != 'nan':
                if not enable_calls or not call_answered_and_reasoned:
                    log_cb(f"  ✉️ Generating and sending email to {email}...")
                    body = generate_ai_email_body(hf_client, name, total_ab)
                    if send_email(mailjet_client, email, name, body):
                        log_cb(f"  ✅ Email sent successfully to {name}.")
                        emails_sent += 1
                        record["email_sent"] = True
                        if not reason_text or reason_text.startswith("Call"):
                            reason_text += " | Warning email automatically sent."
                    else:
                        log_cb(f"  ❌ Failed to send email to {name}.")

            record["reason"] = reason_text
            report_records.append(record)
            
            # Save to DF (Append to History)
            df.at[index, 'Raw_Response'] = raw_eval
            
            # Update Reason History
            history_col = 'Reason_History'
            existing_history = str(row.get(history_col, ''))
            if existing_history == 'nan' or existing_history.strip() == '':
                new_history = f"[{target_date}]: {reason_text}"
            else:
                new_history = f"{existing_history} | [{target_date}]: {reason_text}"
            
            df.at[index, history_col] = new_history
            
            # Sync Total Absence column if it exists
            for tac in ['Total Absence', 'Total Absences', 'Total_Absence']:
                if tac in df.columns:
                    df.at[index, tac] = total_ab
                    break

            progress_cb(i / absent_count)

        # Cleanup and Save back to SOURCE file
        log_cb(f"\n💾 Updating source file: {os.path.basename(filepath)}...")
        
        if filepath.lower().endswith('.csv'):
            df.to_csv(filepath, index=False)
        else:
            df.to_excel(filepath, index=False)
            
        log_cb("   ✅ File updated successfully.")
        
        log_cb("\n📄 Generating PDF Report...")
        out_pdf = generate_pdf_report(report_records, absent_count, calls_made, emails_sent, filepath)
        log_cb(f"   Report Saved → {out_pdf}")
        
        log_cb("\n✅ All done!")
        completion_cb()
        
    except Exception as e:
        log_cb(f"\n❌ FATAL ERROR: {str(e)}")
        completion_cb()
