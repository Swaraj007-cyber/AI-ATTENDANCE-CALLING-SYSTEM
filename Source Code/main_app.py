import os
import threading
import pandas as pd
import customtkinter as ctk
from tkinter import filedialog, messagebox

from config_manager import load_config, save_config
from core_engine import run_attendance_workflow

# ----------------------------
# Set Appearance
# ----------------------------
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

class ZealAttendanceApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        
        self.title("Zeal College - Auto Caller & Emailer")
        self.geometry("900x600")
        
        # Grid config
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        
        # Setup Tabs
        self.tabview = ctk.CTkTabview(self)
        self.tabview.grid(row=0, column=0, padx=20, pady=20, sticky="nsew")
        self.tabview.add("Dashboard")
        self.tabview.add("Settings")
        
        # Build UI
        self._build_dashboard_tab()
        self._build_settings_tab()
        
        # State
        self.selected_file = None
        self.attendance_df = None
        
    def _build_dashboard_tab(self):
        tab = self.tabview.tab("Dashboard")
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_columnconfigure(1, weight=1)
        tab.grid_rowconfigure(4, weight=1)

        # File selection
        self.lbl_file = ctk.CTkLabel(tab, text="No Excel/CSV file selected.", font=("Arial", 14))
        self.lbl_file.grid(row=0, column=0, padx=20, pady=(20, 10), sticky="w")
        
        self.btn_select_file = ctk.CTkButton(tab, text="Select Attendance File", command=self.select_file)
        self.btn_select_file.grid(row=0, column=1, padx=20, pady=(20, 10), sticky="e")

        # Date Selection
        self.lbl_date = ctk.CTkLabel(tab, text="Target Date:", font=("Arial", 14))
        self.lbl_date.grid(row=1, column=0, padx=20, pady=10, sticky="w")
        
        self.date_combobox = ctk.CTkComboBox(tab, values=["No file loaded"], width=200)
        self.date_combobox.grid(row=1, column=1, padx=20, pady=10, sticky="e")
        
        # Options
        self.switch_calls = ctk.CTkSwitch(tab, text="Enable Phone Calls (Twilio)")
        self.switch_calls.grid(row=2, column=0, padx=20, pady=10, sticky="w")
        self.switch_calls.select() # Default ON
        
        self.switch_emails = ctk.CTkSwitch(tab, text="Enable Emails (Mailjet)")
        self.switch_emails.grid(row=2, column=1, padx=20, pady=10, sticky="w")
        self.switch_emails.select() # Default ON
        
        # Start button
        self.btn_start = ctk.CTkButton(tab, text="Start Processing", width=200, height=40, font=("Arial", 16, "bold"), command=self.start_processing)
        self.btn_start.grid(row=3, column=0, columnspan=2, pady=20)
        
        # Logs Box
        self.log_textbox = ctk.CTkTextbox(tab, width=800, height=250, font=("Consolas", 12))
        self.log_textbox.grid(row=4, column=0, columnspan=2, padx=20, pady=(0, 20), sticky="nsew")
        self.log_textbox.configure(state="disabled")
        
        # Progress Bar
        self.progress_bar = ctk.CTkProgressBar(tab)
        self.progress_bar.grid(row=4, column=0, columnspan=2, padx=20, pady=(0, 20), sticky="ew")
        self.progress_bar.set(0)

    def _build_settings_tab(self):
        tab = self.tabview.tab("Settings")
        config = load_config()
        self.entries = {}
        
        fields = [
            ("HF_API_TOKEN", "Hugging Face Token"),
            ("TWILIO_ACCOUNT_SID", "Twilio Account SID"),
            ("TWILIO_AUTH_TOKEN", "Twilio Auth Token"),
            ("TWILIO_PHONE_FROM", "Twilio Phone Number"),
            ("NGROK_AUTH_TOKEN", "Ngrok Auth Token"),
            ("MAILJET_API_KEY", "Mailjet API Key"),
            ("MAILJET_API_SECRET", "Mailjet Secret Key"),
            ("SENDER_EMAIL", "Sender Email (Mailjet)")
        ]
        
        for i, (key, label_text) in enumerate(fields):
            lbl = ctk.CTkLabel(tab, text=label_text)
            lbl.grid(row=i, column=0, padx=20, pady=10, sticky="e")
            entry = ctk.CTkEntry(tab, width=400)
            entry.insert(0, config.get(key, ""))
            entry.grid(row=i, column=1, padx=20, pady=10, sticky="w")
            self.entries[key] = entry
            
        self.btn_save_settings = ctk.CTkButton(tab, text="Save Settings", command=self.save_settings)
        self.btn_save_settings.grid(row=len(fields), column=0, columnspan=2, pady=30)
        
    def select_file(self):
        file_path = filedialog.askopenfilename(
            title="Select Attendance File",
            filetypes=[("Excel & CSV Files", "*.xlsx *.csv"), ("All Files", "*.*")]
        )
        if not file_path:
            return
            
        self.selected_file = file_path
        self.lbl_file.configure(text=os.path.basename(file_path))
        
        # Preview load to ensure it's valid
        try:
            if file_path.endswith('.csv'):
                df = pd.read_csv(file_path)
            else:
                df = pd.read_excel(file_path)
            df.columns = [c.strip().title() for c in df.columns]
            
            # Columns that are NOT dates
            non_date_cols = [
                'Name', 'Phone', 'Email', 'Status', 
                'Previous_Absences', 'Previous Absence', 'Previous Absences',
                'Total_Absence', 'Total Absence', 'Total Absences',
                'Raw_Response', 'Reason'
            ]
            required = ['Name', 'Phone', 'Email']
            if not all(col in df.columns for col in required):
                messagebox.showerror("Error", f"Missing columns! Must include: {required}")
                self.selected_file = None
                self.lbl_file.configure(text="Invalid file selected.")
                return
            
            # Identify date columns
            date_cols = [col for col in df.columns if col not in non_date_cols]
            if not date_cols:
                messagebox.showerror("Error", "No date columns found in the monthly sheet!")
                self.selected_file = None
                return
            
            self.date_combobox.configure(values=date_cols)
            self.date_combobox.set(date_cols[-1]) # Default to latest date

            self.attendance_df = df
            self.log_message(f"Loaded monthly file: {os.path.basename(file_path)}")
            self.log_message(f"Detected {len(date_cols)} date columns. Total students: {len(df)}.")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to load file: {e}")
            self.selected_file = None
            
    def save_settings(self):
        new_config = {key: entry.get().strip() for key, entry in self.entries.items()}
        save_config(new_config)
        messagebox.showinfo("Success", "Settings saved successfully to .env")

    def log_message(self, message):
        """Append to log window thread-safely."""
        self.log_textbox.configure(state="normal")
        self.log_textbox.insert("end", message + "\n")
        self.log_textbox.see("end")
        self.log_textbox.configure(state="disabled")
        self.update_idletasks()
        
    def update_progress(self, value):
        self.progress_bar.set(value)
        self.update_idletasks()
        
    def finish_processing(self):
        self.btn_start.configure(state="normal")
        self.btn_select_file.configure(state="normal")

    def start_processing(self):
        if self.attendance_df is None or self.selected_file is None:
            messagebox.showwarning("Warning", "Please select a valid attendance file first.")
            return
            
        enable_calls = bool(self.switch_calls.get())
        enable_emails = bool(self.switch_emails.get())
        target_date = self.date_combobox.get()
        
        if target_date == "No file loaded":
            messagebox.showwarning("Warning", "Please select a valid target date.")
            return

        if not enable_calls and not enable_emails:
            messagebox.showwarning("Warning", "You must enable at least Calls or Emails.")
            return

        # Lock UI
        self.btn_start.configure(state="disabled")
        self.btn_select_file.configure(state="disabled")
        self.progress_bar.set(0)
        self.log_textbox.configure(state="normal")
        self.log_textbox.delete("1.0", "end")
        self.log_textbox.configure(state="disabled")
        
        self.log_message(f"🚀 Starting Workflow for date: {target_date}...")
        
        # Run engine in background thread so GUI doesn't freeze
        thread = threading.Thread(
            target=run_attendance_workflow,
            args=(
                self.attendance_df,
                self.selected_file,
                enable_calls,
                enable_emails,
                self.log_message,
                self.update_progress,
                self.finish_processing,
                target_date
            ),
            daemon=True
        )
        thread.start()

if __name__ == "__main__":
    app = ZealAttendanceApp()
    app.mainloop()
