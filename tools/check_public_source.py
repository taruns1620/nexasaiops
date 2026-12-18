"""Check the exact files Git would publish; print filenames, never secret values."""
import pathlib,re,subprocess,sys
root=pathlib.Path(__file__).resolve().parents[1]
result=subprocess.run(['git','ls-files','--cached','--others','--exclude-standard','-z'],cwd=root,capture_output=True,check=True)
paths=[p for p in result.stdout.decode().split('\0') if p]
issues=[]
for name in paths:
    p=root/name
    if (p.name.startswith('.env') and p.name!='.env.example') or p.suffix in ('.sqlite3','.db','.pem','.key'):
        issues.append((name,'private file type'));continue
    if p.suffix=='.ico':continue
    content=p.read_text(encoding='utf-8',errors='replace')
    for pattern in (r'hermes-agent-[a-z0-9-]+\.srv[0-9]+\.hstgr\.cloud',r'-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----'):
        if re.search(pattern,content):issues.append((name,'deployment identifier or private key'))
print('Checked',len(paths),'publishable files.')
for name,reason in issues:print(name+': '+reason)
raise SystemExit(bool(issues))
