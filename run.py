#!/usr/bin/env python
"""
Main runner script for Om Packaging Automation

Usage:
    python run.py           - Run email processor only (default)
    python run.py webhook   - Run WhatsApp webhook server only
    python run.py both      - Run both email processor and webhook server
"""

import sys
import os
import time
import threading
import logging
from pathlib import Path

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


def run_email_processor():
    """Run the email processor continuously"""
    logger.info("Starting Email Processor...")
    
    # Import app here to avoid issues with circular imports
    import app
    
    # Check if running on Render or if continuous mode is requested
    continuous_mode = os.environ.get('RENDER') or os.environ.get('CONTINUOUS_MODE', 'true').lower() == 'true'
    
    if continuous_mode:
        logger.info("Running in continuous mode - checking for emails every 30 seconds")
        while True:
            try:
                app.main()
                logger.info("Waiting 30 seconds before next check...")
                time.sleep(30)  # Check every 30 seconds for near real-time processing
            except KeyboardInterrupt:
                logger.info("Email processor shutting down...")
                break
            except Exception as e:
                logger.error(f"Email processor error: {e}")
                time.sleep(60)  # Wait 1 minute on error
    else:
        # Single run for testing
        app.main()


def run_webhook_server():
    """Run the WhatsApp webhook server"""
    logger.info("Starting WhatsApp Webhook Server...")
    
    # Import and run the webhook server
    import webhook_server
    webhook_server.app.run(host='0.0.0.0', port=webhook_server.config.WEBHOOK_PORT, debug=False)


def run_both():
    """Run both email processor and webhook server"""
    logger.info("Starting both Email Processor and WhatsApp Webhook Server...")
    
    # Create threads for both services
    email_thread = threading.Thread(target=run_email_processor, daemon=True)
    webhook_thread = threading.Thread(target=run_webhook_server, daemon=True)
    
    # Start both threads
    email_thread.start()
    webhook_thread.start()
    
    try:
        # Keep main thread alive
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        logger.info("Shutting down both services...")
        sys.exit(0)


def main():
    """Main entry point"""
    
    # Check command line arguments
    if len(sys.argv) > 1:
        mode = sys.argv[1].lower()
        
        if mode == 'webhook':
            run_webhook_server()
        elif mode == 'both':
            run_both()
        elif mode == 'email':
            run_email_processor()
        else:
            print("Usage: python run.py [email|webhook|both]")
            print("  email   - Run email processor only (default)")
            print("  webhook - Run WhatsApp webhook server only")
            print("  both    - Run both services")
            sys.exit(1)
    else:
        # Default: run email processor only
        run_email_processor()


if __name__ == "__main__":
    main()
