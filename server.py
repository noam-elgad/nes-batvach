import os, json, time, secrets, random, threading, socket, math, sqlite3
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from pathlib import Path
from questions import BANK
ROOT=Path(__file__).parent
DB=Path(os.environ.get('GAME_DB',str(ROOT/'games.sqlite3')))
LOCK=threading.RLock()
with sqlite3.connect(DB) as c: c.execute('CREATE TABLE IF NOT EXISTS rooms(code TEXT PRIMARY KEY, data TEXT)')
def load(code):
    with sqlite3.connect(DB) as c:
        row=c.execute('SELECT data FROM rooms WHERE code=?',(code,)).fetchone()
    if not row: raise ValueError('חדר לא נמצא')
    return json.loads(row[0])
def save(r):
    with sqlite3.connect(DB) as c: c.execute('INSERT OR REPLACE INTO rooms VALUES (?,?)',(r['code'],json.dumps(r,ensure_ascii=False)))
def token(): return secrets.token_urlsafe(24)
def player(r,t): return next((p for p in r['players'] if p['token']==t),None)
def rank(r):
    pp=sorted(r['players'],key=lambda p:(-p['score'],-p['exact'],-p['hits'],p['name']))
    out=[]; prev=None; place=0
    for i,p in enumerate(pp):
        key=(p['score'],p['exact'],p['hits'])
        if key!=prev: place=i+1;prev=key
        out.append(dict(id=p['id'],name=p['name'],score=p['score'],rank=place,change=r['baseline'].get(p['id'],place)-place))
    return out
def prepare(r,reset=False):
    if reset:r['used']=[[] for _ in BANK]
    r['questions']=[]
    for i,(cat,bank) in enumerate(BANK):
        available=[j for j in range(len(bank)) if j not in r['used'][i]]
        if len(available)<r['count']: raise ValueError('אין די שאלות חדשות. אפשר לפתוח חדר חדש.')
        chosen=random.sample(available,r['count']);r['used'][i]+=chosen
        for j in chosen:r['questions'].append([i,j])
    r.update(index=-1,phase='lobby',answers={},result=[],deadline=0,baseline={})
    for p in r['players']:p.update(score=0,exact=0,hits=0)
def question(r):
    i,j=r['questions'][r['index']];return BANK[i][1][j]
def reveal(r):
    if r['phase']!='question':return
    q,a,u,e=question(r); rows=[]
    widths=sorted(set(x[1]-x[0] for x in r['answers'].values() if x[0]<=a<=x[1] and x[1]>x[0]))
    for p in r['players']:
        ans=r['answers'].get(p['id']);points=0;hit=False
        if ans:
            lo,hi=ans;hit=lo<=a<=hi
            if hit:
                width=hi-lo;points=5 if width==0 else max(1,3-widths.index(width));p['hits']+=1;p['exact']+=int(width==0)
            rows.append(dict(id=p['id'],name=p['name'],lo=lo,hi=hi,hit=hit,points=points))
        p['score']+=points
    r['result']=sorted(rows,key=lambda x:(-x['points'],x['hi']-x['lo'],x['name']));r['phase']='reveal';r['deadline']=0
