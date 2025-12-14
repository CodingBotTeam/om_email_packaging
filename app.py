import os
import re
import base64
import email
import time
import json
import io
import sys
import platform
from openai import OpenAI
from datetime import datetime, timedelta
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from typing import Dict, List, Tuple, Optional
import logging

# Import configuration
from common import config
from common import s3_state

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
)
logger = logging.getLogger(__name__)
# Set to DEBUG for more detailed validation logging
# logger.setLevel(logging.DEBUG)

# Import WhatsApp handler for notifications
try:
    from whatsapp_handler import get_whatsapp_handler, send_whatsapp_notification, send_tracking_update
    whatsapp_enabled = True
    logger.info("WhatsApp handler loaded successfully")
except ImportError as e:
    logger.warning(f"WhatsApp handler not available: {e}")
    whatsapp_enabled = False

# Initialize OpenAI client
openai_client = None
if config.OPENAI_API_KEY and config.OPENAI_API_KEY != "YOUR_OPENAI_API_KEY":
    try:
        openai_client = OpenAI(api_key=config.OPENAI_API_KEY)
        logger.info("OpenAI client initialized successfully")
    except Exception as e:
        logger.error(f"Failed to initialize OpenAI client: {e}")
        sys.exit(1)
else:
    logger.error("OpenAI API key not set. Please set the OPENAI_API_KEY environment variable or update config.py.")
    sys.exit(1)

# --- CORE FUNCTIONS ---
redirect_uri = "https://4dd58134cfcc.ngrok-free.app/oauth2callback"

def authenticate_google_apis():
    """Authenticates with Google APIs and returns service clients."""
    creds = None
    
    # Check if credentials file exists
    if not os.path.exists(config.GOOGLE_CREDENTIALS_FILE):
        logger.error(f"Google credentials file not found: {config.GOOGLE_CREDENTIALS_FILE}")
        raise FileNotFoundError(f"Google credentials file not found: {config.GOOGLE_CREDENTIALS_FILE}")
    
    if os.path.exists(config.TOKEN_FILE):
        try:
            creds = Credentials.from_authorized_user_file(config.TOKEN_FILE, config.SCOPES)
        except Exception as e:
            logger.warning(f"Error loading existing token: {e}")

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as e:
                logger.warning(f"Error refreshing token: {e}")
                creds = None
        
        if not creds:
            try:
                flow = InstalledAppFlow.from_client_secrets_file(
                    config.GOOGLE_CREDENTIALS_FILE, config.SCOPES
                )

                # Always use copy-and-paste (out-of-band) flow so the auth URL
                # can be forwarded to the mailbox owner on any device.
                flow.redirect_uri = "urn:ietf:wg:oauth:2.0:oob"
                auth_url, _ = flow.authorization_url(
                    prompt="consent",
                    access_type="offline",
                )

                banner = "=" * 72
                print(
                    f"\n\033[92m{banner}\n"
                    "STEP 1: Send the URL below to the mailbox owner and ask them to open it,\n"
                    "grant access, and copy the one-time code that Google shows.\n\n"
                    f"{auth_url}\n{banner}\033[0m\n"
                )

                code = input("STEP 2: Paste the authorisation code here and press Enter: ").strip()
                flow.fetch_token(code=code)
                creds = flow.credentials
            except Exception as e:
                logger.error(f"Error during Google OAuth flow: {e}")
                raise
        
        try:
            with open(config.TOKEN_FILE, 'w') as token:
                token.write(creds.to_json())
        except Exception as e:
            logger.warning(f"Error saving token: {e}")

    try:
        gmail_service = build('gmail', 'v1', credentials=creds)
        sheets_service = build('sheets', 'v4', credentials=creds)
        drive_service = build('drive', 'v3', credentials=creds)
        return gmail_service, sheets_service, drive_service
    except Exception as e:
        logger.error(f"Error building Google API services: {e}")
        raise

# --- EMAIL CLASSIFICATION & DATA EXTRACTION USING GPT ---

def classify_email_with_gpt(subject: str, body: str, from_email: str) -> str:
    """Uses GPT to classify an email into one of the specified categories or 'other'."""
    if not openai_client:
        logger.error("OpenAI client not available for email classification.") 
        return "other"

    # Increase body content for better context
    email_content = f"Subject: {subject}\nFrom: {from_email}\nBody: {body[:8000]}"
    prompt = f"""
    You are an email classification system for Om Packaging - we manufacture square fibre drums, cylindrical drums, paper cores and spools.
    
    Classify this email into EXACTLY ONE category: "indiamart_lead", "order", "sample", "rfq", or "other"
    
    STRICT CLASSIFICATION RULES:
    
    1. "indiamart_lead": 
       - ONLY if from IndiaMART platform (check sender domain)
       - Has IndiaMART inquiry format
    
    2. "order": 
       - MUST have: PO number, order confirmation, or production schedule
       - Keywords: "PO#", "Purchase Order", "Order Number", "Please proceed"
       - If asking for quote but no PO → classify as "rfq"
    
    3. "sample": 
       - Requesting product samples for testing
       - Keywords: "send sample", "sample request", "trial"
    
    4. "rfq": 
       - Sender ASKING US for price/quote
       - Keywords: "please quote", "send quotation", "what is price", "need pricing", "enquiry", "inquiry"
       - If they're SENDING their quote to us → "other"
    
    5. "other": 
       - Quotations sent TO us
       - Invoice upload requests (not orders)
       - Marketing emails
       - Follow-ups without clear action
       - Emails not related to our products
    
    DECISION LOGIC:
    - "quote" in subject + asking for OUR price → "rfq"
    - "quote" in subject + sending THEIR price → "other"
    - "invoice" + asking to upload → "other"
    - "invoice" + with PO number → "order"
    - Mentions order but no PO + asking price → "rfq"
    
    Analyze full context, not just keywords. Consider if email relates to our drum/cores business.
    
    Respond with only the category name in lowercase.

    Email:
    {email_content}
    """
    try:
        response = openai_client.chat.completions.create(
            model=config.GPT_CONFIG["model"],
            messages=[
                {"role": "system", "content": "You are an expert email classifier. Respond only with the exact category name."},
                {"role": "user", "content": prompt}
            ],
            max_tokens=10,
            temperature=config.GPT_CONFIG["temperature"]
        )
        classification = response.choices[0].message.content.strip().lower()
        valid_categories = ["indiamart_lead", "order", "sample", "rfq", "other"]
        if classification in valid_categories:
            logger.info(f"Email classified as: {classification}")
            return classification
        else:
            logger.warning(f"Invalid classification '{classification}'. Defaulting to 'other'")
            return "other"
    except Exception as e:
        logger.error(f"Error calling OpenAI API for classification: {e}")
        return "other"

# REMOVED: validate_and_reclassify_email function - redundant and cost-prone
# Classification is already done once, and full context is used in data extraction

