"""
WhatsApp Business API Handler (Direct API - No Twilio)
Sends notifications ONLY to admin, processes incoming WhatsApp orders
"""

import requests
import json
import logging
import re
from typing import Dict, Optional
from datetime import datetime
from pathlib import Path
import sys

# Add parent directory to path to import config
sys.path.append(str(Path(__file__).parent))
from common import config

logger = logging.getLogger(__name__)


class WhatsAppHandler:
    """Direct WhatsApp Business API handler - Admin notifications only"""
    
    def __init__(self):
        self.api_url = config.WHATSAPP_API_URL
        self.headers = {
            "Authorization": f"Bearer {config.WHATSAPP_ACCESS_TOKEN}",
            "Content-Type": "application/json"
        }
        # Accept either single string (legacy) or list of numbers
        self.admin_numbers = getattr(config, "ADMIN_WHATSAPP_NUMBERS", None)
        if self.admin_numbers is None:
            # Fallback to old single-number setting
            self.admin_numbers = [config.ADMIN_WHATSAPP_NUMBER]

        # Sanity-filter: strip non-digit characters
        self.admin_numbers = [re.sub(r"\D", "", num) for num in self.admin_numbers if num]
        logger.info("WhatsApp handler initialized (Direct API)")
    
    def send_message(self, message: str, use_template: bool = True, template_name: str = None, template_params: list = None) -> bool:
        """
        Send WhatsApp message to ADMIN ONLY - TEMPLATES ONLY (no 24-hour limitation)
        
        Args:
            message: Original message text (for logging/fallback)
            use_template: Always True - only templates are used
            template_name: Name of the approved template to use
            template_params: Parameters for the template
            
        Returns:
            Success status
        """
        # ALWAYS use templates - no regular messages
        if not template_name:
            # If no template specified, use generic notification template
            template_name = config.WHATSAPP_TEMPLATE_NAMES.get("generic", "email_notification")
            if not template_params:
                template_params = ["New notification", "system"]
        
        success = True
        for phone in self.admin_numbers:
            try:
                # ONLY use template message (works anytime, no 24-hour limitation)
                data = {
                    "messaging_product": "whatsapp",
                    "to": phone,
                    "type": "template",
                    "template": {
                        "name": template_name,
                        "language": {
                            "code": "en"
                        },
                        "components": []
                    }
                }
                
                # Add parameters if provided
                if template_params:
                    data["template"]["components"].append({
                        "type": "body",
                        "parameters": [{"type": "text", "text": str(param)} for param in template_params]
                    })

                resp = requests.post(self.api_url, headers=self.headers, json=data)
                if resp.status_code == 200:
                    logger.info("✅ WhatsApp template '%s' sent to %s", template_name, phone)
                else:
                    error_data = resp.json() if resp.text else {}
                    error_code = error_data.get('error', {}).get('code', '')
                    
                    logger.error("❌ WhatsApp template error (%s) for %s: %s", resp.status_code, phone, resp.text)
                    
                    # Log specific error reasons
                    if error_code == 132000:
                        logger.error("Template '%s' not found in WhatsApp Business Manager", template_name)
                    elif error_code == 131026:
                        logger.error("This shouldn't happen with templates - check API configuration")
                    
                    success = False
            except Exception as e:
                logger.error("Error sending WhatsApp template to %s: %s", phone, e)
                success = False

        return success
    
    # REMOVED: send_template_notification - Consolidated into main send_message method
                
    def send_email_notification(self, email_type: str, data: Dict, row_number: int = None, subject: str = None) -> bool:
        """
        Send notification for processed email
        
        Args:
            email_type: Type of email (order, sample, rfq, indiamart_lead)
            data: Extracted email data
            row_number: Google Sheets row number (optional)
            subject: Email subject (optional)
            
        Returns:
            Success status
        """
        try:
            # First try regular message with formatted template
            template = config.WHATSAPP_TEMPLATES.get(email_type, "")
            if not template:
                logger.warning(f"No template found for email type: {email_type}")
                return False
            
            # Prepare data with safe defaults
            safe_data = {
                'customer_name': data.get('Customer_Name', 'Unknown'),
                'company': data.get('Company', 'Unknown'),
                'product': data.get('Product', 'Unknown'),
                'quantity': data.get('Quantity', 'N/A'),
                'po_number': data.get('PO_Number', 'N/A'),
                'delivery_date': data.get('Delivery_Date', 'N/A'),
                'value': data.get('Value', 'N/A'),
                'sample_type': data.get('Sample_Type', 'N/A'),
                'order_value': data.get('Order_Value', 'N/A'),
                'location': data.get('Location', 'N/A'),
                'email': data.get('Email', 'N/A'),
                'phone': data.get('Phone', 'N/A'),
                'row_number': row_number if row_number else 'N/A',
                'subject': subject[:50] if subject else 'N/A'
            }
            
            message = template.format(**safe_data)
            
            # ONLY use template messages (works anytime, no 24-hour limitation)
            success = True
            for phone in self.admin_numbers:
                try:
                    # Only use template message - no regular message fallback
                    logger.info(f"Sending template message to {phone} for {email_type}")
                    result = self.send_type_specific_template(phone, email_type, data)
                    if not result:
                        logger.error(f"❌ Failed to send template notification to {phone}")
                        success = False
                    else:
                        logger.info(f"✅ Template notification sent successfully to {phone}")
                except Exception as e:
                    logger.error(f"Error sending template notification to {phone}: {e}")
                    success = False
            
            return success
            
        except Exception as e:
            logger.error(f"Error sending email notification: {e}")
            return False
    
    # REMOVED: send_regular_message - Only using templates now to avoid 24-hour limitation
    
    def send_type_specific_template(self, phone: str, email_type: str, data: Dict) -> bool:
        """
        Send type-specific template notification based on email type
        
        Args:
            phone: Phone number to send to
            email_type: Type of email (order, sample, rfq, indiamart_lead)
            data: Email data
            
        Returns:
            Success status
        """
        try:
            # Get the appropriate template name
            if email_type == "order":
                template_name = config.WHATSAPP_TEMPLATE_NAMES.get("production_order")
                params = [
                    data.get('PO_Number', 'N/A'),
                    data.get('Customer_Name', 'Unknown'),
                    data.get('Company', 'Unknown'),
                    data.get('Product', 'Unknown'),
                    data.get('Quantity', 'N/A'),
                    data.get('Delivery_Date', 'N/A')
                ]
            elif email_type == "rfq":
                template_name = config.WHATSAPP_TEMPLATE_NAMES.get("rfq")
                params = [
                    data.get('Customer_Name', 'Unknown'),
                    data.get('Company', 'Unknown'),
                    data.get('Product', 'Unknown'),
                    data.get('Quantity', 'N/A')
                ]
            elif email_type == "sample":
                template_name = config.WHATSAPP_TEMPLATE_NAMES.get("sample")
                params = [
                    data.get('Customer_Name', 'Unknown'),
                    data.get('Company', 'Unknown'),
                    data.get('Product', 'Unknown'),
                    data.get('Sample_Type', 'N/A'),
                    data.get('Quantity', 'N/A')
                ]
            elif email_type == "indiamart_lead":
                template_name = config.WHATSAPP_TEMPLATE_NAMES.get("indiamart_lead")
                params = [
                    data.get('Customer_Name', 'Unknown'),
                    data.get('Company', 'Unknown'),
                    data.get('Product', 'Unknown'),
                    data.get('Quantity', 'N/A'),
                    data.get('Location', 'N/A'),
                    data.get('Phone', 'N/A')
                ]
            else:
                # Use generic template
                template_name = config.WHATSAPP_TEMPLATE_NAMES.get("generic", "email_notification")
                params = [email_type.replace('_', ' ').title(), "Google Sheets"]
            
            if not template_name:
                logger.error(f"No template configured for email type: {email_type}")
                return False
            
            # Build template message
            data_msg = {
                "messaging_product": "whatsapp",
                "to": phone,
                "type": "template",
                "template": {
                    "name": template_name,
                    "language": {
                        "code": "en"
                    },
                    "components": [{
                        "type": "body",
                        "parameters": [{"type": "text", "text": str(p)} for p in params]
                    }]
                }
            }
            
            resp = requests.post(self.api_url, headers=self.headers, json=data_msg)
            
            if resp.status_code == 200:
                logger.info("✅ Template '%s' sent successfully to %s", template_name, phone)
                return True
            else:
                error_info = resp.json() if resp.text else {}
                error_code = error_info.get('error', {}).get('code', '')
                logger.error("❌ Template notification failed for %s: %s", phone, error_info)
                
                # Provide specific error messages for common issues
                if error_code == 132000:
                    logger.error(
                        "Template '%s' not found. Please ensure this exact template name exists in WhatsApp Business Manager.",
                        template_name
                    )
                elif error_code == 132001:
                    logger.error("Template '%s' is not approved yet. Please wait for WhatsApp approval.", template_name)
                elif error_code == 132005:
                    logger.error("Template parameter count mismatch for '%s'. Check the number of parameters.", template_name)
                elif error_code == 132012:
                    logger.error("Template '%s' has incorrect parameter format. Parameters must be text strings.", template_name)
                elif error_code == 131026:
                    logger.error("24-hour window expired. This shouldn't happen with templates - check API configuration.")
                
                return False
                
        except Exception as e:
            logger.error(f"Error sending type-specific template: {e}")
            return False
    
    def send_tracking_update(self, customer_name: str, product_type: str, tracking_number: str, email_type: str = "Order") -> bool:
        """
        Send dispatch/tracking update notification using TEMPLATE ONLY
        
        Args:
            customer_name: Customer name
            product_type: Product being shipped
            tracking_number: Courier tracking number
            email_type: Type of shipment (Order/Sample)
            
        Returns:
            Success status
        """
        try:
            # Use tracking template if configured, otherwise use generic template
            template_name = config.WHATSAPP_TEMPLATE_NAMES.get("tracking", 
                          config.WHATSAPP_TEMPLATE_NAMES.get("generic", "email_notification"))
            
            # Prepare template parameters
            template_params = [
                f"Dispatch Update",
                f"{customer_name}",
                f"{product_type}",
                f"{tracking_number}",
                f"{email_type}"
            ]
            
            # Send using template only
            return self.send_message(
                message=f"Tracking update for {customer_name}",  # For logging only
                use_template=True,
                template_name=template_name,
                template_params=template_params[:2]  # Use first 2 params for generic template
            )
            
        except Exception as e:
            logger.error(f"Error sending tracking update: {e}")
            return False
    
    def parse_whatsapp_order(self, message_text: str) -> Optional[Dict]:
        """
        Parse WhatsApp message to extract order details
        
        Expected format:
        ORDER
        Customer: ABC Company
        Product: 5 Ltr Drum
        Quantity: 500
        Delivery: 30-10-2025
        
        Args:
            message_text: WhatsApp message text
            
        Returns:
            Extracted order data or None if not an order
        """
        # Check if this is an order message
        is_order = any(pattern in message_text.lower() for pattern in config.ORDER_PATTERNS)
        
        if not is_order:
            return None
        
        order_data = {
            'Date': datetime.now().strftime("%Y-%m-%d"),
            'Status': 'New',
            'Production_Status': 'Pending',
            'Source': 'WhatsApp'
        }
        
        # Extract fields using regex
        patterns = {
            'Customer_Name': r'customer[:\s]+([^\n]+)',
            'Product': r'product[:\s]+([^\n]+)',
            'Quantity': r'quantity[:\s]+([^\n]+)',
            'Delivery_Date': r'delivery[:\s]+([^\n]+)',
            'Company': r'company[:\s]+([^\n]+)',
            'PO_Number': r'po[:\s]+([^\n]+)'
        }
        
        for field, pattern in patterns.items():
            match = re.search(pattern, message_text, re.IGNORECASE)
            if match:
                order_data[field] = match.group(1).strip()
        
        # Set Company same as Customer if not provided
        if 'Customer_Name' in order_data and 'Company' not in order_data:
            order_data['Company'] = order_data['Customer_Name']
        
        # Check minimum required fields
        required = ['Customer_Name', 'Product', 'Quantity']
        if all(field in order_data for field in required):
            return order_data
        
        return None
    
    def send_whatsapp_order_confirmation(self, order_data: Dict) -> bool:
        """
        Send confirmation when order is received via WhatsApp - TEMPLATE ONLY
        
        Args:
            order_data: Order data
            
        Returns:
            Success status
        """
        try:
            # Use production order template for WhatsApp orders
            template_name = config.WHATSAPP_TEMPLATE_NAMES.get("production_order")
            
            # Prepare template parameters
            template_params = [
                order_data.get('PO_Number', 'WhatsApp Order'),
                order_data.get('Customer_Name', 'Unknown'),
                order_data.get('Company', order_data.get('Customer_Name', 'Unknown')),
                order_data.get('Product', 'Unknown'),
                order_data.get('Quantity', 'N/A'),
                order_data.get('Delivery_Date', 'N/A')
            ]
            
            # Send using template only
            return self.send_message(
                message=f"Order confirmation for {order_data.get('Customer_Name', 'Unknown')}",  # For logging
                use_template=True,
                template_name=template_name,
                template_params=template_params
            )
            
        except Exception as e:
            logger.error(f"Error sending order confirmation: {e}")
            return False
    
    def send_help_message(self) -> bool:
        """
        Send help message showing order format - TEMPLATE ONLY
        
        Returns:
            Success status
        """
        try:
            # Use generic template for help messages
            template_name = config.WHATSAPP_TEMPLATE_NAMES.get("generic", "email_notification")
            template_params = ["Help Request", "Send 'ORDER' followed by details"]
            
            return self.send_message(
                message="Help message",  # For logging
                use_template=True,
                template_name=template_name,
                template_params=template_params
            )
        except Exception as e:
            logger.error(f"Error sending help message: {e}")
            return False
    
    def mark_message_read(self, message_id: str) -> bool:
        """
        Mark a WhatsApp message as read
        
        Args:
            message_id: WhatsApp message ID
            
        Returns:
            Success status
        """
        try:
            data = {
                "messaging_product": "whatsapp",
                "status": "read",
                "message_id": message_id
            }
            
            response = requests.post(self.api_url, headers=self.headers, json=data)
            return response.status_code == 200
            
        except Exception as e:
            logger.error(f"Error marking message as read: {e}")
            return False


# Singleton instance
_whatsapp_handler = None

def get_whatsapp_handler():
    """Get or create WhatsApp handler instance"""
    global _whatsapp_handler
    if _whatsapp_handler is None:
        _whatsapp_handler = WhatsAppHandler()
    return _whatsapp_handler


# For compatibility with existing code that might import these directly
def send_whatsapp_notification(email_type, data, row_number=None, subject=None):
    """Legacy function for compatibility"""
    handler = get_whatsapp_handler()
    return handler.send_email_notification(email_type, data, row_number, subject)


def send_tracking_update(customer_name, product_type, tracking_number, email_type="Order"):
    """Legacy function for compatibility"""
    handler = get_whatsapp_handler()
    return handler.send_tracking_update(customer_name, product_type, tracking_number, email_type)
