import os
from dotenv import load_dotenv, set_key

ENV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")

def load_config():
    """Loads variables from the .env file."""
    if not os.path.exists(ENV_PATH):
        # Create an empty .env file if it doesn't exist
        with open(ENV_PATH, "w") as f:
            f.write("")
    
    # Reload the environment to ensure we have the latest
    load_dotenv(dotenv_path=ENV_PATH, override=True)

    return {
        "HF_API_TOKEN": os.getenv("HF_API_TOKEN", ""),
        "TWILIO_ACCOUNT_SID": os.getenv("TWILIO_ACCOUNT_SID", ""),
        "TWILIO_AUTH_TOKEN": os.getenv("TWILIO_AUTH_TOKEN", ""),
        "TWILIO_PHONE_FROM": os.getenv("TWILIO_PHONE_FROM", ""),
        "NGROK_AUTH_TOKEN": os.getenv("NGROK_AUTH_TOKEN", ""),
        "MAILJET_API_KEY": os.getenv("MAILJET_API_KEY", ""),
        "MAILJET_API_SECRET": os.getenv("MAILJET_API_SECRET", ""),
        "SENDER_EMAIL": os.getenv("SENDER_EMAIL", ""),
        "SENDER_NAME": os.getenv("SENDER_NAME", "Zeal College Attendance Office")
    }

def save_config(config_dict):
    """Saves variables to the .env file."""
    if not os.path.exists(ENV_PATH):
        with open(ENV_PATH, "w") as f:
            f.write("")
            
    for key, value in config_dict.items():
        set_key(ENV_PATH, key, value)
    
    # Reload after saving
    load_dotenv(dotenv_path=ENV_PATH, override=True)
