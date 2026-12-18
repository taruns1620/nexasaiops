"""Human-only local secret retrieval, never run its reveal mode through chat tools."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import argparse
import getpass
import hmac
import sys
from pathlib import Path
from dotenv import dotenv_values

PRIVATE=DATA_DIR
APP_ID=APP_ID

def main():
 parser=argparse.ArgumentParser(description='Local VPS webhook operator utility')
 parser.add_argument('--show-verification-token',action='store_true')
 parser.add_argument('--check-instagram-secret',action='store_true')
 args=parser.parse_args()
 if not sys.stdin.isatty() or not sys.stdout.isatty():
  print('Refusing to reveal or inspect secrets without a private interactive terminal.',file=sys.stderr)
  return 2
 cfg=dotenv_values(PRIVATE/'meta.env')
 if args.show_verification_token:
  token=cfg.get('META_VERIFY_TOKEN') or cfg.get('WEBHOOK_VERIFY_TOKEN') or cfg.get('INSTAGRAM_WEBHOOK_VERIFY_TOKEN')
  if not token:
   print('Verification token is not configured.',file=sys.stderr)
   return 1
  print('Copy the next line only into Meta Verify token. Do not send it to chat or logs:')
  print(token)
 elif args.check_instagram_secret:
  print('Open Instagram > API setup with Instagram login > Business login settings.')
  print('Confirm Instagram App ID is '+APP_ID+'. Enter its Instagram App Secret locally below.')
  entered=getpass.getpass('Instagram App Secret (hidden): ')
  matches=bool(entered) and hmac.compare_digest(entered.encode(),(cfg.get('META_APP_SECRET') or '').encode())
  print('Stored webhook secret matches the entered Instagram secret: '+str(matches))
  print('This local equality check is not proof of API authorization or real webhook delivery.')
  return 0 if matches else 1
 else:
  parser.print_help()
 return 0

if __name__=='__main__':raise SystemExit(main())
