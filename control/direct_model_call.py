"""One isolated text-only model call. No agent tools, fallback, or Meta send."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import contextlib,io,json,sys
from core import Store
from model_connection import reply

def main():
    store=Store(sys.argv[1]);history=json.load(sys.stdin);payload={}
    # Keep provider diagnostics out of protocol and audit logs. Never print credentials/history.
    with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
        try:
            answer=reply(store,history)
            payload=dict(ok=True,answer=answer)
        except Exception as exc:payload=dict(ok=False,error_kind=type(exc).__name__)
    print(json.dumps(payload))
    return 0 if payload.get('ok') else 2
if __name__=='__main__':raise SystemExit(main())