def extract_text_from_attachment_with_openai(attachment_content: bytes, filename: str) -> str:
    """Extract text from PDF or image attachment using OpenAI's vision API.
    
    Args:
        attachment_content: The binary content of the attachment
        filename: Name of the attachment file
        
    Returns:
        Extracted text from the attachment
    """
    if not openai_client:
        logger.error("OpenAI client not available for attachment extraction.")
        return ""
    
    try:
        from io import BytesIO
        from PIL import Image
        
        # Determine file extension
        file_ext = filename.lower().split('.')[-1] if '.' in filename else ''
        
        # Create prompt for text extraction
        prompt = """Extract ALL text content from this document/image. 
        This might be a scanned document, invoice, purchase order, or other business document.
        Include all information such as:
        - Headers and titles
        - All visible text
        - Tables and their data
        - Numbers, codes, and identifiers
        - PO numbers, order details, dates
        - Customer and company information
        - Product details
        - Any handwritten text if present
        
        Return the extracted text in a clear, organized format."""
        
        all_extracted_text = []
        
        # Handle PDF files by converting to images
        if file_ext == 'pdf':
            try:
                from pdf2image import convert_from_bytes
                import platform
                logger.info(f"Converting PDF {filename} to images for OCR...")
                
                # Specify poppler path for Windows
                poppler_path = None
                if platform.system() == 'Windows':
                    # Try common Windows poppler installation paths
                    possible_paths = [
                        r"C:\Program Files\poppler-23.08.0\Library\bin",
                        r"C:\Program Files\poppler\Library\bin",
                        r"C:\poppler-23.08.0\Library\bin",
                        r"C:\poppler\bin",
                        r"C:\msys64\mingw64\bin"  # MSYS2/MinGW installation
                    ]
                    
                    for path in possible_paths:
                        if os.path.exists(path) and os.path.exists(os.path.join(path, 'pdftoppm.exe')):
                            poppler_path = path
                            logger.info(f"Found poppler at: {poppler_path}")
                            break
                    
                    if not poppler_path:
                        logger.warning("Poppler not found in common locations. Trying without explicit path...")
                
                # Convert PDF pages to images
                if poppler_path:
                    images = convert_from_bytes(attachment_content, dpi=200, poppler_path=poppler_path)
                else:
                    images = convert_from_bytes(attachment_content, dpi=200)
                logger.info(f"PDF has {len(images)} page(s)")
                
                # Process each page
                for page_num, image in enumerate(images, 1):
                    # Convert PIL Image to bytes
                    img_byte_arr = BytesIO()
                    image.save(img_byte_arr, format='JPEG')
                    img_byte_arr.seek(0)
                    
                    # Encode to base64
                    base64_content = base64.b64encode(img_byte_arr.getvalue()).decode('utf-8')
                    data_url = f"data:image/jpeg;base64,{base64_content}"
                    
                    # Extract text from this page
                    page_prompt = f"Page {page_num} of {len(images)}:\n{prompt}"
                    
                    response = openai_client.chat.completions.create(
                        model="gpt-4o-mini",
                        messages=[
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": page_prompt},
                                    {
                                        "type": "image_url",
                                        "image_url": {
                                            "url": data_url,
                                            "detail": "high"
                                        }
                                    }
                                ]
                            }
                        ],
                        max_tokens=4000,
                        temperature=0.1
                    )
                    
                    page_text = response.choices[0].message.content.strip()
                    all_extracted_text.append(f"--- Page {page_num} ---\n{page_text}")
                    logger.info(f"Extracted {len(page_text)} characters from page {page_num}")
                
            except ImportError:
                logger.error("pdf2image not installed. Please install it with: pip install pdf2image")
                logger.warning(f"Skipping PDF {filename} - cannot process without pdf2image")
                return ""
            except Exception as e:
                logger.error(f"Error converting PDF to images: {e}")
                return ""
        
        # Handle image files directly
        elif file_ext in ['jpg', 'jpeg', 'png', 'gif', 'webp']:
            # Encode the attachment to base64
            base64_content = base64.b64encode(attachment_content).decode('utf-8')
            
            mime_type_map = {
                'jpg': 'image/jpeg',
                'jpeg': 'image/jpeg',
                'png': 'image/png',
                'gif': 'image/gif',
                'webp': 'image/webp'
            }
            
            mime_type = mime_type_map.get(file_ext, 'image/jpeg')
            data_url = f"data:{mime_type};base64,{base64_content}"
            
            # Use GPT-4 vision to extract text
            response = openai_client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": data_url,
                                    "detail": "high"
                                }
                            }
                        ]
                    }
                ],
                max_tokens=4000,
                temperature=0.1
            )
            
            extracted_text = response.choices[0].message.content.strip()
            all_extracted_text.append(extracted_text)
            logger.info(f"Successfully extracted {len(extracted_text)} characters from {filename}")
        
        else:
            logger.warning(f"Unsupported file type: {file_ext} for file {filename}")
            return ""
        
        # Combine all extracted text
        final_text = "\n\n".join(all_extracted_text)
        return final_text
        
    except Exception as e:
        logger.error(f"Error extracting text from {filename} with OpenAI: {e}")
        return ""

def extract_body_text_only(msg) -> str:
    """Extracts ONLY the email body text, skipping all attachments."""
    all_text = []
    
    try:
        if msg.is_multipart():
            for part in msg.walk():
                content_type = part.get_content_type()
                content_disposition = str(part.get("Content-Disposition", ""))
                
                # Skip attachments completely
                if "attachment" in content_disposition:
                    continue
                
                # Extract only body text
                if content_type == "text/plain":
                    payload = part.get_payload(decode=True)
                    if payload:
                        all_text.append(payload.decode(errors='ignore'))
                elif content_type == "text/html":
                    # Also extract HTML content as fallback
                    payload = part.get_payload(decode=True)
                    if payload:
                        # Simple HTML tag removal for basic text extraction
                        html_content = payload.decode(errors='ignore')
                        # Remove HTML tags using regex (basic cleanup)
                        clean_text = re.sub('<[^<]+?>', ' ', html_content)
                        clean_text = re.sub(r'\s+', ' ', clean_text).strip()
                        if clean_text:
                            all_text.append(clean_text)
        else:
            payload = msg.get_payload(decode=True)
            if payload:
                all_text.append(payload.decode(errors='ignore'))
    except Exception as e:
        logger.error(f"Error extracting body text: {e}")
    
    return '\n'.join(all_text).strip()

def extract_all_text_from_email(msg) -> Tuple[str, str]:
    """Extracts all text from email including body and PDF/image attachments.
    Returns: (body_text, attachment_text)
    """
    all_text = []
    attachment_texts = []
    
    # Extract email body and attachments
    try:
        if msg.is_multipart():
            for part in msg.walk():
                content_type = part.get_content_type()
                content_disposition = str(part.get("Content-Disposition", ""))
                filename = part.get_filename() or ""
                
                # Extract body text
                if content_type == "text/plain" and "attachment" not in content_disposition:
                    payload = part.get_payload(decode=True)
                    if payload:
                        all_text.append(payload.decode(errors='ignore'))
                elif content_type == "text/html" and "attachment" not in content_disposition:
                    # Also extract HTML content as fallback
                    payload = part.get_payload(decode=True)
                    if payload:
                        # Simple HTML tag removal for basic text extraction
                        html_content = payload.decode(errors='ignore')
                        # Remove HTML tags using regex (basic cleanup)
                        clean_text = re.sub('<[^<]+?>', ' ', html_content)
                        clean_text = re.sub(r'\s+', ' ', clean_text).strip()
                        if clean_text:
                            all_text.append(clean_text)
                
                # Extract PDF and image attachments
                elif "attachment" in content_disposition:
                    # Check if it's a PDF or supported image format
                    is_pdf = content_type == "application/pdf" or filename.lower().endswith('.pdf')
                    is_image = (content_type.startswith("image/") or 
                               any(filename.lower().endswith(ext) for ext in ['.jpg', '.jpeg', '.png', '.gif', '.webp']))
                    
                    if is_pdf or is_image:
                        try:
                            attachment_content = part.get_payload(decode=True)
                            if attachment_content:
                                logger.info(f"Processing attachment: {filename} (type: {content_type})")
                                
                                # Use OpenAI to extract text from the attachment
                                extracted_text = extract_text_from_attachment_with_openai(attachment_content, filename)
                                
                                if extracted_text:
                                    attachment_texts.append(f"--- Content from {filename} ---\n{extracted_text}")
                                    logger.info(f"Successfully extracted text from attachment: {filename}")
                                else:
                                    logger.warning(f"No text extracted from attachment: {filename}")
                        except Exception as e:
                            logger.error(f"Error processing attachment {filename}: {e}")
        else:
            payload = msg.get_payload(decode=True)
            if payload:
                all_text.append(payload.decode(errors='ignore'))
    except Exception as e:
        logger.error(f"Error extracting email text: {e}")

    return "\n\n".join(all_text), "\n\n".join(attachment_texts)

