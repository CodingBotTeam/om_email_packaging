"""
WhatsApp Webhook Server - Receives and processes WhatsApp messages
Run this to receive WhatsApp orders and add them to Google Sheets
"""

from flask import Flask, request, jsonify
import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials

# Add parent directory to path to import config
sys.path.append(str(Path(__file__).parent))
from common import config
from whatsapp_handler import get_whatsapp_handler

app = Flask(__name__)
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Initialize handlers
whatsapp = None
sheets_service = None


def init_services():
    """Initialize services on startup"""
    global whatsapp, sheets_service
    
    try:
        # Initialize WhatsApp handler
        whatsapp = get_whatsapp_handler()
        logger.info("WhatsApp handler initialized")
        
        # Initialize Google Sheets
        if Path(config.TOKEN_FILE).exists():
            creds = Credentials.from_authorized_user_file(str(config.TOKEN_FILE), config.SCOPES)
            sheets_service = build('sheets', 'v4', credentials=creds)
            logger.info("Google Sheets service initialized")
        else:
            logger.warning("Token file not found - Google Sheets will not be available")
            
    except Exception as e:
        logger.error(f"Failed to initialize services: {e}")


@app.route('/webhook', methods=['GET', 'POST'])
def webhook():
    """WhatsApp webhook endpoint"""
    
    if request.method == 'GET':
        # Webhook verification
        mode = request.args.get('hub.mode')
        token = request.args.get('hub.verify_token')
        challenge = request.args.get('hub.challenge')
        
        if mode == 'subscribe' and token == config.WEBHOOK_VERIFY_TOKEN:
            logger.info("Webhook verified successfully")
            return challenge, 200
        else:
            return 'Forbidden', 403
    
    elif request.method == 'POST':
        # Process incoming message
        try:
            data = request.get_json()
            
            # DEBUG: Log raw webhook data
            logger.info("=== WEBHOOK RECEIVED ===")
            logger.info(f"Raw data: {json.dumps(data, indent=2)}")
            
            # Extract message details
            if 'entry' in data:
                for entry in data['entry']:
                    for change in entry.get('changes', []):
                        value = change.get('value', {})
                        
                        # Check for messages
                        if 'messages' in value:
                            for message in value['messages']:
                                process_whatsapp_message(message)
                        
                        # Check for status updates
                        if 'statuses' in value:
                            for status in value['statuses']:
                                logger.info(f"Message status: {status.get('status')} for {status.get('id')}")
            
            return jsonify({'status': 'ok'}), 200
            
        except Exception as e:
            logger.error(f"Error processing webhook: {e}")
            return jsonify({'error': str(e)}), 500
    
    return 'Method not allowed', 405


def process_whatsapp_message(message):
    """Process incoming WhatsApp message"""
    try:
        sender = message.get('from')
        message_id = message.get('id')
        
        # DEBUG: Log sender comparison
        logger.info(f"Sender: {sender}")
        logger.info(f"Admin number: {config.ADMIN_WHATSAPP_NUMBER}")
        logger.info(f"Match: {sender == config.ADMIN_WHATSAPP_NUMBER}")
        
        # Only process messages from admin number
        # Note: WhatsApp sends numbers with country code (e.g., '919006986748')
        # So config.ADMIN_WHATSAPP_NUMBER must include country code
        if sender != config.ADMIN_WHATSAPP_NUMBER and sender != f"91{config.ADMIN_WHATSAPP_NUMBER}":
            logger.info(f"Ignoring message from non-admin number: {sender}")
            return
        
        # Mark message as read
        if whatsapp:
            whatsapp.mark_message_read(message_id)
        
        # Get message text
        text = None
        if message.get('type') == 'text':
            text = message.get('text', {}).get('body', '')
        
        if not text:
            return
        
        logger.info(f"Processing message from admin: {text[:100]}...")
        
        # Check if it's a help request
        if 'help' in text.lower():
            if whatsapp:
                whatsapp.send_help_message()
            return
        
        # Try to parse as order
        if whatsapp:
            order_data = whatsapp.parse_whatsapp_order(text)
            
            if order_data:
                # Add to Google Sheets
                if sheets_service:
                    row_number = add_order_to_sheets(order_data)
                    if row_number:
                        logger.info(f"Order added to sheets at row {row_number}")
                        whatsapp.send_whatsapp_order_confirmation(order_data)
                    else:
                        whatsapp.send_message("❌ Failed to add order to Google Sheets. Please check configuration.")
                else:
                    whatsapp.send_message("⚠️ Google Sheets not connected. Please run the main app first to authenticate.")
            else:
                # Not a valid order format
                whatsapp.send_message(
                    "❓ Message not recognized as order.\n\n"
                    "Send 'help' to see the correct format."
                )
        
    except Exception as e:
        logger.error(f"Error processing message: {e}")
        if whatsapp:
            whatsapp.send_message(f"❌ Error processing message: {str(e)}")


def add_order_to_sheets(order_data):
    """Add order to Google Sheets"""
    try:
        if not sheets_service or not config.SHEETS_CONFIG.get('spreadsheet_id'):
            logger.error("Sheets service or spreadsheet ID not available")
            return None
        
        spreadsheet_id = config.SHEETS_CONFIG['spreadsheet_id']
        sheet_name = config.SHEETS_CONFIG["tabs"]["orders"]
        
        # Get current row count
        result = sheets_service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range=f"{sheet_name}!A:A"
        ).execute()
        current_rows = len(result.get('values', []))
        expected_row = current_rows + 1
        
        # Get headers
        headers_result = sheets_service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range=f"{sheet_name}!1:1"
        ).execute()
        headers = headers_result.get('values', [[]])[0]
        
        # Prepare row data
        row_data = []
        for header in headers:
            # Try different key variations
            key_variations = [
                header.replace(' ', '_'),
                header.replace(' ', ''),
                header
            ]
            
            value = ""
            for key in key_variations:
                if key in order_data:
                    value = str(order_data[key]) if order_data[key] else ""
                    break
            
            row_data.append(value)
        
        # Append to sheet
        append_result = sheets_service.spreadsheets().values().append(
            spreadsheetId=spreadsheet_id,
            range=f"{sheet_name}!A:A",
            valueInputOption="USER_ENTERED",
            insertDataOption="INSERT_ROWS",
            body={'values': [row_data]}
        ).execute()
        
        logger.info(f"Order added to {sheet_name} at row {expected_row}")
        return expected_row
        
    except Exception as e:
        logger.error(f"Error adding order to sheets: {e}")
        return None


@app.route('/health', methods=['GET'])
def health():
    """Health check endpoint"""
    return jsonify({
        'status': 'healthy',
        'service': 'WhatsApp Webhook Server',
        'timestamp': datetime.now().isoformat(),
        'sheets_connected': sheets_service is not None,
        'whatsapp_connected': whatsapp is not None
    }), 200


if __name__ == '__main__':
    # Initialize services on startup
    init_services()
    
    # Start webhook server
    port = config.WEBHOOK_PORT
    logger.info(f"Starting WhatsApp webhook server on port {port}")
    logger.info(f"Webhook URL will be: https://your-domain.com/webhook")
    logger.info(f"Health check available at: http://localhost:{port}/health")
    
    app.run(host='0.0.0.0', port=port, debug=False)
