from pathlib import Path
import hashlib,sys,shutil,re
def pull(src,dst):
 src,dst=Path(src),Path(dst)
 dst.mkdir(parents=True,exist_ok=True)
 rows=(src/'SHA256SUMS').read_text().replace('\\n','\n').strip().splitlines()
 for row in rows:
  digest,fn=row.split('  ',1)
  assert re.fullmatch('[a-f0-9]{64}',digest) and re.fullmatch('[a-zA-Z0-9._-]+',fn)
  target=dst/fn
  if not target.is_file():
   partial=dst/(fn+'.partial')
   with (src/fn).open('rb') as f,partial.open('wb') as out:
    shutil.copyfileobj(f,out,1024*1024*4)
   with partial.open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==digest,fn
   partial.rename(target)
  with target.open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==digest,fn
  print('Verified',fn,flush=True)
 (dst/'SHA256SUMS').write_bytes(('\n'.join(rows)+'\n').encode())
if __name__=='__main__':pull(*sys.argv[1:])