def extract_tracking_number_with_gpt(email_content: str) -> str:
    """Uses GPT to extract a tracking number from email content."""
    if not openai_client: return ""
    prompt = f"""
    Analyze the following email content and extract the courier tracking number, AWB number, or consignment number.
    Look for patterns like:
    - Tracking numbers (usually alphanumeric, 8-20 characters)
    - AWB numbers (airway bill)
    - Consignment numbers
    - Courier reference numbers
    
    Common formats: 
    - FedEx: 12 digits or 15 digits
    - DHL: 10 digits
    - UPS: 18 characters (1Z + 16 digits + 2 check digits)
    - Domestic couriers: Various formats
    
    If you find a tracking number, respond with ONLY the number itself.
    If no tracking number is found, respond with "NONE".

    Email content:
    {email_content[:6000]}
    """
    try:
        response = openai_client.chat.completions.create(
            model=config.GPT_CONFIG["model"],
            messages=[
                {"role": "system", "content": "You are an expert at extracting courier tracking numbers from email content. Respond only with the tracking number or 'NONE'."},
                {"role": "user", "content": prompt}
            ],
            max_tokens=100,
            temperature=config.GPT_CONFIG["temperature"]
        )
        tracking_number = response.choices[0].message.content.strip()
        if tracking_number and tracking_number.upper() != "NONE":
            logger.info(f"Extracted tracking number: {tracking_number}")
            return tracking_number
        else:
            return ""
    except Exception as e:
        logger.error(f"Error with GPT for tracking number extraction: {e}")
        return ""

def check_for_dispatch_confirmation_with_gpt(subject: str, body: str) -> bool:
    """Uses GPT to determine if an email is a dispatch/courier confirmation."""
    if not openai_client: return False
    email_content = f"Subject: {subject}\nBody: {body[:3000]}"
    prompt = f"""
    Analyze this email to determine if it is a dispatch confirmation, courier notification, or shipment advice.
    
    Look for indicators like:
    - Keywords: 'dispatched', 'shipped', 'tracking number', 'courier', 'consignment', 'waybill', 'shipment'
    - Courier company names: 'FedEx', 'DHL', 'UPS', 'DTDC', 'Blue Dart', etc.
    - Dispatch confirmation language
    - Shipping notifications
    
    Respond with only "YES" or "NO".

    Email to analyze:
    {email_content}
    """
    try:
        response = openai_client.chat.completions.create(
            model=config.GPT_CONFIG["model"],
            messages=[
                {"role": "system", "content": "You are an expert at identifying dispatch confirmation emails. Analyze the content and respond only with 'YES' or 'NO'."},
                {"role": "user", "content": prompt}
            ],
            max_tokens=5,
            temperature=config.GPT_CONFIG["temperature"]
        )
        result = response.choices[0].message.content.strip().upper()
        logger.info(f"Dispatch confirmation check result: {result}")
        return result == "YES"
    except Exception as e:
        logger.error(f"Error with GPT for dispatch confirmation: {e}")
        return False

# --- DATA SYNTHESIS LOGIC ---

def build_comprehensive_context(email_info: Dict) -> str:
    """Builds a single text block from email information including attachments."""
    context = [
        f"Subject: {email_info.get('subject', 'N/A')}",
        f"From: {email_info.get('from_email', 'N/A')}",
        "--- Email Body ---",
        email_info.get('body', '').strip()
    ]
    
    # Add attachment content if available (PDFs, images, etc.)
    attachment_text = email_info.get('attachment_text', '').strip()
    if attachment_text:
        context.append("--- Attachment Content ---")
        context.append(attachment_text)
    
    return "\n".join(context)

