import os, json, time, secrets, random, threading, socket, math, sqlite3
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from pathlib import Path
from questions import BANK, MIXED_BANK, CATEGORIES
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
def selected(r):
    return 'mixed' if r.get('bank_version')==2 else 'legacy'
def mixed_categories(count,level):
    # In shorter games rotate the omitted categories; in 3-question games
    # always retain calculation, history and lateral thinking.
    if count==2:return ((0,1),(2,3),(0,2),(1,3))[level%4]
    if count==3:return (0,1,2)
    if count==4:return (0,1,2,3)
    return (0,1,2,3,4)
def prepare(r,reset=False):
    mixed=selected(r)=='mixed'
    if reset:r['used']=[[] for _ in range(7)]
    r['questions']=[]
    for i in range(7):
        if mixed:
            chosen=[]
            for cat in mixed_categories(r['count'],i):
                available=[j for j in (2*cat,2*cat+1) if j not in r['used'][i]]
                if not available:raise ValueError('אין די שאלות חדשות. אפשר לפתוח חדר חדש.')
                chosen.append(random.choice(available))
            random.shuffle(chosen)
        else:
            available=[j for j in range(len(BANK[i][1])) if j not in r['used'][i]]
            if len(available)<r['count']:raise ValueError('אין די שאלות חדשות. אפשר לפתוח חדר חדש.')
            chosen=random.sample(available,r['count'])
        r['used'][i]+=chosen
        for j in chosen:r['questions'].append([i,j])
    r.update(game=secrets.token_hex(8),index=-1,phase='lobby',answers={},drafts={},revisions={},result=[],deadline=0,baseline={},all_answered_at=0,advance_at=0)
    for p in r['players']:p.update(score=0,exact=0,hits=0,category_scores={})
def can_rematch(r):
    if selected(r)=='mixed':
        return all(any(j not in r['used'][i] for j in (2*k,2*k+1)) for i in range(7) for k in mixed_categories(r['count'],i))
    return all(len(BANK[i][1])-len(r['used'][i])>=r['count'] for i in range(7))
def question(r):
    i,j=r['questions'][r['index']]
    return MIXED_BANK[i][j] if selected(r)=='mixed' else BANK[i][1][j]
