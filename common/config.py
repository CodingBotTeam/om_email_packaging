import os
from pathlib import Path
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Resolve the project root dynamically so the config works on any machine
BASE_DIR = Path(__file__).resolve().parent.parent

# 1. OpenAI
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")

# IMPORTANT: Get these values from https://business.facebook.com/latest/whatsapp_manager/phone_numbers/
WHATSAPP_API_VERSION = os.getenv("WHATSAPP_API_VERSION", "v20.0")
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "")

ADMIN_WHATSAPP_NUMBERS = [
    "919811283044",
    "919560940059"    # partner / backup phone
]

# WhatsApp API URLs
WHATSAPP_API_URL = f"https://graph.facebook.com/{WHATSAPP_API_VERSION}/{WHATSAPP_PHONE_NUMBER_ID}/messages"

# Webhook configuration for receiving WhatsApp messages
WEBHOOK_VERIFY_TOKEN = os.getenv("WEBHOOK_VERIFY_TOKEN", "om_packaging_verify_2025")
WEBHOOK_PORT = int(os.getenv("PORT", 8000))
# Check for required environment variables
REQUIRED_ENV_VARS = {
    "OPENAI_API_KEY": OPENAI_API_KEY,
    "WHATSAPP_PHONE_NUMBER_ID": WHATSAPP_PHONE_NUMBER_ID,
    "WHATSAPP_ACCESS_TOKEN": WHATSAPP_ACCESS_TOKEN,
}

missing = [name for name, value in REQUIRED_ENV_VARS.items() if value is None or value == ""]
if missing:
    raise EnvironmentError(f"Missing required environment variables: {', '.join(missing)}")

# OpenAI GPT Configuration
GPT_CONFIG = {
    "model": "gpt-4o-mini",
    "max_tokens": 1500,
    "temperature": 0.0 
}

# Google Sheets Configuration
SHEETS_CONFIG = {
    "spreadsheet_id": None,
    "spreadsheet_name": os.getenv("SPREADSHEET_NAME", "Email Automation"),
    "tabs": {
        "indiamart_leads": "IndiaMART_Leads",
        "orders": "Production_Orders",
        "samples": "Sample_Requests",
        "rfqs": "RFQ_Tracker"
    }
}

# Secrets folder is now at Email_automation/secrets/
SECRETS_DIR = Path(os.getenv("SECRETS_DIR", BASE_DIR / "secrets")).resolve()

SPREADSHEET_ID_FILE = Path(os.getenv("SPREADSHEET_ID_FILE", SECRETS_DIR / "spreadsheet_id.json"))
TRACKING_DATA_FILE = Path(os.getenv("TRACKING_DATA_FILE", SECRETS_DIR / "tracking_data.json"))
# Note: The file is named 'credential.json' not 'credentials.json'
GOOGLE_CREDENTIALS_FILE = Path(os.getenv("GOOGLE_CREDENTIALS_FILE", SECRETS_DIR / "credential.json"))
TOKEN_FILE = Path(os.getenv("TOKEN_FILE", SECRETS_DIR / "token.json"))


LAST_RUN_FILE = Path(os.getenv("LAST_RUN_FILE", SECRETS_DIR / "last_run.txt"))
# Create parent directories if they are missing (non-destructive if they exist)
LAST_RUN_FILE.parent.mkdir(parents=True, exist_ok=True)


# Gmail API Scopes+
SCOPES = [
    'https://www.googleapis.com/auth/gmail.modify',
    'https://www.googleapis.com/auth/spreadsheets',
]

# Processing Configuration
PROCESSING_CONFIG = {
    "max_emails_per_run": 10,
    "delay_between_emails": 2,
    "max_attachment_size": 10 * 1024 * 1024  # 10MB
}

# Blacklist Configuration - emails from these senders will be ignored
BLACKLIST_EMAILS = [
   "buyers@go4worldbusiness.com","Salvagebidspvtltd@gmail.com","sales4@chuangwei-hk.com","keikomrktg02@gmail.com","info@thesalvagebids.co","rwnewsletter@iiplm.com","thesalvagebids@gmail.com"
]

WHATSAPP_TEMPLATE_NAMES = {
    "production_order": "production_order_notification",     # Production orders template
    "rfq": "template_name_rfq_notification",                # RFQ tracker template (matches WhatsApp Business Manager)
    "sample": "sample_request_notification",                # Sample requests template
    "indiamart_lead": "indiamart_lead_notification",        # IndiaMART leads template
    "generic": "email_notification",                        # Generic fallback template
}

# WhatsApp Message Templates (ADMIN NOTIFICATIONS ONLY)
WHATSAPP_TEMPLATES = {
    "indiamart_lead": """🚨 *NEW INDIAMART LEAD* 🚨

*Customer:* {customer_name}
*Company:* {company}
*Product:* {product}
*Quantity:* {quantity}
*Value:* {order_value}
*Location:* {location}

✅ Added to Google Sheets""",

    "order": """📦 *NEW PRODUCTION ORDER* 📦

*Customer:* {customer_name}
*Company:* {company}
*PO Number:* {po_number}
*Product:* {product}
*Quantity:* {quantity}
*Delivery Date:* {delivery_date}
*Value:* {value}

✅ Added to Google Sheets""",

    "sample": """🧪 *NEW SAMPLE REQUEST* 🧪

*Customer:* {customer_name}
*Company:* {company}
*Product:* {product}
*Sample Type:* {sample_type}
*Quantity:* {quantity}

✅ Added to Google Sheets""",

    "rfq": """📋 *NEW RFQ RECEIVED* 📋

*Customer:* {customer_name}
*Company:* {company}
*Product:* {product}
*Quantity:* {quantity}

✅ Added to Google Sheets""",

    "tracking_update": """📬 *DISPATCH CONFIRMATION* 📬

*Customer:* {customer_name}
*Product:* {product_type}
*Tracking Number:* {tracking_number}

✅ Tracking updated in Sheets""",
    
    "whatsapp_order": """✅ *ORDER RECEIVED VIA WHATSAPP*

*Customer:* {customer}
*Product:* {product}
*Quantity:* {quantity}
*Delivery:* {delivery}

📊 Added to Production Orders""",

    "help": """📱 *Om Packaging WhatsApp Bot*

To add an order, send message like:

ORDER
Customer: [name]
Product: [product]
Quantity: [amount]
Delivery: [date]

Example:
ORDER
Customer: ABC Company
Product: 5 Ltr Drum
Quantity: 500
Delivery: 30-10-2025"""
}

# WhatsApp Order Patterns - to detect orders from WhatsApp
ORDER_PATTERNS = [
    r"order",
    r"new order",
    r"place order",
    r"booking",
    r"purchase"
]