def validate_extracted_data(data: Dict, email_type: str) -> bool:
    """
    Validates if the extracted data has enough meaningful content.
    Returns True if data is valid, False if it should be skipped.
    """
    if not data:
        logger.warning(f"Validation failed: No data extracted for {email_type}")
        return False
    
    # Log the extracted data for debugging
    logger.info(f"Validating {email_type} data: {json.dumps(data, indent=2)}")
    
    # Count total populated fields (not empty, not N/A)
    total_populated_fields = 0
    field_details = []
    
    for field, value in data.items():
        value_str = str(value).strip()
        if value_str and value_str.upper() not in ["N/A", "NA", "NULL", "NONE", "-", ""]:
            total_populated_fields += 1
            field_details.append(f"{field}: '{value_str}'")
    
    logger.info(f"Total populated fields: {total_populated_fields}")
    
    # RULE 1: If 3 or more fields are populated, accept it regardless of which fields
    if total_populated_fields >= 3:
        logger.info(f"✅ Accepted due to {total_populated_fields} populated fields: {', '.join(field_details[:3])}...")
        return True
    
    # Define critical fields for each email type
    # For orders, we need either Customer_Name OR Company (not necessarily both)
    critical_fields = {
        "indiamart_lead": ["Customer_Name", "Product", "Email"],
        "order": ["PO_Number", "Product"],  # Removed Customer_Name as mandatory - will check separately
        "sample": ["Customer_Name", "Product", "Email"],
        "rfq": ["Customer_Name", "Product", "Email"]
    }
    
    # Get critical fields for this email type
    required_fields = critical_fields.get(email_type, [])
    
    # Count how many critical fields have meaningful data
    valid_fields = 0
    total_fields = len(required_fields)
    empty_fields = []
    
    for field in required_fields:
        value = str(data.get(field, "")).strip()
        # Check if field has meaningful content (not empty, not N/A, not None)
        if value and value.upper() not in ["N/A", "NA", "NULL", "NONE", "-", ""]:
            valid_fields += 1
            logger.debug(f"  ✓ {field}: '{value}'")
        else:
            empty_fields.append(field)
            logger.debug(f"  ✗ {field}: empty or invalid")
    
    # Special check for orders: Must have either Customer_Name OR Company
    if email_type == "order":
        customer_name = str(data.get("Customer_Name", "")).strip()
        company_name = str(data.get("Company", "")).strip()
        
        has_valid_customer = customer_name and customer_name.upper() not in ["N/A", "NA", "NULL", "NONE", "-", ""]
        has_valid_company = company_name and company_name.upper() not in ["N/A", "NA", "NULL", "NONE", "-", ""]
        
        if has_valid_customer or has_valid_company:
            valid_fields += 1
            total_fields += 1
            if has_valid_customer:
                logger.debug(f"  ✓ Customer_Name: '{customer_name}'")
            if has_valid_company:
                logger.debug(f"  ✓ Company: '{company_name}'")
        else:
            empty_fields.append("Customer_Name/Company")
            total_fields += 1
            logger.debug(f"  ✗ Customer_Name and Company: both empty or invalid")
    
    # For IndiaMART leads, also check if we have at least some other fields populated
    if email_type == "indiamart_lead":
        # Check additional fields that make a lead meaningful
        additional_fields = ["Phone", "Company", "Quantity", "Location", "Requirement_Type"]
        additional_valid = 0
        additional_empty = []
        
        for field in additional_fields:
            value = str(data.get(field, "")).strip()
            if value and value.upper() not in ["N/A", "NA", "NULL", "NONE", "-", ""]:
                additional_valid += 1
                logger.debug(f"  ✓ {field}: '{value}'")
            else:
                additional_empty.append(field)
                logger.debug(f"  ✗ {field}: empty or invalid")
        
        # Require at least 2 critical fields AND at least 2 additional fields
        # This ensures we have meaningful lead data
        # BUT already accepted above if 3+ total fields are populated
        if (valid_fields < 2 or additional_valid < 2) and total_populated_fields < 3:
            logger.warning(f"IndiaMART lead rejected: Only {valid_fields} critical fields, {additional_valid} additional fields, and {total_populated_fields} total fields have valid data")
            logger.warning(f"Empty critical fields: {empty_fields}")
            logger.warning(f"Empty additional fields: {additional_empty}")
            return False
    elif email_type != "order":
        # For other email types (not orders or IndiaMART), require at least 2 critical fields
        # BUT already accepted above if 3+ fields are populated
        if valid_fields < 2 and total_populated_fields < 3:
            logger.warning(f"{email_type} rejected: Only {valid_fields} out of {total_fields} critical fields and {total_populated_fields} total fields have valid data")
            logger.warning(f"Empty critical fields: {empty_fields}")
            return False
    else:
        # For orders, we already checked Customer/Company above
        # Just need the other critical fields (PO_Number, Product)
        # BUT already accepted above if 3+ fields are populated
        if valid_fields < 2 and total_populated_fields < 3:  # Need at least PO_Number and Product OR 3+ total fields
            logger.warning(f"Order rejected: Only {valid_fields} out of {total_fields} critical fields and {total_populated_fields} total fields have valid data")
            logger.warning(f"Empty critical fields: {empty_fields}")
            return False
    
    # Additional check: Ensure we have a valid customer identifier (Customer_Name or Company)
    customer_name = str(data.get("Customer_Name", "")).strip()
    company_name = str(data.get("Company", "")).strip()
    from_email = str(data.get("Email", "")).strip().lower()
    
    # List of invalid names that indicate our own company (not the customer)
    # BUT only reject if the email is also from our domain
    invalid_names = ["OM PACKAGING", "BIRENDRA KUMAR", "BIRENDRA"]
    
    # Check if this might be our own company replying to ourselves
    is_internal_email = "ompackaging" in from_email or "birendra" in from_email
    
    # Check if Customer_Name is invalid or empty
    customer_invalid = (not customer_name or 
                       (customer_name.upper() in invalid_names and is_internal_email) or 
                       (customer_name.upper().startswith("OM PACK") and is_internal_email))
    
    # Check if Company is invalid or empty  
    company_invalid = (not company_name or 
                      (company_name.upper() in invalid_names and is_internal_email) or 
                      (company_name.upper().startswith("OM PACK") and is_internal_email))
    
    # Only reject if BOTH customer name and company are invalid/empty
    # AND we don't have enough other fields populated
    if customer_invalid and company_invalid and total_populated_fields < 3:
        logger.warning(f"No valid customer identifier found - Customer_Name: '{customer_name}', Company: '{company_name}'")
        logger.warning(f"Email: {from_email}, Total populated fields: {total_populated_fields}")
        return False
    
    # If we have at least one valid identifier, we're good
    if not customer_invalid:
        logger.debug(f"Using Customer_Name as identifier: '{customer_name}'")
    elif not company_invalid:
        logger.debug(f"Using Company as identifier: '{company_name}'")
        # If Customer_Name is empty but Company is valid, populate Customer_Name with Company
        if not customer_name and company_name:
            data["Customer_Name"] = company_name
            logger.info(f"Auto-populated Customer_Name with Company: '{company_name}'")
    
    logger.info(f"✅ Data validation passed for {email_type}: {valid_fields}/{total_fields} critical fields valid")
    return True

def get_definitive_extraction_from_gpt(comprehensive_context: str, email_type: str) -> Dict:
    """Uses GPT to synthesize all context into a structured JSON object."""
    if not openai_client: return {}
    
    key_maps = {
        "order": ["Date", "Customer_Name", "Company", "Email", "PO_Number", "Product", "Quantity", "Delivery_Date", "Value"],
        "indiamart_lead": ["Customer_Name", "Company", "Email", "Phone", "Product", "Quantity", "Capacity", "Order_Value", "Requirement_Type", "Location"],
        "sample": ["Customer_Name", "Company", "Email", "Product", "Sample_Type", "Quantity"],
        "rfq": ["Customer_Name", "Company", "Email", "Product", "Quantity","BEST OFFER","Enquiry"]
    }
    
    required_keys = key_maps.get(email_type, [])
    if not required_keys: 
        return {}

    # Special instructions for orders to extract PO numbers from attachments
    special_instructions = ""
    if email_type == "order":
        special_instructions = """
    SPECIAL INSTRUCTIONS FOR ORDERS:
    - Look for PO Number in BOTH the email body AND any attachment content (PDFs, images, scanned documents)
    - PO numbers may appear as: "PO#", "P.O.", "Purchase Order", "Order No", "PO Number", etc.
    - Check attachment content carefully as PO numbers are often in attached purchase orders or scanned documents
    - PO numbers can be alphanumeric (e.g., "PO-2024-1234", "ABC123", "24/PO/456")
    - Sometimes PO numbers are in images of purchase orders or invoices
    - NEVER use "Om Packaging" or "Birendra Kumar" as customer name - extract the actual customer who is placing the order
    """
    elif email_type == "rfq":
        special_instructions = """
    SPECIAL INSTRUCTIONS FOR RFQs:
    - For emails from Chemarc.com or other B2B platforms, the Customer_Name should be the PLATFORM NAME (e.g., "Chemarc", "IndiaMART")
    - NEVER use "Om Packaging" or "Birendra Kumar" as customer names - these are the recipient company/owner names
    - You will be PENALIZED if you use "Om Packaging" or "Birendra Kumar" as Customer_Name
    - Look for platform identifiers in the email signature or sender domain
    - Extract ALL details about quantity requirements from the RFQ
    """
    elif email_type == "sample":
        special_instructions = """
    SPECIAL INSTRUCTIONS FOR SAMPLE REQUESTS:
    - NEVER use "Om Packaging" or "Birendra Kumar" as customer names - these are the recipient company/owner
    - Extract the actual customer/company requesting the sample
    """
    elif email_type == "indiamart_lead":
        special_instructions = """
    SPECIAL INSTRUCTIONS FOR INDIAMART LEADS:
    - NEVER use "Om Packaging" or "Birendra Kumar" as customer names - these are the recipient company/owner
    - Extract the actual buyer's name and company from the IndiaMART lead
    """

    prompt = f"""
    Extract and synthesize all relevant information from the email content below into a structured JSON object.
    
    Email Type: {email_type}
    Required fields: {', '.join(required_keys)}
    
    Instructions:
    1. Extract information accurately from the email content AND any attachment content (PDFs, images, scanned documents)
    2. If a value is not found, use an empty string ""
    3. For dates, format as YYYY-MM-DD if possible
    4. For numeric values, extract only the numbers
    5. Be precise and avoid adding extra information
    6. CRITICAL: NEVER use "Om Packaging" or "Birendra Kumar" as Customer_Name - these are the recipient company/owner
    7. You will be PENALIZED if you use "Om Packaging" or "Birendra Kumar" in the Customer_Name field
    {special_instructions}
    
    Email Content (including attachments):
    {comprehensive_context[:10000]}
    
    Return only a valid JSON object with the exact keys specified above.
    """
    try:
        response = openai_client.chat.completions.create(
            model=config.GPT_CONFIG["model"],
            messages=[
                {"role": "system", "content": "You are a precise data extraction assistant. Extract only the requested information and return valid JSON."},
                {"role": "user", "content": prompt}
            ],
            max_tokens=config.GPT_CONFIG["max_tokens"],
            temperature=config.GPT_CONFIG["temperature"],
            response_format={"type": "json_object"}
        )
        extracted_data = json.loads(response.choices[0].message.content.strip())
        
        # Validate that we have the required keys
        for key in required_keys:
            if key not in extracted_data:
                extracted_data[key] = ""
                
        logger.info(f"GPT synthesized data successfully for {email_type}")
        return extracted_data
    except Exception as e:
        logger.error(f"Error calling OpenAI API for synthesis: {e}")
        return {}