def state(r,t):
    if r['phase']=='question' and time.time()>=r['deadline']: reveal(r);save(r)
    p=player(r,t); host=t==r['host']; idx=r['index'];phase=r['phase']
    s=dict(code=r['code'],title=r['title'],phase=phase,index=idx,total=len(r['questions']),count=r['count'],seconds=r['seconds'],round=idx//r['count']+1 if idx>=0 else 0,players=len(r['players']),submitted=len(r['answers']),remaining=max(0,math.ceil(r['deadline']-time.time())),host=host,me=p['id'] if p else None,board=rank(r),rematch=all(len(BANK[i][1])-len(r['used'][i])>=r['count'] for i in range(8)))
    if idx>=0:
        q,a,u,e=question(r);s.update(question=q,unit=u,category=BANK[r['questions'][idx][0]][0],myAnswer=r['answers'].get(p['id']) if p else None)
        if phase in ('reveal','round','finished'):s.update(answer=a,explanation=e,result=r['result'])
    return s
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def reply(self,data,status=200):
        b=json.dumps(data,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
    def do_GET(self):
        u=urlparse(self.path)
        if u.path=='/api/state':
            try:
                d=parse_qs(u.query)
                with LOCK:self.reply(state(load(d.get('code',[''])[0]),d.get('token',[''])[0]))
            except ValueError as e:self.reply({'error':str(e)},404)
            return
        if u.path=='/health':self.reply({'ok':True});return
        if u.path not in ('/','/index.html'):self.send_error(404);return
        b=(ROOT/'index.html').read_bytes();self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
    def do_POST(self):
        try:
            n=int(self.headers.get('Content-Length','0'))
            if n<0 or n>16000:raise ValueError('בקשה לא תקינה')
            d=json.loads(self.rfile.read(n));act=urlparse(self.path).path.removeprefix('/api/');t=d.get('token','')
            with LOCK:
                if act=='create':
                    count=int(d.get('count',5));seconds=int(d.get('seconds',30))
                    if count not in (2,3,5) or seconds not in (20,30,45,60):raise ValueError('הגדרה לא תקינה')
                    while True:
                        code=str(secrets.randbelow(900000)+100000)
                        try:load(code)
                        except ValueError:break
                    t=token();r=dict(code=code,title=str(d.get('title','חנוכה משפחתי')).strip()[:60] or 'חנוכה משפחתי',host=t,count=count,seconds=seconds,players=[])
                    name=str(d.get('name','')).strip()[:30]
                    if name:r['players'].append(dict(id=secrets.token_hex(8),name=name,token=t,score=0,hits=0,exact=0))
                    prepare(r,True);save(r);self.reply(dict(code=code,token=t));return
                r=load(str(d.get('code','')));p=player(r,t);host=t==r['host']
                if r['phase']=='question' and time.time()>=r['deadline']:reveal(r);save(r)
                if act=='join':
                    name=str(d.get('name','')).strip()[:30]
                    if not name:raise ValueError('יש להזין שם')
                    if p:self.reply(dict(code=r['code'],token=t));return
                    if any(x['name'].casefold()==name.casefold() for x in r['players']):raise ValueError('השם כבר תפוס, בחרו כינוי אחר')
                    if not host:t=token()
                    r['players'].append(dict(id=secrets.token_hex(8),name=name,token=t,score=0,hits=0,exact=0));save(r);self.reply(dict(code=r['code'],token=t));return
                if act=='answer':
                    if not p or r['phase']!='question' or d.get('index')!=r['index']:raise ValueError('השאלה סגורה')
                    if p['id'] in r['answers']:raise ValueError('כבר נשלחה תשובה')
                    lo,hi=float(d['lo']),float(d['hi'])
                    if not (math.isfinite(lo) and math.isfinite(hi) and 0<=lo<=hi<=1e12):raise ValueError('הטווח אינו תקין')
                    r['answers'][p['id']]=[lo,hi]
                    if host and len(r['players'])==1:reveal(r)
                elif host:
                    if act=='next':
                        if r['phase']=='lobby' and not r['players']:
                            r['players'].append(dict(id=secrets.token_hex(8),name='מנהל המשחק',token=t,score=0,hits=0,exact=0))
                        if r['phase']=='reveal' and (r['index']+1)%r['count']==0:r['phase']='finished' if r['index']+1==len(r['questions']) else 'round'
                        elif r['phase'] in ('lobby','reveal','round'):
                            if r['phase'] in ('lobby','round'):r['baseline']={x['id']:x['rank'] for x in rank(r)}
                            r['index']+=1;r.update(phase='question',answers={},result=[],deadline=time.time()+r['seconds'])
                        else:raise ValueError('לא ניתן להתקדם עכשיו')
                    elif act=='reveal':reveal(r)
                    elif act=='extend':
                        if r['phase']!='question':raise ValueError('אין שאלה פתוחה')
                        r['deadline']+=15
                    elif act=='rematch':
                        if r['phase']!='finished':raise ValueError('המשחק עדיין פעיל')
                        prepare(r)
                    else:raise ValueError('פעולה לא מוכרת')
                else:raise ValueError('רק מנהל המשחק יכול לבצע פעולה זו')
                save(r);self.reply(state(r,t))
        except (ValueError,KeyError,TypeError,OverflowError) as e:self.reply({'error':str(e) or 'בקשה לא תקינה'},400)
if __name__=='__main__':
    port=int(os.environ.get('PORT','8000'))
    print(f'Serving on {port}',flush=True)
    ThreadingHTTPServer(('0.0.0.0',port),Handler).serve_forever()