def category(r):
    i,j=r['questions'][r['index']]
    return CATEGORIES[min(j//2,3)] if selected(r)=='mixed' else BANK[i][0]
def advance(r):
    if r['phase']=='reveal' and (r['index']+1)%r['count']==0:
        r.update(phase='finished' if r['index']+1==len(r['questions']) else 'round',advance_at=0)
    elif r['phase'] in ('lobby','reveal','round'):
        if r['phase'] in ('lobby','round'):r['baseline']={x['id']:x['rank'] for x in rank(r)}
        r['index']+=1
        r.update(phase='question',answers={},drafts={},revisions={},result=[],deadline=time.time()+r['seconds'],all_answered_at=0,advance_at=0)
    else:raise ValueError('לא ניתן להתקדם עכשיו')
def sync(r):
    now=time.time()
    if r['phase']=='question':
        all_done=bool(r['players']) and len(r['answers'])==len(r['players'])
        if all_done and not r.get('all_answered_at'):
            r['all_answered_at']=now+5
            save(r)
        if not all_done and r.get('all_answered_at'):
            r['all_answered_at']=0
            save(r)
        # allow correction until the earlier of the normal deadline or five-second grace
        if now>=r['deadline'] or (all_done and now>=r.get('all_answered_at',float('inf'))):
            reveal(r);save(r)
    elif r['phase']=='reveal' and r.get('advance_at',0) and now>=r['advance_at']:
        advance(r);save(r)
def reveal(r):
    if r['phase']!='question':return
    q,a,u,e=question(r); rows=[]
    effective=dict(r['answers']);effective.update(r.get('drafts',{}))
    widths=sorted(set(x[1]-x[0] for x in effective.values() if x[0]<=a<=x[1] and x[1]>x[0]))
    for p in r['players']:
        ans=effective.get(p['id']);points=0;hit=False
        if ans:
            lo,hi=ans;hit=lo<=a<=hi
            if hit:
                width=hi-lo;points=5 if width==0 else max(1,3-widths.index(width));p['hits']+=1;p['exact']+=int(width==0)
            rows.append(dict(id=p['id'],name=p['name'],lo=lo,hi=hi,hit=hit,points=points))
        p['score']+=points
        cat=category(r); scores=p.setdefault('category_scores',{});scores[cat]=scores.get(cat,0)+points
    r['result']=sorted(rows,key=lambda x:(-x['points'],x['hi']-x['lo'],x['name']));r['phase']='reveal';r['deadline']=0;r['all_answered_at']=0;r['advance_at']=time.time()+12 if r.get('auto',False) else 0
def hall(r):
    awards=[]
    for cat in CATEGORIES:
        best=max((p.get('category_scores',{}).get(cat,0) for p in r['players']),default=0)
        if best:awards.append(dict(category=cat,names=[p['name'] for p in r['players'] if p.get('category_scores',{}).get(cat,0)==best],score=best))
    best=max((p['exact'] for p in r['players']),default=0)
    if best:awards.append(dict(category='צלף הזהב',names=[p['name'] for p in r['players'] if p['exact']==best],score=best))
    return awards
def state(r,t):
    sync(r)
    p=player(r,t); host=t==r['host']; idx=r['index'];phase=r['phase']
    s=dict(game=r.get('game','legacy'),code=r['code'],title=r['title'],phase=phase,index=idx,total=len(r['questions']),count=r['count'],seconds=r['seconds'],round=idx//r['count']+1 if idx>=0 else 0,players=len(r['players']),submitted=len(r['answers']),remaining=max(0,math.ceil(r['deadline']-time.time())),host=host,me=p['id'] if p else None,board=rank(r),rematch=can_rematch(r),auto=r.get('auto',False),grace=max(0,math.ceil(min(r.get('all_answered_at') or r['deadline'],r['deadline'])-time.time())) if phase=='question' and r.get('all_answered_at') else 0,advanceIn=max(0,math.ceil(r.get('advance_at',0)-time.time())) if phase=='reveal' else 0)
    if phase=='finished':s['hall']=hall(r)
    if phase=='finished' and host:
        s['availableCounts']=[n for n in (2,3,4,5) if can_rematch(dict(r,count=n))]
    if idx>=0:
        q,a,u,e=question(r);s.update(question=q,unit=u,category=category(r),myAnswer=r['answers'].get(p['id']) if p else None,myDraft=r.get('drafts',{}).get(p['id']) if p and phase=='question' else None,myRevision=r.get('revisions',{}).get(p['id'],0) if p else 0)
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
                    count=int(d.get('count',4));seconds=int(d.get('seconds',30))
                    if count not in (2,3,4,5) or seconds not in (20,30,45,60):raise ValueError('הגדרה לא תקינה')
                    while True:
                        code=str(secrets.randbelow(900000)+100000)
                        try:load(code)
                        except ValueError:break
                    t=token();r=dict(code=code,title=str(d.get('title','ט״ו בשבט משפחתי')).strip()[:60] or 'ט״ו בשבט משפחתי',host=t,count=count,seconds=seconds,players=[],bank_version=2,auto=bool(d.get('auto',True)))
                    name=str(d.get('name','')).strip()[:30]
                    if name:r['players'].append(dict(id=secrets.token_hex(8),name=name,token=t,score=0,hits=0,exact=0))
                    prepare(r,True);save(r);self.reply(dict(code=code,token=t));return
                r=load(str(d.get('code','')));p=player(r,t);host=t==r['host']
                sync(r)
                if act=='join':
                    name=str(d.get('name','')).strip()[:30]
                    if not name:raise ValueError('יש להזין שם')
                    if p:self.reply(dict(code=r['code'],token=t));return
                    if any(x['name'].casefold()==name.casefold() for x in r['players']):raise ValueError('השם כבר תפוס, בחרו כינוי אחר')
                    if not host:t=token()
                    r['players'].append(dict(id=secrets.token_hex(8),name=name,token=t,score=0,hits=0,exact=0));save(r);self.reply(dict(code=r['code'],token=t));return
                if act in ('draft','answer'):
                    if not p or r['phase']!='question' or d.get('index')!=r['index'] or d.get('game',r.get('game','legacy'))!=r.get('game','legacy'):raise ValueError('השאלה סגורה')
                    pid=p['id'];rev=int(d.get('rev',0));revisions=r.setdefault('revisions',{})
                    drafts=r.setdefault('drafts',{})
                    if rev and rev<=revisions.get(pid,0):
                        self.reply({'saved':True} if act=='draft' else state(r,t));return
                    if act=='draft' and d.get('clear',False):
                        drafts.pop(pid,None)
                    else:
                        lo,hi=float(d['lo']),float(d['hi'])
                        if not (math.isfinite(lo) and math.isfinite(hi) and 0<=lo<=hi<=1e12):raise ValueError('הטווח אינו תקין')
                        if act=='draft':
                            drafts[pid]=[lo,hi]
                        else:
                            if pid in r['answers'] and not d.get('edit',False):raise ValueError('כבר נשלחה תשובה')
                            r['answers'][pid]=[lo,hi];drafts.pop(pid,None)
                    if rev:revisions[pid]=rev
                    if act=='draft':
                        save(r);self.reply({'saved':True});return
                elif host:
                    if act=='next':
                        if d.get('index',r['index'])!=r['index'] or d.get('phase',r['phase'])!=r['phase']:raise ValueError('המשחק כבר התקדם')
                        if r['phase']=='lobby' and not r['players']:
                            r['players'].append(dict(id=secrets.token_hex(8),name='מנהל המשחק',token=t,score=0,hits=0,exact=0))
                        advance(r)
                    elif act=='reveal':
                        if d.get('index',r['index'])!=r['index']:raise ValueError('המשחק כבר התקדם')
                        reveal(r)
                    elif act=='toggleauto':
                        r['auto']=not r.get('auto',False)
                        if r['phase']=='reveal':r['advance_at']=time.time()+12 if r['auto'] else 0
                    elif act=='extend':
                        if r['phase']!='question':raise ValueError('אין שאלה פתוחה')
                        r['deadline']+=15
                        if r.get('all_answered_at'):r['all_answered_at']=min(r['deadline'],time.time()+15)
                    elif act in ('rematch','reconfigure'):
                        if r['phase']!='finished':raise ValueError('המשחק עדיין פעיל')
                        if act=='reconfigure':
                            count=int(d.get('count',r['count']));seconds=int(d.get('seconds',r['seconds']))
                            if count not in (2,3,4,5) or seconds not in (20,30,45,60):raise ValueError('הגדרה לא תקינה')
                            r.update(count=count,seconds=seconds,auto=bool(d.get('auto',r.get('auto',False))),title=str(d.get('title',r['title'])).strip()[:60] or r['title'])
                        reset=not can_rematch(r)
                        if reset and (act!='reconfigure' or not d.get('allowRepeat',False)):raise ValueError('אין מספיק שאלות חדשות. בחרו מספר שאלות אחר או אשרו שימוש חוזר בשאלות.')
                        prepare(r,reset=reset)
                    else:raise ValueError('פעולה לא מוכרת')
                else:raise ValueError('רק מנהל המשחק יכול לבצע פעולה זו')
                save(r);self.reply(state(r,t))
        except (ValueError,KeyError,TypeError,OverflowError) as e:self.reply({'error':str(e) or 'בקשה לא תקינה'},400)
def startup_selftest():
    # Isolated HTTP regression tests; never touches the live game database.
    global DB
    import tempfile, urllib.request, urllib.error
    original=DB
    with tempfile.TemporaryDirectory() as tmp:
        DB=Path(tmp)/'test.sqlite3'
        with sqlite3.connect(DB) as c:c.execute('CREATE TABLE rooms(code TEXT PRIMARY KEY, data TEXT)')
        srv=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=srv.serve_forever,daemon=True);thread.start()
        base='http://127.0.0.1:'+str(srv.server_port)
        def post(act,data,expected=200):
            req=urllib.request.Request(base+'/api/'+act,data=json.dumps(data).encode(),headers={'Content-Type':'application/json'})
            try:
                with urllib.request.urlopen(req,timeout=5) as resp:
                    status=resp.status;out=json.load(resp)
            except urllib.error.HTTPError as exc:
                status=exc.code;out=json.load(exc)
            assert status==expected,(act,status,expected,out)
            return out
        try:
            h=post('create',dict(name='Host QA',title='QA',count=2,seconds=30,auto=False))
            code=h['code'];host=h['token']
            j=post('join',dict(code=code,name='Player QA'))['token']
            def action(act,t=host,expected=200,**kw):return post(act,dict(code=code,token=t,**kw),expected)
            s=action('next',index=-1,phase='lobby')
            game=s['game']
            with LOCK:
                room=load(code);a=question(room)[1];old=set(map(tuple,room['questions']))
            action('draft',t=j,index=0,game=game,lo=a,hi=a,rev=2)
            action('draft',t=j,index=0,game=game,lo=0,hi=0,rev=1)
            with LOCK:
                room=load(code);p=player(room,j);pid=p['id']
                assert room['drafts'][pid]==[a,a] and not room['answers']
                assert state(room,j)['myDraft']==[a,a] and state(room,host)['myDraft'] is None
            action('answer',index=0,game=game,lo=a,hi=a,rev=3)
            with LOCK:
                room=load(code);assert room['phase']=='question' and len(room['answers'])==1
                room['deadline']=time.time()-1;save(room)
                s=state(room,host)
                assert s['phase']=='reveal' and len(s['result'])==2
                assert all(x['points']==5 for x in s['result'])
            action('draft',t=j,expected=400,index=0,game=game,lo=a,hi=a,rev=4)
            s=action('next',index=0,phase='reveal')
            with LOCK:
                room=load(code);a=question(room)[1]
                assert not room['drafts'] and not room['answers']
            action('answer',t=j,index=1,game=game,lo=a,hi=a,rev=1)
            action('draft',t=j,index=1,game=game,lo=a+1,hi=a+1,rev=2)
            s=action('reveal',index=1)
            assert next(x for x in s['result'] if x['id']==pid)['points']==0
            while s['phase']!='finished':
                if s['phase']=='question':s=action('reveal',index=s['index'])
                else:s=action('next',index=s['index'],phase=s['phase'])
            assert 3 in s['availableCounts']
            action('reconfigure',t=j,expected=400,count=3,seconds=45)
            s=action('reconfigure',count=3,seconds=45,title='New QA',auto=True)
            assert s['phase']=='lobby' and s['game']!=game and s['code']==code
            assert s['count']==3 and s['seconds']==45 and s['players']==2 and s['auto']
            assert all(x['score']==0 for x in s['board'])
            with LOCK:
                room=load(code);assert old.isdisjoint(set(map(tuple,room['questions'])))
                assert player(room,j)['id']==pid
            s=action('next',index=-1,phase='lobby')
            action('draft',t=j,expected=400,index=0,game=game,lo=1,hi=1,rev=999)
            print('SELFTEST OK: draft expiry scoring, revision ordering, locked edit, same-room reconfigure, new questions, stale game rejection',flush=True)
        finally:
            srv.shutdown();srv.server_close();thread.join(timeout=2);DB=original
if __name__=='__main__':
    startup_selftest()
    port=int(os.environ.get('PORT','8000'))
    print(f'Serving on {port}',flush=True)
    ThreadingHTTPServer(('0.0.0.0',port),Handler).serve_forever()