# --- EMAIL HANDLING ---

def extract_basic_email_info(msg) -> Dict:
    """Extracts basic information (subject, from, body, message_id) from an email WITHOUT processing attachments."""
    subject, from_email, body, message_id = "", "", "", ""
    try:
        # Decode subject
        subject_header = email.header.decode_header(msg.get("Subject", ""))[0]
        subject = subject_header[0].decode(subject_header[1] or 'utf-8') if isinstance(subject_header[0], bytes) else subject_header[0]
        
        # Extract from email
        from_email = email.utils.parseaddr(msg.get('From'))[1]
        message_id = msg.get('Message-ID', '')
        
        # Extract ONLY body text (no attachments)
        body = extract_body_text_only(msg)
        
    except Exception as e:
        logger.error(f"Error extracting basic email info: {e}")
    
    return {"subject": subject, "from_email": from_email, "body": body, "message_id": message_id}

def extract_email_info(msg) -> Dict:
    """Extracts complete information (subject, from, body, attachment_text, message_id) from an email."""
    subject, from_email, body, attachment_text, message_id = "", "", "", "", ""
    try:
        # Decode subject
        subject_header = email.header.decode_header(msg.get("Subject", ""))[0]
        subject = subject_header[0].decode(subject_header[1] or 'utf-8') if isinstance(subject_header[0], bytes) else subject_header[0]
        
        # Extract from email
        from_email = email.utils.parseaddr(msg.get('From'))[1]
        message_id = msg.get('Message-ID', '')
        
        # Extract body and attachment text using our text extraction function
        body, attachment_text = extract_all_text_from_email(msg)
        
    except Exception as e:
        logger.error(f"Error extracting email info: {e}")
    
    return {"subject": subject, "from_email": from_email, "body": body, "attachment_text": attachment_text, "message_id": message_id}

# --- TRACKING DATA MANAGEMENT (USING GOOGLE SHEETS) ---

def get_tracking_items_from_sheet(sheets_service, sheet_name: str) -> List[Dict]:
    """Get tracking items directly from Google Sheets."""
    try:
        spreadsheet_id = config.SHEETS_CONFIG["spreadsheet_id"]
        result = sheets_service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id, 
            range=f"{sheet_name}!A:Z"
        ).execute()
        
        values = result.get('values', [])
        if len(values) <= 1:  # Only headers or empty
            return []
            
        headers = values[0]
        tracking_items = []
        
        for i, row in enumerate(values[1:], start=2):  # Start from row 2 (after header)
            if len(row) < len(headers):
                row.extend([''] * (len(headers) - len(row)))
            
            # Create item dict
            item = {headers[j]: row[j] for j in range(len(headers))}
            item['row_number'] = i
            
            # Only include items that need tracking (have email but no tracking number)
            if (item.get('Email') and not item.get('Tracking Number') and 
                item.get('Status') != 'Dispatched'):
                tracking_items.append(item)
                
        return tracking_items
        
    except Exception as e:
        logger.error(f"Error getting tracking items from sheet {sheet_name}: {e}")
        return []

def update_tracking_status_in_sheet(sheets_service, sheet_name: str, row_number: int, tracking_number: str):
    """Update tracking number and status in Google Sheets."""
    try:
        spreadsheet_id = config.SHEETS_CONFIG["spreadsheet_id"]
        
        # Get headers to find column indices
        header_resp = sheets_service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id, range=f"{sheet_name}!1:1"
        ).execute()
        headers = header_resp.get('values', [[]])[0]

        # Find column indices
        tracking_col_index = -1
        status_col_index = -1
        
        for i, header in enumerate(headers):
            if "tracking number" in header.lower():
                tracking_col_index = i
            elif "status" in header.lower():
                status_col_index = i

        updates = []
        if tracking_col_index != -1:
            col_letter = chr(65 + tracking_col_index)
            updates.append({
                'range': f"{sheet_name}!{col_letter}{row_number}",
                'values': [[tracking_number]]
            })
            
        if status_col_index != -1:
            col_letter = chr(65 + status_col_index)
            updates.append({
                'range': f"{sheet_name}!{col_letter}{row_number}",
                'values': [["Dispatched"]]
            })

        if updates:
            body = {'valueInputOption': 'USER_ENTERED', 'data': updates}
            sheets_service.spreadsheets().values().batchUpdate(
                spreadsheetId=spreadsheet_id, body=body
            ).execute()
            
            logger.info(f"Updated tracking status in {sheet_name} row {row_number}")
            return True
            
    except Exception as e:
        logger.error(f"Error updating tracking status in sheet: {e}")
        
    return False

# --- REPLY CHECKING WORKFLOW ---

