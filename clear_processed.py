#!/usr/bin/env python
"""
Utility script to clear processed messages and optionally reset the last run date.
This allows you to reprocess emails if needed.
"""

import os
import json
from pathlib import Path
from datetime import datetime, timedelta
import sys

# Add parent directory to path to import config
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from common import config
from common import s3_state

def clear_processed_messages():
    """Clear the processed messages list."""
    processed_file = config.SECRETS_DIR / "processed_messages.json"
    if processed_file.exists():
        os.remove(processed_file)
        print(f"✓ Cleared processed messages from {processed_file}")
    else:
        print("No processed messages file found.")

def reset_last_run(days_back=7):
    """Reset the last run date to X days ago."""
    new_date = datetime.now() - timedelta(days=days_back)
    # Write both to S3 and local file
    s3_state.write_last_run(new_date)
    config.LAST_RUN_FILE.write_text(new_date.isoformat())
    print(f"✓ Reset last run date to {new_date.strftime('%Y-%m-%d %H:%M:%S')} ({days_back} days ago)")

def show_status():
    """Show current processing status."""
    print("\n=== Current Status ===")
    
    # Show last run date
    last_run = s3_state.read_last_run()
    if not last_run and config.LAST_RUN_FILE.exists():
        last_run = config.LAST_RUN_FILE.read_text().strip()
    if last_run:
        dt = datetime.fromisoformat(last_run)
        print(f"Last run: {dt.strftime('%Y-%m-%d %H:%M:%S')}")
    else:
        print("Last run: Never")
    
    # Show processed messages count
    processed_file = config.SECRETS_DIR / "processed_messages.json"
    if processed_file.exists():
        with open(processed_file, 'r') as f:
            data = json.load(f)
            msg_ids = data.get('message_ids', [])
            print(f"Processed messages: {len(msg_ids)}")
            if msg_ids:
                print(f"  Most recent: {msg_ids[-1][:10]}...")
    else:
        print("Processed messages: 0")

if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="Clear processed emails cache")
    parser.add_argument('--clear', action='store_true', help="Clear processed messages")
    parser.add_argument('--reset', type=int, metavar='DAYS', 
                       help="Reset last run to DAYS ago (e.g., --reset 7)")
    parser.add_argument('--all', action='store_true', 
                       help="Clear everything and reset to 7 days ago")
    
    args = parser.parse_args()
    
    if args.all:
        clear_processed_messages()
        reset_last_run(7)
        print("\n✓ Ready to reprocess emails from the last 7 days")
    elif args.clear:
        clear_processed_messages()
    elif args.reset:
        reset_last_run(args.reset)
    else:
        show_status()
        print("\nUsage:")
        print("  python clear_processed.py           # Show status")
        print("  python clear_processed.py --clear   # Clear processed messages")  
        print("  python clear_processed.py --reset 7 # Reset to 7 days ago")
        print("  python clear_processed.py --all     # Clear all and reset")