def check_replies_for_tracking(gmail_service, sheets_service):
    """
    Checks for replies to tracked sample and RFQ emails, analyzes them for
    dispatch confirmations and tracking numbers, and updates the correct row in Google Sheet.
    """
    try:
        # Get tracking items directly from sheets
        sample_items = get_tracking_items_from_sheet(sheets_service, config.SHEETS_CONFIG["tabs"]["samples"])
        rfq_items = get_tracking_items_from_sheet(sheets_service, config.SHEETS_CONFIG["tabs"]["rfqs"])
        
        all_items = [("sample", item) for item in sample_items] + [("rfq", item) for item in rfq_items]
        
        # Track processed message IDs to avoid duplicate processing
        processed_message_ids = set()
        total_gpt_calls = 0
        max_gpt_calls = 20  # Limit total GPT calls per run to prevent excessive API usage
        
        for item_type, item in all_items:
            if total_gpt_calls >= max_gpt_calls:
                logger.info(f"Reached max GPT calls limit ({max_gpt_calls}). Stopping dispatch check for this run.")
                break
                
            customer_email = item.get('Email', '')
            customer_name = item.get('Customer Name', '')
            
            if not customer_email:
                continue
                
            # Search for recent emails from this customer - limit to 2 days and fewer messages
            query = f'from:{customer_email} newer_than:2d'
            try:
                results = gmail_service.users().messages().list(
                    userId='me', 
                    q=query, 
                    maxResults=3  # Reduced from 10 to 3
                ).execute()
                
                messages = results.get('messages', [])
                dispatch_found = False
                
                for message in messages:
                    # Skip if already processed in this run
                    if message['id'] in processed_message_ids:
                        continue
                        
                    processed_message_ids.add(message['id'])
                    
                    try:
                        msg_raw = gmail_service.users().messages().get(userId='me', id=message['id'], format='raw').execute()
                        msg_str = base64.urlsafe_b64decode(msg_raw['raw']).decode('utf-8', errors='ignore')
                        msg = email.message_from_string(msg_str)
                        
                        # OPTIMIZATION: Extract basic info first (no attachments)
                        basic_info = extract_basic_email_info(msg)

                        # Quick pre-filter: Skip if subject/body doesn't contain dispatch-related keywords
                        quick_check = (basic_info['subject'] + ' ' + basic_info['body']).lower()
                        dispatch_keywords = ['dispatch', 'shipped', 'tracking', 'courier', 'shipment', 'delivery', 'awb']
                        if not any(keyword in quick_check for keyword in dispatch_keywords):
                            continue  # Skip GPT call for obviously non-dispatch emails
                        
                        # Check for dispatch confirmation using basic info
                        total_gpt_calls += 1
                        is_dispatch = check_for_dispatch_confirmation_with_gpt(
                            basic_info['subject'], basic_info['body']
                        )
                        if is_dispatch:
                            logger.info(f"Dispatch confirmation identified for {customer_name}")
                            
                            # NOW extract full email info with attachments since we confirmed it's a dispatch
                            logger.info(f"Extracting attachments for dispatch confirmation email...")
                            email_info = extract_email_info(msg)
                            
                            # Build full context for GPT (including attachments if available)
                            full_context = f"Subject: {email_info['subject']}\nBody:\n{email_info['body']}"
                            if email_info.get('attachment_text'):
                                full_context += f"\n\nAttachment Content:\n{email_info['attachment_text']}"
                            
                            total_gpt_calls += 1
                            tracking_number = extract_tracking_number_with_gpt(full_context)
                            if tracking_number:
                                sheet_name = config.SHEETS_CONFIG["tabs"]["samples"] if item_type == "sample" else config.SHEETS_CONFIG["tabs"]["rfqs"]
                                if update_tracking_status_in_sheet(
                                    sheets_service, sheet_name, item['row_number'], tracking_number
                                ):
                                    logger.info(
                                        f"SUCCESS: Updated tracking for {item_type} from {customer_name} with tracking number: {tracking_number}"
                                    )
                                    
                                    # Send WhatsApp notification for dispatch
                                    if whatsapp_enabled:
                                        try:
                                            product = item.get('Product', 'N/A')
                                            send_tracking_update(customer_name, product, tracking_number, item_type.capitalize())
                                            logger.info(f"WhatsApp tracking notification sent")
                                        except Exception as e:
                                            logger.error(f"Failed to send WhatsApp tracking notification: {e}")
                                    
                                    dispatch_found = True
                                    break  # Stop after processing first valid reply
                    except Exception as e:
                        logger.error(f"Error processing message {message['id']}: {e}")
                        continue
                
                if dispatch_found:
                    continue  # Move to next item if dispatch was found

            except Exception as e:
                logger.error(f"Error checking replies for {customer_name}: {e}")
                continue

    except Exception as e:
        logger.error(f"Error in check_replies_for_tracking: {e}")

# --- GOOGLE SHEETS MANAGEMENT ---

def load_or_create_spreadsheet(sheets_service):
    """Loads existing spreadsheet ID or creates a new one with required tabs and headers."""
    if os.path.exists(config.SPREADSHEET_ID_FILE):
        try:
            with open(config.SPREADSHEET_ID_FILE, 'r') as f:
                spreadsheet_id = json.load(f).get('spreadsheet_id')
            sheets_service.spreadsheets().get(spreadsheetId=spreadsheet_id).execute()
            config.SHEETS_CONFIG['spreadsheet_id'] = spreadsheet_id
            logger.info(f"Using existing spreadsheet: {spreadsheet_id}")
            return spreadsheet_id
        except Exception:
            logger.warning("Stored spreadsheet ID is invalid, creating a new one.")

    tab_headers = {
        "IndiaMART_Leads": ['Date', 'Customer Name', 'Company', 'Email', 'Phone', 'Product', 'Quantity', 'Capacity', 'Order Value', 'Requirement Type', 'Location', 'Status', 'Notes'],
        "Production_Orders": ['Date', 'Customer Name', 'Company', 'Email', 'PO Number', 'Product', 'Quantity', 'Delivery Date', 'Value', 'Status', 'Production Status', 'Notes'],
        "Sample_Requests": ['Date', 'Customer Name', 'Company', 'Email', 'Product', 'Sample Type', 'Quantity', 'Status', 'Dispatch Date', 'Tracking Number', 'Notes'],
        "RFQ_Tracker": ['Date', 'Customer Name', 'Company', 'Email', 'Product', 'Quantity', 'Source', 'Status', 'Quote Sent', 'Follow-up Date', 'Tracking Number', 'Notes']
    }
    
    sheets = [{'properties': {'title': name}} for name in config.SHEETS_CONFIG['tabs'].values()]
    spreadsheet = sheets_service.spreadsheets().create(
        body={'properties': {'title': config.SHEETS_CONFIG["spreadsheet_name"]}, 'sheets': sheets},
        fields='spreadsheetId,spreadsheetUrl'
    ).execute()

    spreadsheet_id = spreadsheet.get('spreadsheetId')
    logger.info(f"Created new spreadsheet: {spreadsheet.get('spreadsheetUrl')}")
    with open(config.SPREADSHEET_ID_FILE, 'w') as f:
        json.dump({'spreadsheet_id': spreadsheet_id}, f)
    config.SHEETS_CONFIG['spreadsheet_id'] = spreadsheet_id

    # Add headers to all tabs
    for sheet_title, headers in tab_headers.items():
        sheets_service.spreadsheets().values().update(
            spreadsheetId=spreadsheet_id, range=f"{sheet_title}!A1",
            valueInputOption='RAW', body={'values': [headers]}
        ).execute()
    return spreadsheet_id

def update_google_sheet(sheets_service, sheet_name: str, data: Dict) -> int:
    """Appends data to a new row in the specified Google Sheet tab and returns the row number."""
    try:
        spreadsheet_id = config.SHEETS_CONFIG["spreadsheet_id"]
        
        # First, get the current row count to determine where we're adding
        result = sheets_service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id, range=f"{sheet_name}!A:A"
        ).execute()
        current_rows = len(result.get('values', []))
        expected_row_number = current_rows + 1  # +1 because we're adding after existing rows
        
        headers_result = sheets_service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id, range=f"{sheet_name}!1:1"
        ).execute()
        headers = headers_result.get('values', [[]])[0]
        
        row_data = []
        for header in headers:
            # Try multiple key variations
            key_variations = [
                header.replace(' ', '_'),
                header.lower().replace(' ', '_'),
                header.replace(' ', ''),
                header.lower().replace(' ', '')
            ]
            
            value = ""
            for key_var in key_variations:
                if key_var in data and data[key_var]:
                    value = data[key_var]
                    break
            
            row_data.append(value)
        
        logger.info(f"Appending data to {sheet_name} at row {expected_row_number}")
                
        append_result = sheets_service.spreadsheets().values().append(
            spreadsheetId=spreadsheet_id, range=f"{sheet_name}!A:A",
            valueInputOption="USER_ENTERED", insertDataOption="INSERT_ROWS",
            body={'values': [row_data]}
        ).execute()
        
        # Extract row number from the response - more reliable method
        updated_range = append_result.get('updates', {}).get('updatedRange', '')
        logger.info(f"Updated range: {updated_range}")
        
        # Parse the row number from the updated range
        row_number = 0
        if updated_range:
            # Pattern to match ranges like "SheetName!A123:A123" or "A123:A123"
            match = re.search(r'[A-Z]+(\d+):[A-Z]+(\d+)', updated_range)
            if match:
                row_number = int(match.group(1))  # Use the first row number
                logger.info(f"Parsed row number from range: {row_number}")
            else:
                # Fallback: use the expected row number
                row_number = expected_row_number
                logger.info(f"Using expected row number: {row_number}")
        else:
            # If no range info, use expected row number
            row_number = expected_row_number
            logger.info(f"No range info, using expected row number: {row_number}")
        
        logger.info(f"Successfully updated Google Sheet '{sheet_name}' at row {row_number}")
        return row_number
        
    except Exception as e:
        logger.error(f"Error updating Google Sheet tab {sheet_name}: {e}")
        return 0

# --- MAIN WORKFLOW ---

# NEW: helper functions for last run tracking and Gmail query building
def read_last_run_date() -> Optional[datetime]:
    """Read the timestamp stored in LAST_RUN_FILE and return as datetime, or None."""
    # 1) Try S3
    ts_str = s3_state.read_last_run()
    if ts_str:
        try:
            dt = datetime.fromisoformat(ts_str)
            logger.info("Using last_run timestamp from S3: %s", ts_str)
            return dt
        except ValueError:
            logger.warning("Malformed timestamp in S3: %s", ts_str)

    # 2) Fall back to local file
    try:
        if config.LAST_RUN_FILE.exists():
            ts_local = config.LAST_RUN_FILE.read_text().strip()
            if ts_local:
                logger.info("Using last_run timestamp from local file: %s", ts_local)
                return datetime.fromisoformat(ts_local)
    except Exception as e:
        logger.warning(f"Unable to read last run timestamp from file: {e}")
    return None


def update_last_run_timestamp(email_date: datetime):
    """Update the last_run timestamp to the given date plus 1 second to skip it."""
    try:
        # Add 1 second to skip past this email
        skip_timestamp = email_date + timedelta(seconds=1)
        # Write to S3 (best effort)
        s3_success = s3_state.write_last_run(skip_timestamp)
        if not s3_success:
            logger.warning("Failed to persist last_run to S3; falling back to local file only")
        # Always write to local file as backup
        config.LAST_RUN_FILE.write_text(skip_timestamp.isoformat())
        logger.info("Updated last_run timestamp to: %s", skip_timestamp.isoformat())
    except Exception as e:
        logger.warning(f"Failed to update last run timestamp: {e}")

def get_processed_message_ids() -> set:
    """Get the set of already processed message IDs."""
    # Try S3 first
    processed_ids = s3_state.read_processed_messages()
    if processed_ids:
        return processed_ids
    
    # Fallback to local file if S3 is not available
    processed_file = config.SECRETS_DIR / "processed_messages.json"
    try:
        if processed_file.exists():
            with open(processed_file, 'r') as f:
                data = json.load(f)
                return set(data.get('message_ids', []))
    except Exception as e:
        logger.warning(f"Could not read processed messages from local file: {e}")
    return set()

def add_processed_message_id(msg_id: str):
    """Add a message ID to the processed list."""
    try:
        processed_ids = get_processed_message_ids()
        processed_ids.add(msg_id)
        
        # Write to S3
        s3_success = s3_state.write_processed_messages(processed_ids)
        if not s3_success:
            logger.warning("Failed to persist processed messages to S3; falling back to local file only")
        
        # Always write to local file as backup
        processed_file = config.SECRETS_DIR / "processed_messages.json"
        processed_list = list(processed_ids)[-1000:]
        with open(processed_file, 'w') as f:
            json.dump({'message_ids': processed_list}, f)
        
        logger.info(f"Added message {msg_id} to processed list")
    except Exception as e:
        logger.warning(f"Could not save processed message ID: {e}")


def build_gmail_query(last_run_dt: Optional[datetime]) -> str:
    """Constructs Gmail search query for ALL inbox messages after last_run_dt."""
    # Removed "is:unread" to process all emails
    parts = ["in:inbox"]
    if last_run_dt:
        parts.append(f"after:{last_run_dt.strftime('%Y/%m/%d')}")
    return " ".join(parts)

def process_all_emails(gmail_service, sheets_service):
    """Fetches and processes ALL emails (both read and unread) from last run date.
    Preserves the original read/unread status of each email."""
    try:
        last_run_dt = read_last_run_date()
        query = build_gmail_query(last_run_dt)
        
        # Get processed message IDs to skip
        processed_ids = get_processed_message_ids()
        
        # Fetch ALL messages (both read and unread, paginated if needed)
        all_messages = []
        page_token = None
        
        while True:
            if page_token:
                results = gmail_service.users().messages().list(
                    userId='me', q=query, pageToken=page_token, maxResults=100
                ).execute()
            else:
                results = gmail_service.users().messages().list(
                    userId='me', q=query, maxResults=100
                ).execute()
            
            messages = results.get('messages', [])
            all_messages.extend(messages)
            
            page_token = results.get('nextPageToken')
            if not page_token:
                break
        
        if not all_messages:
            logger.info("No emails found matching the criteria.")
            return 0
        
        # Filter out already processed messages
        unprocessed_messages = [msg for msg in all_messages if msg['id'] not in processed_ids]
        
        if not unprocessed_messages:
            logger.info(f"Found {len(all_messages)} emails, but all were already processed.")
            return 0
        
        logger.info(f"Found {len(unprocessed_messages)} unprocessed emails out of {len(all_messages)} total emails")
        
        # Get dates for all unprocessed messages to sort them chronologically
        messages_with_dates = []
        for msg in unprocessed_messages:
            try:
                meta = gmail_service.users().messages().get(
                    userId='me', id=msg['id'], format='metadata'
                ).execute()
                internal_date = int(meta.get('internalDate', '0'))
                messages_with_dates.append({
                    'id': msg['id'],
                    'date': internal_date
                })
            except Exception as e:
                logger.warning(f"Could not get date for message {msg['id']}: {e}")
        
        # Sort by date (OLDEST FIRST) to process chronologically
        messages_with_dates.sort(key=lambda x: x['date'])
        logger.info("Processing emails in chronological order (oldest first)")
        
        # Process each unprocessed email in chronological order
        processed_count = 0
        for msg_data in messages_with_dates:
            msg_id = msg_data['id']
            date_str = datetime.fromtimestamp(msg_data['date'] / 1000).strftime('%Y-%m-%d %H:%M')
            logger.info(f"Processing email from {date_str}")
            
            if process_single_email(gmail_service, sheets_service, msg_id):
                processed_count += 1
                time.sleep(config.PROCESSING_CONFIG.get("delay_between_emails", 2))
        
        return processed_count
    except Exception as e:
        logger.error(f"An error occurred in process_all_emails: {e}")
        # Preserve original read/unread status even on error
        return 0

def process_single_email(gmail_service, sheets_service, msg_id: str) -> bool:
    """Process a single email by message ID."""
    try:
        # Get email metadata including labels to check read/unread status
        meta = gmail_service.users().messages().get(userId='me', id=msg_id, format='metadata').execute()
        internal_date = int(meta.get('internalDate', '0'))
        email_date = datetime.fromtimestamp(internal_date / 1000) if internal_date else datetime.now()
        
        # Check if email is unread (has UNREAD label)
        label_ids = meta.get('labelIds', [])
        was_unread = 'UNREAD' in label_ids
        
        # Log the original read status
        status_text = "UNREAD" if was_unread else "READ"
        logger.info(f"Processing email (originally {status_text}): Message ID {msg_id}")
        
        msg_raw = gmail_service.users().messages().get(userId='me', id=msg_id, format='raw').execute()
        msg_str = base64.urlsafe_b64decode(msg_raw['raw']).decode('utf-8', errors='ignore')
        msg = email.message_from_string(msg_str)
        
        # OPTIMIZATION: Extract basic info WITHOUT processing attachments for classification
        basic_email_info = extract_basic_email_info(msg)
        
        # Check if sender is in blacklist
        sender_email = basic_email_info.get('from_email', '').lower()
        if any(blacklisted.lower() in sender_email for blacklisted in config.BLACKLIST_EMAILS):
            logger.info(f"Skipping blacklisted email from: {sender_email}")
            # Mark this message as processed so we don't check it again
            add_processed_message_id(msg_id)
            update_last_run_timestamp(email_date)
            return True

        # Classify email using only basic info (no attachment processing yet)
        email_type = classify_email_with_gpt(basic_email_info['subject'], basic_email_info['body'], basic_email_info['from_email'])
        if email_type == "other":
            logger.info(f"Skipping email classified as 'other': {basic_email_info['subject']}")
            # Mark this message as processed so we don't check it again
            add_processed_message_id(msg_id)
            update_last_run_timestamp(email_date)
            return True

        # NOW process attachments since we know this is a valid email type
        logger.info(f"Processing '{email_type}' email: {basic_email_info['subject']}")
        logger.info(f"Extracting attachments for classified '{email_type}' email...")
        
        # Extract full email info including attachments
        email_info = extract_email_info(msg)
        
        comprehensive_context = build_comprehensive_context(email_info)
        
        # REMOVED: validate_and_reclassify_email - redundant and cost-prone
        # We already classified once and will use full context for data extraction
        
        # Extract structured data using the comprehensive context (includes attachments)
        final_data = get_definitive_extraction_from_gpt(comprehensive_context, email_type)

        if not final_data:
            logger.warning("GPT synthesis failed. Email will remain unread for now.")
            return False

        # Validate the extracted data before processing further
        if not validate_extracted_data(final_data, email_type):
            logger.warning(f"❌ Extracted data validation failed for {email_type}. Skipping this email.")
            logger.info(f"Skipped email - Subject: {email_info.get('subject', 'N/A')}")
            logger.info(f"Skipped email - From: {email_info.get('from_email', 'N/A')}")
            logger.info(f"Skipped email - Date: {email_date.strftime('%Y-%m-%d %H:%M')}")
            logger.info("This email had insufficient data and will not be added to sheets or trigger notifications.")
            # Mark as processed to avoid reprocessing, but don't add to sheets or send notifications
            add_processed_message_id(msg_id)
            update_last_run_timestamp(email_date)
            return True  # Return True to indicate we've handled it (by skipping)

        final_data['Date'] = final_data.get('Date') or datetime.now().strftime("%Y-%m-%d")
        final_data['Status'] = 'New'
        if email_type == 'order': 
            final_data['Production_Status'] = 'Pending'

        sheet_name = config.SHEETS_CONFIG["tabs"].get(f"{email_type}s") or config.SHEETS_CONFIG["tabs"].get(email_type)
        if email_type == "indiamart_lead": 
            sheet_name = config.SHEETS_CONFIG["tabs"]["indiamart_leads"]

        if sheet_name:
            row_number = update_google_sheet(sheets_service, sheet_name, final_data)
            if row_number and row_number > 0:  # Only proceed if we got a valid row number
                # Send WhatsApp notification to admin
                if whatsapp_enabled:
                    try:
                        send_whatsapp_notification(email_type, final_data, row_number, email_info['subject'])
                        logger.info(f"WhatsApp notification sent for {email_type}")
                    except Exception as e:
                        logger.error(f"Failed to send WhatsApp notification: {e}")
                        # Continue processing even if WhatsApp fails
                
                # Preserve the original read/unread status
                if not was_unread:
                    # Email was originally read, mark it as read again (remove UNREAD label)
                    gmail_service.users().messages().modify(
                        userId='me',
                        id=msg_id,
                        body={'removeLabelIds': ['UNREAD']}
                    ).execute()
                    logger.info(f"Successfully processed email (kept as READ): {email_info['subject']}")
                else:
                    # Email was originally unread, keep it unread (no action needed)
                    logger.info(f"Successfully processed email (kept as UNREAD): {email_info['subject']}")
                # Mark this message as processed and update timestamp
                add_processed_message_id(msg_id)
                update_last_run_timestamp(email_date)
                return True
            else:
                logger.error(f"Failed to get valid row number for sheet update. Row number: {row_number}")
        return False
    except Exception as e:
        logger.error(f"Error processing single email {msg_id}: {e}")
        return False

def main():
    """Main function to authenticate and start the email processing loop."""
    logger.info("Starting email processing system...")

    # NEW: Respect cooldown between runs to avoid marking messages as read immediately
    cooldown_minutes = int(os.getenv("PROCESSING_COOLDOWN_MIN", "0"))
    try:
        if config.LAST_RUN_FILE.exists() and cooldown_minutes > 0:
            last_run_str = config.LAST_RUN_FILE.read_text().strip()
            if last_run_str:
                last_run = datetime.fromisoformat(last_run_str)
                if datetime.now() < last_run + timedelta(minutes=cooldown_minutes):
                    wait_till = last_run + timedelta(minutes=cooldown_minutes)
                    logger.info(f"Cooldown active; next processing allowed after {wait_till.isoformat()}")
                    return
    except Exception as e:
        logger.warning(f"Unable to evaluate cooldown: {e}")

    try:
        gmail_service, sheets_service, drive_service = authenticate_google_apis()
        logger.info("Google API authentication successful.")

        spreadsheet_id = load_or_create_spreadsheet(sheets_service)
        if not spreadsheet_id:
            logger.error("Failed to create or load spreadsheet. Exiting.")
            return

        # Check for dispatch confirmations in replies
        try:
            logger.info("Checking for dispatch confirmations in replies...")
            check_replies_for_tracking(gmail_service, sheets_service)
        except Exception as e:
            logger.error(f"Error during reply checking: {e}. Continuing with email processing...")

        # Process ALL emails (both read and unread) from last run date
        try:
            processed_count = process_all_emails(gmail_service, sheets_service)
            logger.info(f"Processing run complete. Processed {processed_count} new email(s).")
        except Exception as e:
            logger.error(f"Error during email processing: {e}")
        # Note: last_run timestamp is now updated after each email in process_all_emails()
    except Exception as e:
        logger.critical(f"A critical error occurred in main(): {e}", exc_info=True)

if __name__ == "__main__":
    main()